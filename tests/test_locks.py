import pytest

from tg_signer.locks import (
    FileLock,
    LockUnavailableError,
    SessionLeaseRegistry,
    ensure_server_not_running,
    server_instance_lock,
    session_resource_key,
)


def test_file_lock_excludes_another_owner(tmp_path):
    path = tmp_path / "resource.lock"
    first = FileLock(path).acquire()
    try:
        with pytest.raises(LockUnavailableError):
            FileLock(path).acquire()
    finally:
        first.release()

    second = FileLock(path).acquire()
    second.release()


def test_session_lease_is_reference_counted_in_process(tmp_path):
    registry = SessionLeaseRegistry()
    key, lock_path = registry._session_identity(tmp_path, "acct", None)

    first = registry.acquire(tmp_path, "acct")
    second = registry.acquire(tmp_path, "acct")
    assert registry.reference_count(key) == 2

    first.release()
    assert registry.reference_count(key) == 1
    with pytest.raises(LockUnavailableError):
        FileLock(lock_path).acquire()

    second.release()
    assert registry.reference_count(key) == 0
    external = FileLock(lock_path).acquire()
    external.release()


def test_session_string_lease_is_independent_of_session_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TG_SIGNER_LOCK_DIR", str(tmp_path / "locks"))
    registry = SessionLeaseRegistry()

    first_key, first_path = registry._session_identity(
        tmp_path / "one",
        "acct",
        "secret-session",
    )
    second_key, second_path = registry._session_identity(
        tmp_path / "two",
        "other-name",
        "secret-session",
    )

    assert first_key == second_key
    assert first_path == second_path


def test_same_session_conflicts_across_independent_registries(tmp_path):
    first_registry = SessionLeaseRegistry()
    second_registry = SessionLeaseRegistry()
    first = first_registry.acquire(tmp_path / "sessions", "acct")
    try:
        with pytest.raises(LockUnavailableError):
            second_registry.acquire(tmp_path / "sessions", "acct")
    finally:
        first.release()


def test_session_string_resource_key_ignores_alias_and_directory(tmp_path):
    assert session_resource_key(tmp_path / "one", "first", "secret") == (
        session_resource_key(tmp_path / "two", "second", "secret")
    )


def test_server_instance_lock_is_scoped_to_workdir(tmp_path):
    first = server_instance_lock(tmp_path / "one").acquire()
    other = server_instance_lock(tmp_path / "two").acquire()
    try:
        with pytest.raises(LockUnavailableError):
            server_instance_lock(tmp_path / "one").acquire()
    finally:
        first.release()
        other.release()


def test_server_instance_lock_blocks_local_config_writes(tmp_path):
    lock = server_instance_lock(tmp_path).acquire()
    try:
        with pytest.raises(LockUnavailableError, match="不能通过本地 CLI 修改配置"):
            ensure_server_not_running(tmp_path)
    finally:
        lock.release()

    ensure_server_not_running(tmp_path)
