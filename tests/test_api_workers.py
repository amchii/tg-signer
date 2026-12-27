"""API 到真实 Worker 的离线集成测试，仅替换 Telegram Session 网络边界。"""

import asyncio
import json
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pyrogram import errors, raw

from tests.test_api import AUTH, TOKEN
from tg_signer import core
from tg_signer.api import ApiSettings, create_app
from tg_signer.config import (
    AutomationConfig,
    MonitorConfig,
    ReplyByCalculationProblemAction,
    SendTextAction,
    SignChatV3,
    SignConfigV3,
)
from tg_signer.locks import SESSION_LEASES
from tg_signer.services import TaskHistoryStore
from tg_signer.task_manager import TaskSpec

CHAT = -1000000000005


@pytest.fixture
def settings(tmp_path, telegram_server, monkeypatch):
    monkeypatch.setattr(core, "_API_MIN_INTERVAL_SECONDS", 0)
    telegram_server.responses[raw.functions.contacts.ResolveUsername] = (
        errors.UsernameNotOccupied("bad")
    )
    telegram_server.responses[raw.functions.messages.SendMessage] = lambda q: (
        telegram_server.updates(telegram_server.message(text=q.message))
    )
    return ApiSettings(
        workdir=tmp_path / "state",
        session_dir=tmp_path / "sessions",
        log_dir=tmp_path / "logs",
        api_token=TOKEN,
        session_string=telegram_server.session_string,
        in_memory=True,
    )


def configure(client, *chats, action=None):
    payload = SignConfigV3(
        chats=[
            SignChatV3(
                chat_id=chat,
                action_interval=0,
                actions=[action or SendTextAction(text="test")],
            )
            for chat in chats
        ],
        sign_at="0 6 * * *",
        sign_interval=0,
    ).to_jsonable()
    assert client.put("/api/v1/configs/signer/daily", json=payload).status_code == 200


def run_once(client, **options):
    response = client.post(
        "/api/v1/actions/run-once",
        json={"task_name": "daily", "num_of_dialogs": 1, **options},
    )
    assert response.status_code == 202
    task_id = response.json()["id"]
    for _ in range(300):
        task = client.get(f"/api/v1/tasks/{task_id}").json()
        if task["status"] in ("completed", "failed", "stopped"):
            return task
        time.sleep(0.02)
    pytest.fail("单次签到未结束")


@pytest.mark.parametrize(
    ("chats", "outcome", "succeeded"),
    [
        ([CHAT], "success", 1),
        ([CHAT, "@bad"], "partial", 1),
        (["@bad"], "failed", 0),
        ([], "empty", 0),
    ],
)
def test_sign_results_and_records(settings, chats, outcome, succeeded):
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, *chats)
        task = run_once(client)
        assert task["status"] == ("completed" if succeeded else "failed")
        assert task["result"] == {
            "outcome": outcome,
            "total": len(chats),
            "succeeded": succeeded,
            "failed": len(chats) - succeeded,
            "failed_chats": ["@bad"] if "@bad" in chats else [],
        }
        assert bool(task["error"]) == (not succeeded)
        assert bool(client.get("/api/v1/sign-records").json()) == bool(succeeded)
        assert not (settings.session_dir / "my_account.session_string").exists()


@pytest.mark.parametrize("warm_login", [True, False])
def test_missing_folder_warns_and_runs_configured_chat_only(
    settings, telegram_server, warm_login
):
    telegram_server.responses[raw.functions.messages.GetDialogFilters] = (
        raw.types.messages.DialogFilters(filters=[])
    )
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        if warm_login:
            assert run_once(client)["status"] == "completed"
        before = len(telegram_server.queries)
        task = run_once(client, folder="Missing")
        assert task["status"] == "completed"
        assert task["result"]["succeeded"] == 1
        assert "重新选择 Folder" in task["warning"]
        assert task["error"] is None
        lines = client.get("/api/v1/logs/signer.log").json()["lines"]
        assert any("WARNING" in line and "Missing" in line for line in lines)
        run_log = client.get(f"/api/v1/tasks/{task['id']}/logs").json()
        assert any(task["warning"] in line for line in run_log["lines"])
        queries = telegram_server.queries[before:]
        assert not any(
            isinstance(q, raw.functions.messages.GetDialogs) for q in queries
        )
        assert any(
            isinstance(q, raw.functions.messages.GetDialogFilters) for q in queries
        )
        sent = [q for q in queries if isinstance(q, raw.functions.messages.SendMessage)]
        assert len(sent) == 1 and sent[0].peer.channel_id == telegram_server.channel.id
        cached = client.get("/api/v1/folders").json()
        assert cached["updated_at"] and cached["folders"] == []


def test_missing_ai_config_does_not_prompt(settings, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("不应交互"))
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT, action=ReplyByCalculationProblemAction())
        task = run_once(client)
        assert task["status"] == "failed"
        assert "llm-config" in task["error"]


def test_missing_session_fails_without_connecting(settings, monkeypatch):
    settings = replace(settings, session_string=None, in_memory=False)

    async def unexpected(*args):
        pytest.fail("未登录的服务端账号不应建立连接")

    monkeypatch.setattr(core.Client, "connect", unexpected)
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        task = run_once(client)
        assert task["status"] == "failed"
        assert "tg-signer login" in task["error"]
        response = client.post(
            "/api/v1/actions/send-text", json={"chat_id": CHAT, "text": "offline"}
        )
        assert response.status_code == 409
        assert "tg-signer login" in response.json()["error"]["message"]


