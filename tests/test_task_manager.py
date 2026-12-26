import asyncio
import sqlite3
from datetime import timedelta

import pytest

from tg_signer.services import TaskHistoryStore
from tg_signer.task_manager import (
    TaskConflictError,
    TaskManager,
    TaskNotFoundError,
    TaskSpec,
    TaskStopTimeoutError,
    WorkerRuntime,
)


@pytest.mark.asyncio
async def test_one_shot_task_completes_with_result():
    async def runner(spec, stop_event):
        assert spec.mode == "one_shot"
        assert not stop_event.is_set()
        return {"ok": True}

    manager = TaskManager(runner)
    task = await manager.start(
        TaskSpec(
            kind="signer",
            mode="one_shot",
            task_name="daily",
            account="acct",
            folder="Sign",
        )
    )
    await task.asyncio_task

    assert task.status == "completed"
    assert task.result == {"ok": True}
    assert task.finished_at is not None
    assert (await manager.get(task.id)).to_dict()["status"] == "completed"
    assert task.to_dict()["folder"] == "Sign"


@pytest.mark.asyncio
async def test_duplicate_active_task_is_rejected_and_stop_is_idempotent():
    async def runner(_spec, stop_event):
        await stop_event.wait()

    manager = TaskManager(runner)
    spec = TaskSpec(
        kind="monitor",
        mode="persistent",
        task_name="watch",
        account="acct",
    )
    task = await manager.start(spec)
    await asyncio.sleep(0)

    with pytest.raises(TaskConflictError):
        await manager.start(spec)
    assert await manager.has_active_config("monitor", "watch")

    stopped = await manager.stop(task.id)
    assert stopped.status == "stopped"
    assert not await manager.has_active_config("monitor", "watch")
    assert await manager.stop(task.id) is stopped


@pytest.mark.asyncio
async def test_one_shot_cannot_bypass_persistent_task_active_key():
    async def runner(_spec, stop_event):
        await stop_event.wait()

    manager = TaskManager(runner)
    persistent = await manager.start(
        TaskSpec(
            kind="signer",
            mode="persistent",
            task_name="daily",
            account="acct",
        )
    )
    await asyncio.sleep(0)

    with pytest.raises(TaskConflictError):
        await manager.start(
            TaskSpec(
                kind="signer",
                mode="one_shot",
                task_name="daily",
                account="acct",
            )
        )

    await manager.stop(persistent.id)


@pytest.mark.asyncio
async def test_runner_exception_is_isolated():
    async def runner(_spec, _stop_event):
        raise ValueError("broken")

    manager = TaskManager(runner)
    task = await manager.start(
        TaskSpec(
            kind="automation",
            mode="persistent",
            task_name="rules",
            account="acct",
        )
    )
    await task.asyncio_task

    assert task.status == "failed"
    assert "ValueError" in task.error
    assert "broken" not in task.error


@pytest.mark.asyncio
async def test_stop_cancels_runner_after_timeout():
    async def runner(_spec, _stop_event):
        await asyncio.Event().wait()

    manager = TaskManager(runner, stop_timeout=0.01)
    task = await manager.start(
        TaskSpec(
            kind="signer",
            mode="persistent",
            task_name="daily",
            account="acct",
        )
    )
    await asyncio.sleep(0)

    await manager.stop(task.id)

    assert task.status == "stopped"
    assert task.finished_at is not None


@pytest.mark.asyncio
async def test_stop_timeout_also_bounds_cancellation_cleanup():
    cleanup_release = asyncio.Event()

    async def runner(_spec, _stop_event):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await cleanup_release.wait()

    manager = TaskManager(
        runner,
        stop_timeout=0.01,
        cancel_timeout=0.01,
    )
    task = await manager.start(
        TaskSpec(
            kind="signer",
            mode="persistent",
            task_name="daily",
            account="acct",
        )
    )
    await asyncio.sleep(0)
    loop = asyncio.get_running_loop()
    started_at = loop.time()

    with pytest.raises(TaskStopTimeoutError, match="任务取消清理超时"):
        await manager.stop(task.id)

    assert loop.time() - started_at < 0.1
    assert task.status == "stopping"
    cleanup_release.set()
    await task.asyncio_task
    assert task.status == "stopped"


