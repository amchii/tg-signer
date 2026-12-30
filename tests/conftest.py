import asyncio

import pytest
from click.testing import CliRunner
from pyrogram.session import Session

from tests.telegram import TelegramServer
from tg_signer import core
from tg_signer.cli import tg_signer
from tg_signer.core import UserSigner
from tg_signer.locks import SESSION_LEASES


def _clear_core_client_state():
    core._CLIENT_INSTANCES.clear()
    core._CLIENT_REFS.clear()
    core._CLIENT_ASYNC_LOCKS.clear()
    core._LOGIN_ASYNC_LOCKS.clear()
    core._LOGIN_USERS.clear()
    core._API_ASYNC_LOCKS.clear()
    core._API_LAST_CALL_AT.clear()
    SESSION_LEASES.clear()


@pytest.fixture(autouse=True)
def clear_core_client_state():
    _clear_core_client_state()
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    else:
        # Playwright 在整个浏览器测试模块内管理自己的事件循环。
        loop = None

    yield

    _clear_core_client_state()
    if loop is not None:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.run_until_complete(loop.shutdown_default_executor())
        loop.close()
        asyncio.set_event_loop(None)


@pytest.fixture
def invoke_cli(tmp_path, monkeypatch, telegram_server):
    monkeypatch.chdir(tmp_path)
    runner = CliRunner(env={"TG_PROXY": None, "TG_SESSION_STRING": None})

    def invoke(*args):
        return runner.invoke(tg_signer, args)

    return invoke


@pytest.fixture
def signer_factory(tmp_path):
    def factory(
        *,
        cls=UserSigner,
        task_name="task",
        account="acct",
        session_dir=None,
        workdir=None,
        **kwargs,
    ):
        return cls(
            task_name=task_name,
            account=account,
            session_dir=session_dir or tmp_path,
            workdir=workdir or tmp_path / ".signer",
            **kwargs,
        )

    return factory


@pytest.fixture
def no_api_delay(monkeypatch):
    # 离线调用无需等待，实际限流间隔在 test_core 中单独验证。
    monkeypatch.setattr(core, "_API_MIN_INTERVAL_SECONDS", 0)


@pytest.fixture
def telegram_server(monkeypatch, tmp_path, no_api_delay):
    # 各 Python 测试进程使用相同的模拟会话字符串，锁只在用例内共享。
    monkeypatch.setenv("TG_SIGNER_LOCK_DIR", str(tmp_path / "locks"))
    server = TelegramServer()

    async def start(session):
        server.started.append(session)
        session.is_started.set()

    async def stop(session):
        server.stopped.append(session)
        session.is_started.clear()

    async def invoke(session, query, **kwargs):
        return await server.invoke(query)

    monkeypatch.setattr(Session, "start", start)
    monkeypatch.setattr(Session, "stop", stop)
    monkeypatch.setattr(Session, "invoke", invoke)
    return server


@pytest.fixture
def api_settings(tmp_path):
    from tests.api import TOKEN
    from tg_signer.api import ApiSettings

    return ApiSettings(
        workdir=tmp_path,
        session_dir=tmp_path / "sessions",
        log_dir=tmp_path / "logs",
        api_token=TOKEN,
    )
