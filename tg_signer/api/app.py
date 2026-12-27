import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from tg_signer import __version__
from tg_signer.core import WorkerError
from tg_signer.locks import server_instance_lock
from tg_signer.services import SignLog, TaskHistoryStore
from tg_signer.task_manager import TaskManager, WorkerRuntime

from .login import LoginManager
from .routes import api_router, health_router
from .security import ApiError, require_api_token, resolve_api_token
from .settings import apply_preferences

logger = logging.getLogger("tg-signer")


@dataclass(frozen=True)
class ApiSettings:
    workdir: Path
    session_dir: Path
    account: str = "my_account"
    proxy: dict[str, Any] | None = None
    session_string: str | None = None
    in_memory: bool = False
    log_dir: Path = Path("logs")
    api_token: str | None = None
    api_token_file: Path | None = None
    request_timeout: float = 30.0
    stop_timeout: float = 10.0
    sync_schedule_limit: int = 10
    account_locked: bool = False
    log_level_locked: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "workdir", self.workdir.expanduser().resolve())
        object.__setattr__(
            self,
            "session_dir",
            self.session_dir.expanduser().resolve(),
        )
        object.__setattr__(self, "log_dir", self.log_dir.expanduser().resolve())


def create_app(settings: ApiSettings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        instance_lock = server_instance_lock(settings.workdir).acquire()
        manager: TaskManager | None = None
        original_level = logger.level
        try:
            effective = apply_preferences(settings)
            app.state.settings = effective
            token, token_path = resolve_api_token(
                settings.workdir,
                explicit_token=settings.api_token,
                token_file=settings.api_token_file,
            )
            sign_log = SignLog()
            runtime = WorkerRuntime(
                sign_log=sign_log,
                workdir=settings.workdir,
                session_dir=settings.session_dir,
                proxy=effective.proxy,
                session_string=settings.session_string,
                fixed_account=settings.account if settings.session_string else None,
                in_memory=settings.in_memory,
            )
            manager = TaskManager(
                runtime.run,
                stop_timeout=settings.stop_timeout,
                history=TaskHistoryStore(settings.workdir),
            )
            app.state.api_token = token
            app.state.api_token_path = token_path
            app.state.task_manager = manager
            app.state.runtime = runtime
            app.state.logins = LoginManager(runtime)
            app.state.logs = {log.name: log for log in (sign_log, manager.task_log)}
            try:
                await manager.restore()
                app.state.ready = True
                yield
            finally:
                app.state.ready = False
                await manager.shutdown()
                await app.state.logins.shutdown()
        finally:
            logger.setLevel(original_level)
            instance_lock.release()

    app = FastAPI(
        title="tg-signer API",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.startup_settings = settings
    app.state.settings = settings
    app.state.ready = False

    @app.middleware("http")
    async def add_console_security_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/console"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                "form-action 'self'; frame-ancestors 'none'"
            )
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(ApiError)
    async def handle_api_error(_request: Request, exc: ApiError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
            headers={"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None,
        )

    @app.exception_handler(WorkerError)
    async def handle_worker_error(request: Request, exc: WorkerError):
        return await handle_api_error(
            request, ApiError(409, "worker_not_ready", str(exc))
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "请求参数校验失败",
                    "details": [
                        {"loc": item["loc"], "type": item["type"]}
                        for item in exc.errors()
                    ],
                }
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception):
        logger.exception("API 未处理异常", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "服务器内部错误",
                }
            },
        )

    app.include_router(health_router)
    app.include_router(api_router)

    @app.get("/openapi.json", include_in_schema=False)
    async def protected_openapi(_auth: None = Depends(require_api_token)):
        return JSONResponse(app.openapi())

    @app.get("/docs", include_in_schema=False)
    async def protected_docs(_auth: None = Depends(require_api_token)):
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title="tg-signer API Docs",
        )

    @app.get("/", include_in_schema=False)
    async def console_root():
        return RedirectResponse(url="/console/", status_code=307)

    console_dir = Path(__file__).resolve().parents[1] / "console"
    app.mount(
        "/console",
        StaticFiles(directory=console_dir, html=True),
        name="console",
    )

    return app
