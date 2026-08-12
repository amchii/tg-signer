import asyncio
from collections import OrderedDict
from types import SimpleNamespace

import pytest

from tg_signer.automation import UserAutomation
from tg_signer.config import AutomationConfig, MonitorConfig, SignConfigV3
from tg_signer.core import Client, UserMonitor, UserSigner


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
async def test_client_handler_cleanup_is_awaitable_and_idempotent():
    client = object.__new__(Client)
    lock = asyncio.Lock()
    shared_handler = object()
    client.dispatcher = SimpleNamespace(
        locks_list=[lock],
        groups=OrderedDict({0: [shared_handler]}),
    )
    first_handler = object()
    second_handler = object()

    assert await client.add_handler_async(first_handler) == (first_handler, 0)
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
    assert not lock.locked()


@pytest.mark.asyncio
async def test_shared_client_assigns_each_worker_a_distinct_handler_group():
    client = object.__new__(Client)
    client._handler_group_counter = iter(range(1, 10))
    client.dispatcher = SimpleNamespace(
        locks_list=[],
        groups=OrderedDict(),
    )
    first_worker = object.__new__(UserSigner)
    first_worker.app = client
    first_worker._handler_group = None
    second_worker = object.__new__(UserSigner)
    second_worker.app = client
    second_worker._handler_group = None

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
async def test_cancelled_cleanup_disables_handler_before_background_removal():
    client = object.__new__(Client)
    client.loop = asyncio.get_running_loop()
    client._handler_group_counter = iter(range(1, 10))
    client._handler_cleanup_tasks = set()
    dispatcher_lock = asyncio.Lock()
    client.dispatcher = SimpleNamespace(
        locks_list=[dispatcher_lock],
        groups=OrderedDict(),
    )
    worker = object.__new__(UserSigner)
    worker.app = client
    worker._handler_group = None
    worker._handler_registrations = {}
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

    await dispatcher_lock.acquire()
    leave_body.set()
    for _ in range(10):
        if client._handler_cleanup_tasks:
            break
        await asyncio.sleep(0)
    assert client._handler_cleanup_tasks

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # 物理删除仍在等待 dispatcher，但逻辑墓碑会阻止新更新进入旧 callback。
    assert client.dispatcher.groups == {1: [handler]}
    await handler.callback(None, None)
    assert callback_calls == 1

    dispatcher_lock.release()
    await client.wait_for_handler_cleanups()
    assert client.dispatcher.groups == {}
    assert client._handler_cleanup_tasks == set()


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

    await worker.run(
        only_once=True,
        force_rerun=True,
        stop_event=stop_event,
    )

    assert len(worker.app.added) == 2
    assert worker.app.removed == worker.app.added
    assert [event for event, _handler, _group in worker.app.events] == [
        "enter",
        "add",
        "add",
        "remove",
        "remove",
        "exit",
    ]
    groups = {
        group
        for event, _handler, group in worker.app.events
        if event in {"add", "remove"}
    }
    assert len(groups) == 1
    assert groups != {0}


@pytest.mark.asyncio
async def test_signer_registers_handlers_once_per_active_cron_cycle(tmp_path):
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
    sleep_count = 0

    async def finish_after_second_cycle(_stop_event, _seconds):
        nonlocal sleep_count
        sleep_count += 1
        return sleep_count == 2

    worker.sleep_or_stop = finish_after_second_cycle

    await worker.run(force_rerun=True, stop_event=asyncio.Event())

    assert sleep_count == 2
    assert [event for event, _handler, _group in worker.app.events] == [
        "enter",
        "add",
        "add",
        "remove",
        "remove",
        "exit",
        "enter",
        "add",
        "add",
        "remove",
        "remove",
        "exit",
    ]
    assert worker.app.removed == worker.app.added
    assert worker.app.active_handlers == []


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
