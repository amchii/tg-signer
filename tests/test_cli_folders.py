import asyncio
from unittest.mock import AsyncMock

import pytest
from pyrogram import errors
from pyrogram.types import User

import tg_signer.cli.automation as automation_cli
import tg_signer.cli.monitor as monitor_cli
import tg_signer.cli.signer as signer_cli
from tg_signer.automation import UserAutomation
from tg_signer.config import SendTextAction, SignChatV3, SignConfigV3
from tg_signer.core import ChatFolderError, SignResult, UserMonitor, UserSigner


@pytest.mark.parametrize(
    "factory",
    [signer_cli.get_signer, monitor_cli.get_monitor, automation_cli.get_automation],
)
def test_worker_factories_accept_explicit_loop(factory, tmp_path):
    loop = asyncio.new_event_loop()
    try:
        worker = factory(
            "task",
            {
                "account": "acct",
                "proxy": None,
                "session_dir": tmp_path,
                "workdir": tmp_path,
                "session_string": None,
                "in_memory": False,
            },
            loop=loop,
        )
        assert worker.loop is loop
    finally:
        loop.close()


def test_list_folders_command(monkeypatch, invoke_cli):
    list_folders = AsyncMock()
    monkeypatch.setattr(UserSigner, "list_folders", list_folders)

    result = invoke_cli("list-folders")

    assert result.exit_code == 0, result.output
    list_folders.assert_awaited_once_with()


@pytest.mark.parametrize(
    "args, method",
    [
        (["login", "--from-folder", "Sign"], "login"),
        (["run", "--from-folder", "Sign", "task"], "run"),
        (["run-once", "--from-folder", "Sign", "task"], "run_once"),
        (
            ["multi-run", "--account", "account-a", "--from-folder", "Sign", "task"],
            "run",
        ),
    ],
)
def test_signer_commands_forward_folder(monkeypatch, invoke_cli, args, method):
    operation = AsyncMock()
    monkeypatch.setattr(UserSigner, method, operation)

    result = invoke_cli(*args)

    assert result.exit_code == 0, result.output
    operation.assert_awaited_once_with(50, folder="Sign")


@pytest.mark.parametrize(
    ("proxy", "port"),
    [
        ("socks4://localhost", 1080),
        ("socks5://localhost", 1080),
        ("http://localhost", 8080),
        ("socks5://localhost:7890", 7890),
    ],
)
def test_login_runs_with_kurigram_client(monkeypatch, invoke_cli, proxy, port):
    loops = []

    async def login(self, num_of_dialogs, folder=None):
        assert self.app.proxy.port == port
        assert asyncio.get_running_loop() is self.loop
        loops.append(asyncio.get_running_loop())

    monkeypatch.setattr(UserSigner, "login", login)
    result = invoke_cli("--proxy", proxy, "login")

    assert result.exit_code == 0, result.exception
    assert len(loops) == 1
    assert not loops[0].is_closed()


@pytest.mark.parametrize(
    ("args", "expected_tasks", "shared_client"),
    [
        (["run", "a", "b"], [("a", "main"), ("b", "main")], True),
        (
            ["multi-run", "-a", "first", "-a", "second", "task"],
            [("task", "first"), ("task", "second")],
            False,
        ),
    ],
)
def test_signer_batch_shares_one_loop(
    monkeypatch, invoke_cli, args, expected_tasks, shared_client
):
    tasks = []
    loops = []
    clients = []

    async def run(self, num_of_dialogs, folder=None):
        assert asyncio.get_running_loop() is self.loop
        tasks.append((self.task_name, self.app.name))
        clients.append(self.app)
        loops.append(asyncio.get_running_loop())
        await asyncio.sleep(0)
        assert len(tasks) == 2

    monkeypatch.setattr(UserSigner, "run", run)
    result = invoke_cli("--account", "main", *args)

    assert result.exit_code == 0, result.exception
    assert tasks == expected_tasks
    assert (clients[0] is clients[1]) is shared_client
    assert loops[0] is loops[1]
    assert not loops[0].is_closed()


@pytest.mark.parametrize(
    "command, worker", [("automation", UserAutomation), ("monitor", UserMonitor)]
)
def test_subsystem_run_commands_forward_folder(
    monkeypatch, invoke_cli, command, worker
):
    run = AsyncMock()
    monkeypatch.setattr(worker, "run", run)

    result = invoke_cli(command, "run", "--from-folder", "Sign", "task")

    assert result.exit_code == 0, result.output
    run.assert_awaited_once_with(20, folder="Sign")


def test_folder_errors_are_reported_as_click_errors(monkeypatch, invoke_cli):
    login = AsyncMock(side_effect=ChatFolderError("folder error"))
    monkeypatch.setattr(UserSigner, "login", login)

    result = invoke_cli("login", "--from-folder", "Missing")

    assert result.exit_code == 1
    assert "Error: folder error" in result.output


def test_local_run_once_returns_failure_if_no_chats_succeeded(monkeypatch, invoke_cli):
    failure = SignResult(total=1, failed_chats=["@bad"])
    monkeypatch.setattr(UserSigner, "run_once", AsyncMock(return_value=failure))

    result = invoke_cli("run-once", "daily")

    assert result.exit_code == 1
    assert "所有聊天签到失败" in result.output


def test_local_run_once_does_not_replay_chats_on_revocation(
    signer_factory, telegram_server, monkeypatch, invoke_cli
):
    signer = signer_factory(session_string=telegram_server.session_string)
    signer.user = User(id=1)
    signer.write_config(
        SignConfigV3(
            chats=[
                SignChatV3(
                    chat_id=i, actions=[SendTextAction(text="test")], action_interval=0
                )
                for i in (1, 2)
            ],
            sign_at="0 6 * * *",
            sign_interval=0,
        )
    )
    attempts = []

    async def sign(chat):
        attempts.append(chat.chat_id)
        if chat.chat_id == 2:
            raise errors.SessionRevoked()

    monkeypatch.setattr(signer, "sign_a_chat", sign)
    backoff = AsyncMock(side_effect=AssertionError("授权失效不应重试"))
    monkeypatch.setattr(signer, "sleep_or_stop", backoff)
    monkeypatch.setattr(signer_cli, "get_signer", lambda *_: signer)

    result = invoke_cli("run-once", "task")

    backoff.assert_not_awaited()
    assert result.exit_code == 1
    assert "tg-signer login" in result.output
    assert attempts == [1, 2]
    assert signer.user is None
    assert not signer.sign_record_store.has_records(signer.task_name, "1")
    assert telegram_server.started == telegram_server.stopped