@pytest.mark.asyncio
@pytest.mark.parametrize("cooperative", [True, False])
async def test_slow_history_does_not_cancel_stops_or_block_restart(
    tmp_path, cooperative
):
    async def runner(_spec, stop_event):
        await (stop_event if cooperative else asyncio.Event()).wait()

    history = TaskHistoryStore(tmp_path)
    manager = TaskManager(runner, stop_timeout=0.05, history=history)
    tasks = [
        await manager.start(TaskSpec("signer", "persistent", name, "acct"))
        for name in ("first", "second")
    ]
    db = sqlite3.connect(history.path)
    try:
        db.execute("BEGIN IMMEDIATE")
        stopped = await asyncio.wait_for(
            asyncio.gather(*(manager.stop(task.id) for task in tasks)), timeout=1
        )
        assert all(task.status == "stopped" for task in stopped)
        restarted = await asyncio.wait_for(manager.start(tasks[1].spec), timeout=1)
        assert restarted.id != tasks[1].id
    finally:
        db.close()
        await manager.shutdown()

    assert {row["id"] for row in history.recent(3)} == {
        tasks[0].id,
        tasks[1].id,
        restarted.id,
    }


@pytest.mark.asyncio
async def test_shutdown_stops_all_active_tasks():
    async def runner(_spec, stop_event):
        await stop_event.wait()

    manager = TaskManager(runner)
    tasks = [
        await manager.start(
            TaskSpec(
                kind="signer",
                mode="persistent",
                task_name=f"task-{index}",
                account="acct",
            )
        )
        for index in range(2)
    ]

    await manager.shutdown()

    assert [task.status for task in tasks] == ["stopped", "stopped"]
    with pytest.raises(RuntimeError, match="正在关闭"):
        await manager.start(tasks[0].spec)


@pytest.mark.asyncio
async def test_active_snapshot_excludes_one_shots_and_stopping_tasks(tmp_path):
    release = asyncio.Event()

    async def runner(spec, stop_event):
        if spec.on_login:
            spec.on_login(123)
        await stop_event.wait()
        await release.wait()

    history = TaskHistoryStore(tmp_path)
    manager = TaskManager(runner, history=history)
    keep = await manager.start(TaskSpec("automation", "persistent", "rules", "alice"))
    stop = await manager.start(TaskSpec("monitor", "persistent", "watch", "bob"))
    await manager.start(
        TaskSpec("signer", "one_shot", "daily", "alice", options={"text": "private"})
    )
    stopping = asyncio.create_task(manager.stop(stop.id))
    await stop.stop_event.wait()
    # 此时还没有终态记录。进程被强制终止时只能依赖已写入的启动参数。
    assert history.recent(10) == []
    assert history.active() == [{**keep.spec.parameters(), "user_id": 123}]
    release.set()
    await stopping
    await manager.shutdown()
    assert history.active() == [{**keep.spec.parameters(), "user_id": 123}]


@pytest.mark.asyncio
async def test_restore_isolates_failure_and_keeps_only_running_tasks(tmp_path):
    history = TaskHistoryStore(tmp_path)
    specs = [
        TaskSpec("signer", "persistent", "daily", "alice", folder="7"),
        TaskSpec("monitor", "persistent", "watch", "bob"),
        TaskSpec("automation", "persistent", "rules", "alice"),
    ]
    history.save_active([{**spec.parameters(), "user_id": 123} for spec in specs])

    async def runner(spec, stop_event):
        if spec.kind == "signer":
            raise ValueError("bad config")
        if spec.kind == "monitor":
            await stop_event.wait()

    manager = TaskManager(runner, history=history)
    await manager.restore()
    tasks = {task.spec.kind: task for task in await manager.list()}
    await tasks["signer"].asyncio_task
    await tasks["automation"].asyncio_task
    assert tasks["signer"].status == "failed"
    assert tasks["automation"].status == "completed"
    assert tasks["monitor"].status == "running"
    await manager.shutdown()
    assert history.active() == [{**specs[1].parameters(), "user_id": 123}]


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", [True, False], ids=["manual-stop", "worker-error"])
async def test_snapshot_write_error_does_not_block_stop_or_history(
    tmp_path, monkeypatch, stop
):
    ready = asyncio.Event()
    fail = asyncio.Event()

    async def runner(spec, stop_event):
        spec.on_login(123)
        ready.set()
        if stop:
            await stop_event.wait()
        else:
            await fail.wait()
            raise ValueError("worker error")

    def unavailable(_fd):
        raise OSError("snapshot unavailable")

    history = TaskHistoryStore(tmp_path)
    manager = TaskManager(runner, history=history)
    task = await manager.start(TaskSpec("monitor", "persistent", "watch", "alice"))
    await ready.wait()
    assert history.active()
    with monkeypatch.context() as patch:
        patch.setattr("tg_signer.services.os.fsync", unavailable)
        if stop:
            await manager.stop(task.id)
            assert task.stop_event.is_set()
        else:
            fail.set()
            await task.asyncio_task
    assert task.status == ("stopped" if stop else "failed")
    assert "无法更新自动恢复列表" in task.warning
    assert not list(tmp_path.glob("*.tmp"))
    (saved,) = history.recent(1)
    assert saved["status"] == task.status
    assert any(task.warning in line for line in saved["lines"])
    await manager.shutdown()
    assert history.active() == []


