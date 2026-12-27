import os
import secrets
import stat
from pathlib import Path

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from tg_signer.services import atomic_text_write


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


bearer_scheme = HTTPBearer(auto_error=False)


def require_api_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> None:
    expected = getattr(request.app.state, "api_token", None)
    if not expected:
        raise ApiError(503, "server_not_ready", "API Server 尚未完成初始化")
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not secrets.compare_digest(credentials.credentials, expected)
    ):
        raise ApiError(401, "unauthorized", "缺少或使用了错误的 API Token")


def resolve_api_token(
    workdir: Path,
    *,
    explicit_token: str | None = None,
    token_file: Path | None = None,
) -> tuple[str, Path | None]:
    env_token = os.environ.get("TG_SIGNER_API_TOKEN")
    token = explicit_token or env_token
    if token:
        token = token.strip()
        if not token:
            raise RuntimeError("API Token 不能为空")
        return token, None

    env_token_file = os.environ.get("TG_SIGNER_API_TOKEN_FILE")
    path = token_file or (Path(env_token_file) if env_token_file else None)
    path = (path or workdir / "api.token").expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists():
        token = path.read_text(encoding="utf-8").strip()
        if not token:
            raise RuntimeError(f"API Token 文件为空: {path}")
    else:
        token = secrets.token_urlsafe(32)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        try:
            descriptor = os.open(path, flags, 0o600)
        except FileExistsError:
            token = path.read_text(encoding="utf-8").strip()
        else:
            with os.fdopen(descriptor, "w", encoding="utf-8") as file_obj:
                file_obj.write(f"{token}\n")

    if os.name != "nt":
        path.chmod(0o600)
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise RuntimeError(f"无法限制 API Token 文件权限: {path}")
    return token, path


def replace_api_token(path: Path, token: str) -> None:
    atomic_text_write(path, token + "\n")