def test_shared_workers_release_handlers_on_shutdown(settings, telegram_server):
    config = settings.workdir / "automations" / "rules" / "config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps(AutomationConfig().to_jsonable()))
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        assert (
            client.put(
                "/api/v1/configs/monitor/watch",
                json=MonitorConfig(match_cfgs=[]).to_jsonable(),
            ).status_code
            == 200
        )
        ids = {}
        for kind, name in (
            ("monitor", "watch"),
            ("automation", "rules"),
            ("signer", "daily"),
        ):
            response = client.post(
                "/api/v1/tasks",
                json={"kind": kind, "task_name": name, "num_of_dialogs": 1},
            )
            assert response.status_code == 201
            ids[kind] = response.json()["id"]
        for _ in range(300):
            if (
                len(core._CLIENT_INSTANCES) == 1
                and len(next(iter(core._CLIENT_INSTANCES.values())).dispatcher.groups)
                == 2
                and client.get("/api/v1/sign-records").json()
                and "下次运行时间" in client.get("/api/v1/logs/signer.log").text
            ):
                break
            time.sleep(0.02)
        else:
            pytest.fail("共享会话任务未就绪")
        (app,) = core._CLIENT_INSTANCES.values()
        assert core._CLIENT_REFS[app.key] == 3
        for kind, marker in {
            "signer": "下次运行时间",
            "monitor": "开始监控",
            "automation": "开始自动化运行",
        }.items():
            log = client.get(f"/api/v1/tasks/{ids[kind]}/logs").json()
            assert log["status"] == "running"
            assert any(marker in line for line in log["lines"])
            if kind != "signer":
                assert not any("下次运行时间" in line for line in log["lines"])
        assert (
            client.post(f"/api/v1/tasks/{ids['monitor']}/stop").json()["status"]
            == "stopped"
        )
        stopped = client.get(f"/api/v1/tasks/{ids['monitor']}/logs?tail=1").json()
        assert stopped["status"] == "stopped"
        assert len(stopped["lines"]) == 1
        assert "任务已停止" in stopped["lines"][0]
        assert len(app.dispatcher.groups) == 1
    assert not app.dispatcher.groups
    assert not core._CLIENT_REFS[app.key]
    assert not SESSION_LEASES._states
    assert len(telegram_server.started) == len(telegram_server.stopped)


def test_recovered_signer_obeys_schedule_and_fixed_account(
    settings, telegram_server, monkeypatch
):
    now = core.get_now().replace(hour=12)
    monkeypatch.setattr(core, "get_now", lambda: now)
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        assert run_once(client)["status"] == "completed"
    core.forget_client(next(iter(core._CLIENT_INSTANCES)))
    history = TaskHistoryStore(settings.workdir)
    history.save_active(
        [
            {
                **TaskSpec("signer", "persistent", "daily", account).parameters(),
                "user_id": telegram_server.me.id,
            }
            for account in ("other", settings.account)
        ]
    )
    with TestClient(create_app(settings), headers=AUTH) as client:
        for _ in range(200):
            if "下次运行时间" in client.get("/api/v1/logs/signer.log").text:
                break
            time.sleep(0.02)
        else:
            pytest.fail("恢复后未继续调度")
        tasks = {
            task["account"]: task
            for task in client.get("/api/v1/tasks").json()
            if task["mode"] == "persistent"
        }
        assert tasks["other"]["status"] == "failed"
        assert "绑定其他账户" in tasks["other"]["error"]
        assert tasks[settings.account]["status"] == "running"
        assert (
            sum(
                isinstance(query, raw.functions.messages.SendMessage)
                for query in telegram_server.queries
            )
            == 1
        )
    assert [item["account"] for item in history.active()] == [settings.account]
    assert telegram_server.session_string not in history.active_path.read_text()


@pytest.mark.parametrize("restart_hour", [1, 8])
def test_recovered_signer_runs_only_when_due_after_midnight(
    settings, telegram_server, monkeypatch, restart_hour
):
    first = now = datetime.fromisoformat("2026-04-01T06:00:00+08:00")
    monkeypatch.setattr(core, "get_now", lambda: now)
    sent = []
    waiting = threading.Event()

    def send(query):
        sent.append(now)
        return telegram_server.updates(telegram_server.message(text=query.message))

    async def advance_to_schedule(stop_event, seconds):
        nonlocal now
        if now.hour < 6:
            now += timedelta(seconds=seconds)
            return False
        waiting.set()
        await stop_event.wait()
        return True

    telegram_server.responses[raw.functions.messages.SendMessage] = send
    monkeypatch.setattr(
        core.UserSigner, "sleep_or_stop", staticmethod(advance_to_schedule)
    )
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        client.post("/api/v1/tasks", json={"kind": "signer", "task_name": "daily"})
        assert waiting.wait(timeout=5)
        assert sent == [first]

    core.forget_client(next(iter(core._CLIENT_INSTANCES)))
    waiting.clear()
    now = first.replace(day=2, hour=restart_hour)
    with TestClient(create_app(settings), headers=AUTH):
        assert waiting.wait(timeout=5)
        assert sent == [first, first.replace(day=2, hour=max(6, restart_hour))]