@pytest.mark.asyncio
async def test_terminal_task_retention_is_bounded(tmp_path):
    async def runner(spec, _stop_event):
        return spec.task_name

    manager = TaskManager(
        runner,
        retention=timedelta(days=1),
        max_terminal_tasks=1,
        history=TaskHistoryStore(tmp_path),
    )
    first = await manager.start(TaskSpec("signer", "one_shot", "first", "acct"))
    await first.asyncio_task
    second = await manager.start(TaskSpec("signer", "one_shot", "second", "acct"))
    await second.asyncio_task

    listed = await manager.list()

    assert [task.id for task in listed] == [second.id]
    with pytest.raises(TaskNotFoundError):
        await manager.get(first.id)
    restored = TaskManager(runner, history=TaskHistoryStore(tmp_path))
    assert [task.id for task in await restored.list()] == [second.id]


@pytest.mark.asyncio
async def test_worker_runtime_creates_worker_in_running_loop(tmp_path, monkeypatch):
    observed = {}

    class FakeSigner:
        def __init__(self, **kwargs):
            observed["loop"] = kwargs["loop"]
            observed["account"] = kwargs["account"]

        async def run(self, *args, **kwargs):
            observed["args"] = args
            observed["kwargs"] = kwargs
            return "done"

    monkeypatch.setattr("tg_signer.core.UserSigner", FakeSigner)
    runtime = WorkerRuntime(workdir=tmp_path, session_dir=tmp_path / "sessions")
    stop_event = asyncio.Event()

    result = await runtime.run(
        TaskSpec("signer", "one_shot", "daily", "acct", num_of_dialogs=42),
        stop_event,
    )

    assert result == "done"
    assert observed["loop"] is asyncio.get_running_loop()
    assert observed["account"] == "acct"
    assert observed["args"] == (42,)
    assert observed["kwargs"]["only_once"] is True
    assert observed["kwargs"]["stop_event"] is stop_event
    assert observed["kwargs"]["folder"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "worker_path"),
    [
        ("signer", "tg_signer.core.UserSigner"),
        ("monitor", "tg_signer.core.UserMonitor"),
        ("automation", "tg_signer.automation.UserAutomation"),
    ],
)
async def test_worker_runtime_forwards_folder_selector(
    tmp_path,
    monkeypatch,
    kind,
    worker_path,
):
    observed = {}

    class FakeWorker:
        def __init__(self, **_kwargs):
            pass

        async def run(self, *args, **kwargs):
            observed["args"] = args
            observed["kwargs"] = kwargs
            return "done"

    monkeypatch.setattr(worker_path, FakeWorker)
    runtime = WorkerRuntime(workdir=tmp_path, session_dir=tmp_path / "sessions")
    spec = TaskSpec(
        kind=kind,
        mode="persistent",
        task_name="daily",
        account="acct",
        num_of_dialogs=17,
        folder="Sign",
    )

    result = await runtime.run(spec, asyncio.Event())

    assert result == "done"
    assert observed["args"] == (17,)
    assert observed["kwargs"]["folder"] == "Sign"


@pytest.mark.asyncio
async def test_worker_runtime_runs_scheduled_message_action(tmp_path, monkeypatch):
    observed = {}

    class FakeSigner:
        def __init__(self, **_kwargs):
            pass

        async def schedule_messages(self, *args, **kwargs):
            observed["args"] = args
            observed["kwargs"] = kwargs
            return [{"at": "later"}]

    monkeypatch.setattr("tg_signer.core.UserSigner", FakeSigner)
    runtime = WorkerRuntime(workdir=tmp_path, session_dir=tmp_path)
    spec = TaskSpec(
        "signer",
        "one_shot",
        "schedule-messages",
        "acct",
        options={
            "action": "schedule_messages",
            "payload": {
                "chat_id": "@room",
                "text": "hello",
                "crontab": "0 0 * * *",
                "next_times": 20,
                "random_seconds": 10,
                "message_thread_id": 42,
            },
        },
    )

    result = await runtime.run(spec, asyncio.Event())

    assert result == [{"at": "later"}]
    assert observed["args"] == ("@room", "hello", "0 0 * * *", 20, 10)
    assert observed["kwargs"] == {"message_thread_id": 42}


@pytest.mark.asyncio
async def test_stopped_before_start_does_not_report_running():
    async def runner(*_args):
        pytest.fail("任务已停止，不应启动")

    manager = TaskManager(runner)
    task = await manager.start(TaskSpec("signer", "one_shot", "daily", "acct"))
    await manager.stop(task.id)
    assert task.status == "stopped"
    assert [line.split()[-1] for line in manager.task_log.tail(10)] == [
        "starting",
        "stopping",
        "stopped",
    ]
    assert not await manager.has_active_config("signer", "daily")
