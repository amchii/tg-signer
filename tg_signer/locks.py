import errno
import hashlib
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, Optional, Type


class LockUnavailableError(RuntimeError):
    pass


class FileLock:
    def __init__(self, path: Path | str, *, label: str = "资源") -> None:
        self.path = Path(path).expanduser().resolve()
        self.label = label
        self._file: BinaryIO | None = None

    @property
    def acquired(self) -> bool:
        return self._file is not None

    def acquire(self) -> "FileLock":
        if self.acquired:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        file_obj = self.path.open("a+b")
        try:
            self._lock_file(file_obj)
        except OSError as exc:
            file_obj.close()
            if exc.errno in {errno.EACCES, errno.EAGAIN}:
                raise LockUnavailableError(
                    f"{self.label}正在被另一个 tg-signer 进程使用"
                ) from exc
            raise
        self._file = file_obj
        return self

    @staticmethod
    def _lock_file(file_obj: BinaryIO) -> None:
        if os.name == "nt":
            import msvcrt

            file_obj.seek(0, os.SEEK_END)
            if file_obj.tell() == 0:
                file_obj.write(b"\0")
                file_obj.flush()
            file_obj.seek(0)
            msvcrt.locking(file_obj.fileno(), msvcrt.LK_NBLCK, 1)
            return

        import fcntl

        fcntl.flock(file_obj.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def release(self) -> None:
        file_obj = self._file
        if file_obj is None:
            return
        self._file = None
        try:
            if os.name == "nt":
                import msvcrt

                file_obj.seek(0)
                msvcrt.locking(file_obj.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(file_obj.fileno(), fcntl.LOCK_UN)
        finally:
            file_obj.close()

    def __enter__(self) -> "FileLock":
        return self.acquire()

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc_value: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        self.release()


@dataclass
class _LeaseState:
    lock: FileLock
    references: int
    exclusive: bool


class SessionLease:
    def __init__(self, registry: "SessionLeaseRegistry", key: str) -> None:
        self._registry = registry
        self.key = key
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        self._registry.release(self.key)

    def __enter__(self) -> "SessionLease":
        return self

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc_value: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        self.release()


class SessionLeaseRegistry:
    def __init__(self) -> None:
        self._states: dict[str, _LeaseState] = {}
        self._mutex = threading.RLock()

    @staticmethod
    def _session_identity(
        session_dir: Path | str,
        account: str,
        session_string: str | None,
    ) -> tuple[str, Path]:
        if session_string:
            raw_key = f"session-string:{session_string}"
            lock_root_env = os.environ.get("TG_SIGNER_LOCK_DIR")
            if lock_root_env:
                lock_root = Path(lock_root_env).expanduser().resolve()
            else:
                try:
                    user_key = str(os.getuid())
                except AttributeError:
                    user_key = os.environ.get("USERNAME", "user")
                lock_root = (
                    Path(tempfile.gettempdir())
                    / f"tg-signer-{user_key}"
                    / "session-locks"
                )
        else:
            session_path = Path(session_dir).expanduser().resolve() / account
            raw_key = f"session-file:{session_path}"
            lock_root = session_path.parent / ".tg-signer-locks"
        key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        return key, lock_root / f"{key}.lock"

    def acquire(
        self,
        session_dir: Path | str,
        account: str,
        session_string: str | None = None,
        *,
        exclusive: bool = False,
    ) -> SessionLease:
        key, lock_path = self._session_identity(
            session_dir,
            account,
            session_string,
        )
        with self._mutex:
            state = self._states.get(key)
            if state is None:
                lock = FileLock(lock_path, label=f"Telegram session '{account}'")
                lock.acquire()
                self._states[key] = _LeaseState(lock, 1, exclusive)
            elif exclusive or state.exclusive:
                raise LockUnavailableError("Telegram 会话正在使用")
            else:
                state.references += 1
        return SessionLease(self, key)

    def release(self, key: str) -> None:
        with self._mutex:
            state = self._states.get(key)
            if state is None:
                return
            state.references -= 1
            if state.references > 0:
                return
            self._states.pop(key, None)
            state.lock.release()

    def reference_count(self, key: str) -> int:
        with self._mutex:
            state = self._states.get(key)
            return state.references if state else 0

    def clear(self) -> None:
        with self._mutex:
            states = list(self._states.values())
            self._states.clear()
        for state in states:
            state.lock.release()


SESSION_LEASES = SessionLeaseRegistry()


def acquire_session_lease(
    session_dir: Path | str,
    account: str,
    session_string: str | None = None,
) -> SessionLease:
    return SESSION_LEASES.acquire(session_dir, account, session_string)


def session_resource_key(
    session_dir: Path | str,
    account: str,
    session_string: str | None = None,
) -> str:
    if not session_string:
        return str(Path(session_dir).expanduser().resolve() / account)
    key, _lock_path = SessionLeaseRegistry._session_identity(
        session_dir,
        account,
        session_string,
    )
    return key


def server_instance_lock(workdir: Path | str) -> FileLock:
    path = Path(workdir).expanduser().resolve() / "server.lock"
    return FileLock(path, label=f"API Server workdir '{path.parent}'")


def ensure_server_not_running(workdir: Path | str) -> None:
    lock = server_instance_lock(workdir)
    try:
        lock.acquire()
    except LockUnavailableError as exc:
        path = Path(workdir).expanduser().resolve()
        raise LockUnavailableError(
            f"API Server 正在使用 workdir '{path}'，"
            "不能通过本地 CLI 修改配置；请通过 API 操作"
        ) from exc
    else:
        lock.release()