def test_recovery_rejects_different_telegram_user_with_same_account(
    settings, telegram_server
):
    history = TaskHistoryStore(settings.workdir)
    spec = TaskSpec("signer", "persistent", "daily", settings.account)
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
    history.save_active([{**spec.parameters(), "user_id": telegram_server.me.id + 1}])
    with TestClient(create_app(settings), headers=AUTH) as client:
        for _ in range(100):
            (task,) = client.get("/api/v1/tasks").json()
            if task["status"] == "failed":
                break
            time.sleep(0.02)
        assert task["status"] == "failed"
        assert "Telegram 用户与原任务不一致" in task["error"]
        assert not any(
            isinstance(
                q,
                (raw.functions.messages.GetDialogs, raw.functions.messages.SendMessage),
            )
            for q in telegram_server.queries
        )
    assert history.active() == []


def test_recovery_without_memory_session_requires_login(settings, telegram_server):
    settings = replace(settings, session_string=None, in_memory=True)
    history = TaskHistoryStore(settings.workdir)
    history.save_active(
        [
            {
                **TaskSpec("monitor", "persistent", "watch", "alice").parameters(),
                "user_id": 123,
            }
        ]
    )
    with TestClient(create_app(settings), headers=AUTH) as client:
        (task,) = client.get("/api/v1/tasks").json()
        assert task["status"] == "failed"
        assert "重新登录" in task["error"]
        assert not telegram_server.started
    assert history.active() == []


def test_task_error_hides_internal_details(settings, monkeypatch):
    async def fail_discovery(*args):
        raise OSError(f"{settings.session_dir}/secret.session_string test-credential")

    monkeypatch.setattr(core.UserSigner, "_discover_chats", fail_discovery)
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        task = run_once(client)
        assert task["status"] == "failed"
        assert "OSError" in task["error"]
        body = client.get("/api/v1/tasks").text
        assert str(settings.session_dir) not in body
        assert "test-credential" not in body
        progress = client.get("/api/v1/logs/signer.log").text
        assert "签到任务失败" in progress
        assert "test-credential" not in progress
        assert str(settings.session_dir) not in progress
        run_log = client.get(f"/api/v1/tasks/{task['id']}/logs").json()
        assert task["error"] in run_log["lines"][-1]
        assert "test-credential" not in str(run_log)
        response = client.post(
            "/api/v1/actions/run-once",
            json={"task_name": "daily", "session_string": "test-credential"},
        )
        assert response.status_code == 422
        assert "test-credential" not in response.text


@pytest.mark.asyncio
async def test_server_disallows_interactive_fallbacks(signer_factory):
    worker = signer_factory(interactive=False)
    with pytest.raises(core.WorkerError, match="配置不存在"):
        worker.load_config()
    with pytest.raises(core.LoginRequired):
        await worker.login()


def test_failed_rerun_keeps_last_success(settings):
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        assert run_once(client)["status"] == "completed"
        previous = client.get("/api/v1/sign-records").json()
        assert previous
        configure(client, "@bad")
        assert run_once(client)["status"] == "failed"
        assert client.get("/api/v1/sign-records").json() == previous


def test_in_memory_server_recovers_after_console_login(settings, telegram_server):
    settings = replace(settings, session_string=None, in_memory=True)
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        first = run_once(client)
        assert first["status"] == "failed"
        assert "tg-signer login" in first["error"]
        assert not telegram_server.started
        response = client.post(
            "/api/v1/accounts/login",
            json={
                "account": settings.account,
                "session_string": telegram_server.session_string,
            },
        )
        assert response.json() == {"step": "done"}
        second = run_once(client)
        assert second["status"] == "completed", second["error"]
        assert second["result"]["succeeded"] == 1
        assert telegram_server.started == telegram_server.stopped


