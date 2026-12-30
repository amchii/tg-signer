import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tg_signer.automation import UserAutomation
from tg_signer.config import AutomationConfig, MonitorConfig, SignConfigV3
from tg_signer.core import UserMonitor


class DummyApp:
    in_memory = False
    session_string = None

    def __init__(self):
        self.added = []
        self.removed = []
        self.active_handlers = []
        self.events = []
        self._handler_group_counter = iter(range(1, 10))

    def allocate_handler_group(self):
        return next(self._handler_group_counter)

    def add_handler(self, handler, group=0):
        self.added.append(handler)
        self.active_handlers.append((handler, group))
        self.events.append(("add", handler, group))

    def remove_handler(self, handler, group=0):
        self.removed.append(handler)
        self.events.append(("remove", handler, group))

    async def add_handler_async(self, handler, group=0):
        self.add_handler(handler, group)
        return handler, group

    async def remove_handler_async(self, handler, group=0):
        registration = (handler, group)
        if registration not in self.active_handlers:
            return False
        self.active_handlers.remove(registration)
        self.remove_handler(handler, group)
        return True

    async def __aenter__(self):
        self.events.append(("enter", None, None))
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        self.events.append(("exit", None, None))
        return False


@pytest.mark.asyncio
async def test_client_handler_cleanup_is_awaitable_and_idempotent(signer_factory):
    client = signer_factory().app
    shared_handler = object()
    client.add_handler(shared_handler)
    first_handler = object()
    second_handler = object()

    assert await client.add_handler_async(first_handler) == (first_handler, 0)
    await client.add_handler_async(first_handler)
    await client.add_handler_async(second_handler)
    assert client.dispatcher.groups == {
        0: [shared_handler, first_handler, second_handler]
    }

    assert await client.remove_handler_async(first_handler) is True
    assert await client.remove_handler_async(first_handler) is False
    assert await client.remove_handler_async(second_handler) is True
    assert client.dispatcher.groups == {0: [shared_handler]}
    assert await client.remove_handler_async(shared_handler) is True
    assert client.dispatcher.groups == {}


@pytest.mark.asyncio
async def test_shared_client_assigns_each_worker_a_distinct_handler_group(
    signer_factory,
):
    first_worker = signer_factory(task_name="first")
    second_worker = signer_factory(task_name="second")
    client = first_worker.app
    assert second_worker.app is client

    async def first_callback(*_args):
        return None

    async def second_callback(*_args):
        return None

    first_handler = SimpleNamespace(callback=first_callback)
    second_handler = SimpleNamespace(callback=second_callback)

    async with first_worker.registered_handlers(first_handler):
        assert client.dispatcher.groups == {1: [first_handler]}
        async with second_worker.registered_handlers(second_handler):
            assert client.dispatcher.groups == {
                1: [first_handler],
                2: [second_handler],
            }
        assert client.dispatcher.groups == {1: [first_handler]}
    assert client.dispatcher.groups == {}
    assert first_worker._handler_group == 1
    assert second_worker._handler_group == 2


@pytest.mark.asyncio
async def test_cancelled_cleanup_disables_handler_before_background_removal(
    signer_factory, monkeypatch
):
    worker = signer_factory()
    client = worker.app
    remove_handler = client.remove_handler_async
    cleanup_started = asyncio.Event()
    allow_removal = asyncio.Event()

    async def delayed_removal(handler, group):
        cleanup_started.set()
        await allow_removal.wait()
        return await remove_handler(handler, group)

    monkeypatch.setattr(client, "remove_handler_async", delayed_removal)
    callback_calls = 0

    async def callback(*_args):
        nonlocal callback_calls
        callback_calls += 1

    handler = SimpleNamespace(callback=callback)
    body_entered = asyncio.Event()
    leave_body = asyncio.Event()

    async def run_registered_handler():
        async with worker.registered_handlers(handler):
            body_entered.set()
            await leave_body.wait()

    task = asyncio.create_task(run_registered_handler())
    await body_entered.wait()
    await handler.callback(None, None)
    assert callback_calls == 1

    leave_body.set()
    await asyncio.wait_for(cleanup_started.wait(), timeout=1)
    assert client._handler_cleanup_tasks

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # 即使删除尚未完成，旧回调也应立即停止处理更新。
    assert client.dispatcher.groups == {1: [handler]}
    await handler.callback(None, None)
    assert callback_calls == 1

    allow_removal.set()
    await client.wait_for_handler_cleanups()
    assert client.dispatcher.groups == {}
    assert client._handler_cleanup_tasks == set()


@pytest.fixture
def scheduled_signer(signer_factory):
    worker = signer_factory(task_name="daily")
    worker.app = DummyApp()
    worker.user = SimpleNamespace(id=1)
    worker.load_config = lambda _cls: SignConfigV3(chats=[], sign_at="0 0 * * *")
    worker.load_sign_record = lambda: {}
    return worker


SIGNER_CYCLE = ["enter", "add", "add", "remove", "remove", "exit"]


@pytest.mark.asyncio
async def test_signer_stop_event_removes_all_handlers(scheduled_signer):
    worker = scheduled_signer
    await worker.run(only_once=True, force_rerun=True, stop_event=asyncio.Event())

    assert len(worker.app.added) == 2
    assert worker.app.removed == worker.app.added
    assert [event for event, _, _ in worker.app.events] == SIGNER_CYCLE
    groups = {
        group for event, _, group in worker.app.events if event in {"add", "remove"}
    }
    assert len(groups) == 1
    assert groups != {0}


@pytest.mark.asyncio
async def test_signer_registers_handlers_once_per_active_cron_cycle(scheduled_signer):
    worker = scheduled_signer
    worker.sleep_or_stop = AsyncMock(side_effect=[False, True])
    await worker.run(force_rerun=True, stop_event=asyncio.Event())

    assert worker.sleep_or_stop.await_count == 2
    assert [event for event, _, _ in worker.app.events] == SIGNER_CYCLE * 2
    assert worker.app.removed == worker.app.added
    assert worker.app.active_handlers == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cls, config, handler_count",
    [
        (UserMonitor, MonitorConfig(match_cfgs=[]), 1),
        (UserAutomation, AutomationConfig(rules=[]), 2),
    ],
    ids=["monitor", "automation"],
)
async def test_stop_event_removes_registered_handlers(
    signer_factory, cls, config, handler_count
):
    worker = signer_factory(cls=cls)
    worker.app = DummyApp()
    worker.user = SimpleNamespace(id=1)
    worker.config = config
    worker.load_config = lambda _cls: config
    stop_event = asyncio.Event()
    stop_event.set()

    await worker.run(stop_event=stop_event)

    assert len(worker.app.added) == handler_count
    assert worker.app.removed == worker.app.added
    assert worker.app.active_handlers == []
