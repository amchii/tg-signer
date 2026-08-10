import asyncio
from types import SimpleNamespace

import pytest

from tg_signer.automation import UserAutomation
from tg_signer.config import AutomationConfig, MonitorConfig, SignConfigV3
from tg_signer.core import UserMonitor, UserSigner


class DummyApp:
    in_memory = False
    session_string = None

    def __init__(self):
        self.added = []
        self.removed = []

    def add_handler(self, handler):
        self.added.append(handler)

    def remove_handler(self, handler):
        self.removed.append(handler)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False


@pytest.mark.asyncio
async def test_signer_stop_event_removes_all_handlers(tmp_path):
    worker = UserSigner(
        task_name="daily",
        account="acct",
        session_dir=tmp_path / "sessions",
        workdir=tmp_path / "state",
    )
    worker.app = DummyApp()
    worker.user = SimpleNamespace(id=1)
    worker.load_config = lambda _cls: SignConfigV3(
        chats=[],
        sign_at="0 0 * * *",
    )
    worker.load_sign_record = lambda: {}
    stop_event = asyncio.Event()
    stop_event.set()

    await worker.run(stop_event=stop_event)

    assert len(worker.app.added) == 2
    assert worker.app.removed == worker.app.added


@pytest.mark.asyncio
async def test_monitor_stop_event_removes_handler(tmp_path):
    worker = UserMonitor(
        task_name="watch",
        account="acct",
        session_dir=tmp_path / "sessions",
        workdir=tmp_path / "state",
    )
    worker.app = DummyApp()
    worker.user = SimpleNamespace(id=1)
    worker.load_config = lambda _cls: MonitorConfig(match_cfgs=[])
    stop_event = asyncio.Event()
    stop_event.set()

    await worker.run(stop_event=stop_event)

    assert len(worker.app.added) == 1
    assert worker.app.removed == worker.app.added


@pytest.mark.asyncio
async def test_automation_stop_event_cancels_children_and_handlers(tmp_path):
    worker = UserAutomation(
        task_name="rules",
        account="acct",
        session_dir=tmp_path / "sessions",
        workdir=tmp_path / "state",
    )
    worker.app = DummyApp()
    worker.user = SimpleNamespace(id=1)
    config = AutomationConfig(rules=[])
    worker.config = config
    worker.load_config = lambda _cls: config
    stop_event = asyncio.Event()
    stop_event.set()

    await worker.run(stop_event=stop_event)

    assert len(worker.app.added) == 2
    assert worker.app.removed == worker.app.added