def test_api_exposes_only_task_events(settings, monkeypatch):
    async def fail_discovery(*args):
        raise OSError(
            f"{settings.session_dir}/test.session_string synthetic-error-marker"
        )

    monkeypatch.setattr(core.UserSigner, "_discover_chats", fail_discovery)
    settings.log_dir.mkdir()
    for name in ("tasks.log", "tg-signer.log", "error.log", "warn.log"):
        (settings.log_dir / name).write_text("synthetic-error-marker")
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        task = run_once(client)
        assert task["status"] == "failed"
        assert client.get("/api/v1/logs").json() == ["signer.log", "tasks.log"]
        for name in ("tg-signer.log", "error.log", "warn.log"):
            assert client.get(f"/api/v1/logs/{name}").status_code == 404
        response = client.get("/api/v1/logs/tasks.log")
        assert response.status_code == 200
        assert "synthetic-error-marker" not in response.text
        assert str(settings.session_dir) not in response.text
        lines = response.json()["lines"]
        assert task["id"] in lines[-1] and "failed" in lines[-1]
        assert "running" in lines[-2]
        assert client.get("/api/v1/logs/tasks.log?tail=1").json()["lines"] == lines[-1:]
        assert client.get("/api/v1/logs/tasks.log?tail=2001").status_code == 422
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.get("/api/v1/logs/tasks.log").json()["lines"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("server_first", [True, False])
async def test_shared_client_login_mode_is_per_worker(
    signer_factory, monkeypatch, server_first
):
    first = signer_factory(interactive=not server_first)
    second = signer_factory(interactive=server_first)
    server, local = (first, second) if server_first else (second, first)
    assert server.app is local.app
    prompts = []

    async def prompt(_self):
        prompts.append("login")
        raise RuntimeError("local prompt")

    async def start():
        await server.app.authorize()

    server.app.storage.database.touch()
    monkeypatch.setattr(core.BaseClient, "authorize", prompt)
    monkeypatch.setattr(server.app, "start", start)
    with pytest.raises(core.LoginRequired):
        await server.login()
    assert not prompts
    with pytest.raises(RuntimeError, match="local prompt"):
        await local.login()
    assert prompts == ["login"]
    with pytest.raises(core.LoginRequired):
        await server.login()
    assert prompts == ["login"]
    assert not SESSION_LEASES._states


def test_session_revoked_during_action_is_reported(settings, telegram_server):
    telegram_server.responses[raw.functions.messages.SendMessage] = (
        errors.SessionRevoked()
    )
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        task = run_once(client)
        assert task["status"] == "failed"
        assert "tg-signer login" in task["error"]
        assert not core._LOGIN_USERS
        response = client.post(
            "/api/v1/actions/send-text", json={"chat_id": CHAT, "text": "offline"}
        )
        assert response.status_code == 409
        assert "tg-signer login" in response.json()["error"]["message"]
    assert not SESSION_LEASES._states


@pytest.mark.parametrize(
    ("in_memory", "names"), [(False, ["first", "shared"]), (True, [])]
)
def test_accounts_respect_session_mode(settings, in_memory, names):
    settings = replace(
        settings, session_string=None, in_memory=in_memory, account="shared"
    )
    settings.session_dir.mkdir()
    for file in (
        "shared.session",
        "shared.session_string",
        "first.session",
        "second.session_string",
        "ignored.session-journal",
    ):
        (settings.session_dir / file).write_text("never-expose")
    (settings.session_dir / "directory.session").mkdir()
    (settings.session_dir / "link.session").symlink_to(
        settings.session_dir / "first.session"
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/accounts").status_code == 401
        assert client.get("/api/v1/folders").status_code == 401
        listing = client.get("/api/v1/accounts", headers=AUTH)
        assert listing.json() == {
            "default_account": "shared",
            "fixed": False,
            "in_memory": in_memory,
            "accounts": names,
            "profiles": {},
        }
        assert (
            client.get("/api/v1/folders?account=missing", headers=AUTH).status_code
            == 404
        )
        assert (
            client.get("/api/v1/folders?account=../bad", headers=AUTH).status_code
            == 422
        )


def test_fixed_session_lists_one_account_and_rejects_other_names(
    settings, telegram_server
):
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.get("/api/v1/accounts").json() == {
            "default_account": "my_account",
            "fixed": True,
            "in_memory": True,
            "accounts": ["my_account"],
            "profiles": {},
        }
        assert client.get("/api/v1/folders?account=other").status_code == 422
        configure(client, CHAT)
        result = client.post(
            "/api/v1/actions/run-once", json={"account": "other", "task_name": "daily"}
        )
        assert result.json()["error"]["code"] == "fixed_account"
        assert not telegram_server.started


@pytest.mark.parametrize("memory", [False, True])
def test_first_check_in_from_empty_console(settings, telegram_server, memory):
    settings = replace(settings, session_string=None, in_memory=memory)
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.get("/api/v1/accounts").json()["accounts"] == []
        assert client.post(
            "/api/v1/accounts/login",
            json={"account": "alice", "session_string": telegram_server.session_string},
        ).json() == {"step": "done"}
        chat = client.post("/api/v1/chats/refresh", json={"account": "alice"}).json()[0]
        assert client.get("/api/v1/chats?account=alice").json()["chats"] == [chat]
        topic = client.get(
            "/api/v1/actions/topics", params={"account": "alice", "chat_id": chat["id"]}
        ).json()["topics"][0]
        config = {
            "sign_at": "08:30",
            "sign_interval": 0,
            "chats": [
                {
                    "chat_id": chat["id"],
                    "message_thread_id": topic["id"],
                    "actions": [{"action": 1, "text": "checkin"}],
                    "action_interval": 0,
                }
            ],
        }
        path = "/api/v1/configs/signer/daily"
        assert client.post(path + "/validate", json=config).status_code == 200
        assert client.put(path, json=config).status_code == 200
        task = run_once(client, account="alice")
        assert task["result"]["outcome"] == "success"
        sent = [
            q
            for q in telegram_server.queries
            if isinstance(q, raw.functions.messages.SendMessage)
        ]
        assert len(sent) == 1
        assert not (settings.session_dir / "alice.session_string").exists()
        assert (settings.session_dir / "alice.session").exists() == (not memory)
        assert sent[0].message == "checkin"
        assert sent[0].reply_to.reply_to_msg_id == topic["id"]
        assert client.get("/api/v1/sign-records").json()


def assert_discovered_topic(client, telegram_server):
    # 断开后，私有论坛不能靠 access_hash=0 重新解析。
    before = len(telegram_server.queries)
    with patch.dict(
        telegram_server.responses,
        {raw.functions.channels.GetChannels: errors.ChannelInvalid()},
    ):
        response = client.get(f"/api/v1/actions/topics?chat_id={CHAT}")
    assert response.status_code == 200
    topics = response.json()["topics"]
    assert topics[0]["id"] == 7 and topics[0]["name"] == "Check-in"
    queries = telegram_server.queries[before:]
    request = next(
        q for q in queries if isinstance(q, raw.functions.messages.GetForumTopics)
    )
    assert request.peer.access_hash == telegram_server.channel.access_hash
    assert not any(isinstance(q, raw.functions.messages.GetDialogs) for q in queries)


def test_refresh_chats_and_select_topic(settings, telegram_server):
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/chats").status_code == 401
        assert client.post("/api/v1/chats/refresh", json={}).status_code == 401
        client.headers.update(AUTH)
        assert client.get("/api/v1/chats").json() == {"updated_at": None, "chats": []}
        assert not telegram_server.started
        for _ in range(2):
            response = client.post("/api/v1/chats/refresh", json={"num_of_dialogs": 1})
            chats = response.json()
            assert chats[0]["id"] == CHAT
            assert chats[0]["is_forum"] is True
            assert client.get("/api/v1/users/123456/chats").json() == chats
        assert "access_hash" not in response.text
        assert_discovered_topic(client, telegram_server)
        assert (
            sum(
                isinstance(q, raw.functions.messages.GetDialogs)
                for q in telegram_server.queries
            )
            == 2
        )
    assert not SESSION_LEASES._states


def test_recent_chats_from_disk_after_restart(settings, telegram_server):
    with TestClient(create_app(settings), headers=AUTH) as client:
        chats = client.post("/api/v1/chats/refresh", json={}).json()
    path = settings.workdir / "users" / "123456" / "latest_chats.json"
    count = len(telegram_server.started)
    with TestClient(create_app(settings), headers=AUTH) as client:
        snapshot = client.get("/api/v1/chats").json()
        assert snapshot["chats"] == chats
        timestamp = datetime.fromisoformat(
            snapshot["updated_at"].replace("Z", "+00:00")
        )
        assert timestamp.timestamp() == pytest.approx(path.stat().st_mtime, abs=1e-6)
        path.write_text("[]", encoding="utf-8")
        empty = client.get("/api/v1/chats").json()
        assert empty["chats"] == [] and empty["updated_at"] is not None
        path.unlink()
        assert client.get("/api/v1/chats").json() == {"updated_at": None, "chats": []}
        assert len(telegram_server.started) == count


def test_discover_folders_and_run_by_id(settings, telegram_server):
    peer = raw.types.InputPeerChannel(channel_id=5, access_hash=43)
    telegram_server.responses[raw.functions.messages.GetDialogFilters] = (
        raw.types.messages.DialogFilters(
            filters=[
                raw.types.DialogFilter(
                    id=i,
                    title=raw.types.TextWithEntities(text="Sign", entities=[]),
                    pinned_peers=[peer],
                    include_peers=[peer],
                    exclude_peers=[],
                    bots=(i == 8),
                )
                for i in (7, 8)
            ]
        )
    )
    telegram_server.responses[raw.functions.messages.GetPeerDialogs] = (
        raw.types.messages.PeerDialogs(
            dialogs=[],
            messages=[],
            users=[telegram_server.me],
            chats=[telegram_server.channel],
            state=raw.types.updates.State(pts=1, qts=0, date=0, seq=1, unread_count=0),
        )
    )
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.get("/api/v1/folders").json() == {
            "updated_at": None,
            "folders": [],
        }
        assert not telegram_server.started
        response = client.post(
            "/api/v1/folders/refresh", json={"account": "my_account"}
        )
        assert response.status_code == 200
        assert response.json()["updated_at"]
        assert response.json()["folders"] == [
            {"id": 7, "name": "Sign", "dynamic_rules": [], "chat_count": 1},
            {"id": 8, "name": "Sign", "dynamic_rules": ["机器人"], "chat_count": None},
        ]
        assert not SESSION_LEASES._states
        count = len(telegram_server.queries)
        assert client.get("/api/v1/folders").json() == response.json()
        assert (
            client.get("/api/v1/accounts").json()["profiles"]["my_account"]["user_id"]
            == telegram_server.me.id
        )
        assert len(telegram_server.queries) == count
        user_dir = settings.workdir / "users" / "123456"
        (user_dir / "latest_chats.json").write_text('[{"id": 123}]', encoding="utf-8")
        before = client.get("/api/v1/chats").json()
        assert before["chats"] == [{"id": 123}]
        chats = client.post("/api/v1/chats/refresh", json={"folder": "7"}).json()
        assert [c["id"] for c in chats] == [CHAT]
        assert_discovered_topic(client, telegram_server)
        for folder in ("8", "missing"):
            assert (
                client.post(
                    "/api/v1/chats/refresh", json={"folder": folder}
                ).status_code
                == 409
            )
        assert client.get("/api/v1/users/123456/chats").json() == before["chats"]
        assert client.get("/api/v1/chats").json() == before
        assert not any(
            isinstance(q, raw.functions.messages.GetDialogs)
            for q in telegram_server.queries
        )
        configure(client, CHAT)
        assert run_once(client, folder="7")["status"] == "completed"
        assert run_once(client, folder="8")["status"] == "failed"
    assert not SESSION_LEASES._states


def test_task_logs_are_isolated_across_runs_of_same_config(settings):
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/api/v1/tasks/unknown/logs").status_code == 401
        client.headers.update(AUTH)
        assert client.get("/api/v1/tasks/unknown/logs").status_code == 404
        configure(client, CHAT, action=SendTextAction(text="private-body"))
        first = run_once(client)
        configure(client, "@bad")
        second = run_once(client)

        path = f"/api/v1/tasks/{first['id']}/logs"
        log = client.get(path).json()
        assert log["task_id"] == first["id"]
        assert log["status"] == "completed"
        assert "正在启动任务" in log["lines"][0]
        assert "任务已完成" in log["lines"][-1]
        assert "本轮签到成功 1/1" in str(log)
        assert "@bad" not in str(log)
        assert "private-body" not in str(log)
        assert client.get(path + "?tail=2").json()["lines"] == log["lines"][-2:]
        assert client.get(path + "?tail=501").status_code == 422
        assert client.get(path + "?tail=0").status_code == 422
        failed = client.get(f"/api/v1/tasks/{second['id']}/logs").json()
        assert failed["status"] == "failed"
        assert "@bad" in str(failed)
        assert str(CHAT) not in str(failed)
        assert second["error"] in failed["lines"][-1]
        assert "lines" not in client.get("/api/v1/tasks").text
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.get(path).json() == log
        assert client.get(f"/api/v1/tasks/{second['id']}/logs").json() == failed
        assert client.get("/api/v1/tasks").json() == [second, first]
        assert client.get("/api/v1/logs/signer.log").json()["lines"] == []


def test_sign_log_contains_progress_without_diagnostics(settings, telegram_server):
    marker = "private-message-marker"
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT, "@bad", action=SendTextAction(text=marker))
        assert run_once(client)["result"]["outcome"] == "partial"
        response = client.get("/api/v1/logs/signer.log")
        assert response.status_code == 200
        lines = response.json()["lines"]
        body = "\n".join(lines)
        for detail in (
            "my_account",
            "daily",
            str(CHAT),
            "开始执行",
            "等待处理动作",
            "发送普通文本",
            "处理完成",
            "@bad",
            "签到失败",
            "本轮签到成功 1/2",
        ):
            assert detail in body
        for value in (
            marker,
            "Traceback",
            str(settings.workdir),
            telegram_server.session_string,
            "core.py",
        ):
            assert value not in body
        assert (
            client.get("/api/v1/logs/signer.log?tail=1").json()["lines"] == lines[-1:]
        )
        assert marker not in client.get("/api/v1/logs/tasks.log").text
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.get("/api/v1/logs/signer.log").json()["lines"] == []


def test_folder_cache_offline_across_restart_and_failed_refresh(
    settings, telegram_server
):
    telegram_server.responses[raw.functions.messages.GetDialogFilters] = (
        raw.types.messages.DialogFilters(
            filters=[
                raw.types.DialogFilter(
                    id=12,
                    title=raw.types.TextWithEntities(text="Daily", entities=[]),
                    pinned_peers=[],
                    include_peers=[],
                    exclude_peers=[],
                )
            ]
        )
    )
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/v1/folders/refresh", json={}).status_code == 401
        assert not telegram_server.started
        cached = client.post("/api/v1/folders/refresh", json={}, headers=AUTH).json()
        assert cached["folders"][0]["name"] == "Daily"
    path = settings.workdir / "users" / str(telegram_server.me.id) / "folders.json"
    assert json.loads(path.read_text()) == cached
    before = len(telegram_server.started)
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.get("/api/v1/folders").json() == cached
        assert len(telegram_server.started) == before
        telegram_server.responses[raw.functions.messages.GetDialogFilters] = (
            errors.BadRequest()
        )
        assert client.post("/api/v1/folders/refresh", json={}).status_code == 502
        assert client.get("/api/v1/folders").json() == cached
    with TestClient(
        create_app(replace(settings, session_string="different-test-session")),
        headers=AUTH,
    ) as client:
        assert client.get("/api/v1/folders").json() == {
            "updated_at": None,
            "folders": [],
        }


def test_timeout_during_client_start_disconnects_before_releasing_lease(
    settings, telegram_server, monkeypatch
):
    original_invoke = telegram_server.invoke
    original_stop = core.Session.stop
    lease_during_stop = []

    async def observe_stop(session):
        lease_during_stop.append(bool(SESSION_LEASES._states))
        await original_stop(session)

    monkeypatch.setattr(core.Session, "stop", observe_stop)

    async def delay_state(query):
        if isinstance(query, raw.functions.updates.GetState):
            await asyncio.sleep(10)
        return await original_invoke(query)

    monkeypatch.setattr(telegram_server, "invoke", delay_state)
    telegram_server.responses[raw.functions.messages.GetDialogFilters] = (
        raw.types.messages.DialogFilters(filters=[])
    )
    with TestClient(
        create_app(replace(settings, request_timeout=0.25)), headers=AUTH
    ) as client:
        response = client.post("/api/v1/folders/refresh", json={})
        assert response.status_code == 504
        (app,) = core._CLIENT_INSTANCES.values()
        assert not app.is_connected and not app.is_initialized
        assert len(telegram_server.started) == len(telegram_server.stopped) == 1
        assert lease_during_stop == [True]
        assert not SESSION_LEASES._states and not core._CLIENT_REFS[app.key]
        monkeypatch.setattr(telegram_server, "invoke", original_invoke)
        assert client.post("/api/v1/folders/refresh", json={}).status_code == 200
        assert len(telegram_server.started) == len(telegram_server.stopped) == 2


def test_memory_login_is_process_local(settings, telegram_server):
    settings = replace(settings, session_string=None)
    settings.session_dir.mkdir()
    legacy = settings.session_dir / "my_account.session_string"
    legacy.write_bytes(b"\xff")
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.get("/api/v1/accounts").json()["accounts"] == []
        response = client.post(
            "/api/v1/accounts/login",
            json={
                "account": settings.account,
                "session_string": telegram_server.session_string,
            },
        )
        assert response.json() == {"step": "done"}
        configure(client, CHAT)
        assert run_once(client)["status"] == "completed"
        assert not (settings.session_dir / "my_account.session").exists()
        assert legacy.read_bytes() == b"\xff"
        assert not any(
            telegram_server.session_string.encode() in f.read_bytes()
            for f in settings.workdir.rglob("*")
            if f.is_file()
        )

    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.get("/api/v1/accounts").json()["accounts"] == []
        assert run_once(client)["status"] == "failed"
    assert not SESSION_LEASES._states


def test_missing_folder_warning_visible_while_scheduled(settings, telegram_server):
    telegram_server.responses[raw.functions.messages.GetDialogFilters] = (
        raw.types.messages.DialogFilters(filters=[])
    )
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        response = client.post(
            "/api/v1/tasks",
            json={"kind": "signer", "task_name": "daily", "folder": "7"},
        )
        assert response.status_code == 201
        task_url = f"/api/v1/tasks/{response.json()['id']}"
        for _ in range(100):
            if "下次运行时间" in client.get("/api/v1/logs/signer.log").text:
                break
            time.sleep(0.02)
        else:
            pytest.fail("缺失 Folder 后未继续调度")
        task = client.get(task_url).json()
        assert task["status"] == "running"
        assert "重新选择 Folder" in task["warning"]
        assert task["warning"] == client.get("/api/v1/tasks").json()[0]["warning"]
        assert not any(
            isinstance(q, raw.functions.messages.GetDialogs)
            for q in telegram_server.queries
        )
        assert client.post(task_url + "/stop").json()["status"] == "stopped"


def test_cli_folder_cache_shared_with_console(settings, telegram_server):
    from click.testing import CliRunner

    from tg_signer.cli.signer import tg_signer

    telegram_server.responses[raw.functions.messages.GetDialogFilters] = (
        raw.types.messages.DialogFilters(filters=[])
    )
    result = CliRunner().invoke(
        tg_signer,
        [
            "--session_dir",
            str(settings.session_dir),
            "--workdir",
            str(settings.workdir),
            "--session-string",
            settings.session_string,
            "--log-dir",
            str(settings.log_dir),
            "--log-file",
            str(settings.log_dir / "cli.log"),
            "list-folders",
        ],
    )
    assert result.exit_code == 0, result.exception
    count = len(telegram_server.queries)
    with TestClient(create_app(settings), headers=AUTH) as client:
        cached = client.get("/api/v1/folders").json()
        assert cached["updated_at"] and not cached["folders"]
        assert len(telegram_server.queries) == count


def test_console_message_actions(settings, telegram_server):
    server = telegram_server
    server.responses[raw.functions.messages.SendMedia] = server.updates(
        server.message(media=raw.types.MessageMediaDice(value=4, emoticon="🎲"))
    )
    server.responses[raw.functions.channels.GetParticipants] = (
        raw.types.channels.ChannelParticipants(
            count=1,
            participants=[raw.types.ChannelParticipant(user_id=server.me.id, date=0)],
            users=[server.me],
            chats=[server.channel],
        )
    )
    server.responses[raw.functions.messages.GetScheduledHistory] = (
        raw.types.messages.Messages(
            messages=[server.message(text="scheduled")],
            topics=[],
            chats=[server.channel],
            users=[server.me],
        )
    )
    target = {"chat_id": CHAT, "message_thread_id": 7}
    with TestClient(create_app(settings), headers=AUTH) as client:
        path = "/api/v1/actions/"
        bad = client.post(
            path + "schedule-messages",
            json={**target, "text": "abc", "crontab": "invalid"},
        )
        assert bad.status_code == 422 and not server.started
        assert (
            client.post(path + "send-text", json={**target, "text": "abc"}).json()[
                "message"
            ]["text"]
            == "abc"
        )
        assert (
            client.post(path + "send-dice", json=target).json()["message"]["dice"][
                "value"
            ]
            == 4
        )
        members = client.get(path + "members", params={"chat_id": CHAT, "limit": 1})
        assert members.json()["members"][0]["id"] == server.me.id
        scheduled = client.get(path + "scheduled-messages", params={"chat_id": CHAT})
        assert scheduled.json()["messages"][0]["text"] == "scheduled"
        server.responses[raw.functions.channels.GetParticipants] = (
            errors.ChatAdminRequired()
        )
        assert (
            client.get(
                path + "members", params={"chat_id": CHAT, "admin": True}
            ).status_code
            == 502
        )


def wait_task(client, path, condition):
    for _ in range(300):
        task = client.get(path).json()
        if condition(task):
            return task
        time.sleep(0.01)
    pytest.fail(f"未等到任务更新: {task['status']}")


def test_pause_release_restore_and_restart(settings, telegram_server):
    payload = {"kind": "signer", "task_name": "daily"}
    config = "/api/v1/configs/signer/daily"
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        response = client.post("/api/v1/tasks", json=payload)
        path = "/api/v1/tasks/" + response.json()["id"]
        running = wait_task(client, path, lambda task: task["next_run_at"])
        assert running["result"]["succeeded"] == 1
        assert client.post(path + "/resume").status_code == 409
        assert client.post(path + "/pause").json()["status"] == "paused"
        assert not SESSION_LEASES._states
        assert client.post("/api/v1/tasks", json=payload).status_code == 409
        assert client.delete(config).status_code == 409
        cfg = client.get(config).json()["payload"]
        cfg["sign_at"] = "*/10 * * * *"
        assert client.put(config, json=cfg).status_code == 200
        assert client.get(path).json()["next_run_at"] is None
    history = TaskHistoryStore(settings.workdir)
    assert history.active()[0]["paused"]
    started = len(telegram_server.started)
    with TestClient(create_app(settings), headers=AUTH) as client:
        paused = next(
            t for t in client.get("/api/v1/tasks").json() if t["status"] == "paused"
        )
        assert len(telegram_server.started) == started
        path = "/api/v1/tasks/" + paused["id"]
        assert client.post(path + "/resume").json()["id"] == paused["id"]
        resumed = wait_task(client, path, lambda task: task["next_run_at"])
        assert datetime.fromisoformat(resumed["next_run_at"]).minute % 10 == 0
        assert "paused" not in history.active()[0]
        new = client.post(path + "/restart").json()
        assert new["id"] != paused["id"]
        path = "/api/v1/tasks/" + new["id"]
        wait_task(client, path, lambda task: task["next_run_at"])
        client.post(path + "/pause")
        assert client.post(path + "/stop").json()["status"] == "stopped"
        assert not history.active()
    assert not SESSION_LEASES._states
    assert (
        sum(
            isinstance(q, raw.functions.messages.SendMessage)
            for q in telegram_server.queries
        )
        == 1
    )


def test_retry_failed_only_original_topic_after_restart(
    settings, telegram_server, monkeypatch
):
    visited = []

    async def sign(_self, chat):
        visited.append(chat.message_thread_id)
        if chat.message_thread_id == 8 and len(visited) == 2:
            raise ValueError("bad")

    monkeypatch.setattr(core.UserSigner, "sign_a_chat", sign)
    config = "/api/v1/configs/signer/daily"
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT, CHAT)
        cfg = client.get(config).json()["payload"]
        for topic, chat in enumerate(cfg["chats"], 7):
            chat["message_thread_id"] = topic
        assert client.put(config, json=cfg).status_code == 200
        task = run_once(client)
        assert task["can_retry"] and visited == [7, 8]
        path = "/api/v1/tasks/" + task["id"]
        assert client.post(path + "/pause").status_code == 409
    with TestClient(create_app(settings), headers=AUTH) as client:
        response = client.post(path + "/retry-failed")
        assert response.status_code == 202
        retried = "/api/v1/tasks/" + response.json()["id"]
        result = wait_task(client, retried, lambda t: t["finished_at"])
        assert result["result"]["succeeded"] == 1 and visited == [7, 8, 8]
        assert client.post(retried + "/retry-failed").status_code == 409
        cfg["chats"].reverse()
        client.put(config, json=cfg)
        response = client.post(path + "/retry-failed")
        skipped = wait_task(
            client, "/api/v1/tasks/" + response.json()["id"], lambda t: t["finished_at"]
        )
        assert "目标已变更" in skipped["error"]
        assert visited == [7, 8, 8]


