"""API 到真实 Worker 的离线集成测试，仅替换 Telegram Session 网络边界。"""

import json
import time
from dataclasses import replace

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
        assert (settings.session_dir / "my_account.session_string").is_file()


def test_cached_login_still_checks_folder(settings, telegram_server):
    telegram_server.responses[raw.functions.messages.GetDialogFilters] = (
        raw.types.messages.DialogFilters(filters=[])
    )
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        assert run_once(client)["status"] == "completed"
        task = run_once(client, folder="Missing")
        assert task["status"] == "failed"
        assert "Folder" in task["error"]
        assert (
            sum(
                isinstance(q, raw.functions.messages.SendMessage)
                for q in telegram_server.queries
            )
            == 1
        )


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
            ):
                break
            time.sleep(0.02)
        else:
            pytest.fail("共享会话任务未就绪")
        (app,) = core._CLIENT_INSTANCES.values()
        assert core._CLIENT_REFS[app.key] == 3
        assert (
            client.post(f"/api/v1/tasks/{ids['monitor']}/stop").json()["status"]
            == "stopped"
        )
        assert len(app.dispatcher.groups) == 1
    assert not app.dispatcher.groups
    assert not core._CLIENT_REFS[app.key]
    assert not SESSION_LEASES._states
    assert len(telegram_server.started) == len(telegram_server.stopped)


def test_task_error_hides_internal_details(settings, monkeypatch):
    async def fail_export(_client):
        raise OSError(f"{settings.session_dir}/secret.session_string test-credential")

    monkeypatch.setattr(core.Client, "save_session_string", fail_export)
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        task = run_once(client)
        assert task["status"] == "failed"
        assert "OSError" in task["error"]
        body = client.get("/api/v1/tasks").text
        assert str(settings.session_dir) not in body
        assert "test-credential" not in body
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


def test_in_memory_server_recovers_after_local_login(settings, telegram_server):
    settings = replace(settings, session_string=None, in_memory=True)
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        first = run_once(client)
        assert first["status"] == "failed"
        assert "tg-signer login" in first["error"]
        assert not telegram_server.started
        settings.session_dir.mkdir(exist_ok=True)
        session_file = settings.session_dir / "my_account.session_string"
        session_file.write_text(telegram_server.session_string)
        second = run_once(client)
        assert second["status"] == "completed", second["error"]
        assert second["result"]["succeeded"] == 1
        assert telegram_server.started == telegram_server.stopped


def test_api_exposes_only_task_events(settings, monkeypatch):
    async def fail_export(_client):
        raise OSError(
            f"{settings.session_dir}/test.session_string synthetic-error-marker"
        )

    monkeypatch.setattr(core.Client, "save_session_string", fail_export)
    settings.log_dir.mkdir()
    for name in ("tasks.log", "tg-signer.log", "error.log", "warn.log"):
        (settings.log_dir / name).write_text("synthetic-error-marker")
    with TestClient(create_app(settings), headers=AUTH) as client:
        configure(client, CHAT)
        task = run_once(client)
        assert task["status"] == "failed"
        assert client.get("/api/v1/logs").json() == ["tasks.log"]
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