def test_update_config_restores_running_only(settings, telegram_server):
    path = "/api/v1/configs/signer/daily"
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        task = client.post(
            "/api/v1/tasks", json={"kind": "signer", "task_name": "daily"}
        ).json()
        task_path = "/api/v1/tasks/" + task["id"]
        original = wait_task(client, task_path, lambda t: t["next_run_at"])
        cfg = client.get(path).json()["payload"]
        assert (
            client.put(
                path + "?restart=true", json={**cfg, "sign_at": "bad"}
            ).status_code
            == 422
        )
        assert client.get(task_path).json()["next_run_at"] == original["next_run_at"]
        cfg["sign_at"] = "*/5 * * * *"
        assert client.put(path + "?restart=true", json=cfg).status_code == 200
        resumed = wait_task(client, task_path, lambda t: t["next_run_at"])
        assert datetime.fromisoformat(resumed["next_run_at"]).minute % 5 == 0
        assert client.post(task_path + "/pause").json()["status"] == "paused"
        assert client.put(path + "?restart=true", json=cfg).status_code == 200
        assert client.get(task_path).json()["status"] == "paused"
        assert not SESSION_LEASES._states


def test_live_retry_preserves_schedule_and_worker(settings, monkeypatch):
    calls = []

    async def sign(_self, chat):
        calls.append(chat.chat_id)
        if len(calls) == 2:
            raise ValueError("offline failure")

    monkeypatch.setattr(core.UserSigner, "sign_a_chat", sign)
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT, 123)
        task = client.post(
            "/api/v1/tasks", json={"kind": "signer", "task_name": "daily"}
        ).json()
        path = "/api/v1/tasks/" + task["id"]
        first = wait_task(client, path, lambda t: t["can_retry"])
        assert first["result"]["outcome"] == "partial"
        assert client.post(path + "/retry-failed").json()["id"] == task["id"]
        success = wait_task(
            client,
            path,
            lambda t: t["result"]["outcome"] == "success" and t["next_run_at"],
        )
        assert success["result"]["succeeded"] == 2 and calls == [
            CHAT,
            123,
            123,
        ]
        assert success["next_run_at"] == first["next_run_at"]
        assert client.post(path + "/retry-failed").status_code == 409
        assert len(client.get("/api/v1/tasks").json()) == 1
        stats = client.get("/api/v1/sign-records/stats").json()["days"][0]
        assert stats["attempted"] == 3 and stats["succeeded"] == 2
    assert not SESSION_LEASES._states
