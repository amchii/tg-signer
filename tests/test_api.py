import asyncio
import json
import stat
from dataclasses import replace
from pathlib import Path
from queue import Queue

import pytest
from fastapi.testclient import TestClient

from tests.api import AUTH, auth_client, signer_payload, wait_task
from tg_signer.api import create_app
from tg_signer.api.security import resolve_api_token
from tg_signer.locks import server_instance_lock
from tg_signer.sign_record_store import SignRecordStore
from tg_signer.task_manager import (
    TaskManager,
    TaskStopTimeoutError,
    WorkerRuntime,
)

DAILY = "/api/v1/configs/signer/daily"


@pytest.fixture
def settings(api_settings):
    return replace(
        api_settings,
        workdir=api_settings.workdir / ".signer",
        request_timeout=1,
        stop_timeout=0.1,
    )


@pytest.fixture
def anonymous_client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def api_client(settings):
    with auth_client(settings) as client:
        yield client


def test_health_is_anonymous_and_business_api_requires_token(anonymous_client):
    assert anonymous_client.get("/api/v1/health/live").json()["status"] == "ok"
    assert anonymous_client.get("/api/v1/health/ready").json()["status"] == "ok"

    unauthorized = anonymous_client.get("/api/v1/tasks")
    assert unauthorized.status_code == 401
    assert unauthorized.json()["error"]["code"] == "unauthorized"

    assert anonymous_client.get("/api/v1/tasks", headers=AUTH).status_code == 200
    assert anonymous_client.get("/openapi.json").status_code == 401
    assert anonymous_client.get("/openapi.json", headers=AUTH).status_code == 200


def test_console_and_static_assets_are_served_without_api_token(anonymous_client):
    root = anonymous_client.get("/", follow_redirects=False)
    assert root.status_code == 307
    assert root.headers["location"] == "/console/"

    console = anonymous_client.get("/console/")
    assert console.status_code == 200
    assert "tg-signer Console" in console.text
    assert 'href="https://github.com/amchii/tg-signer"' in console.text
    assert "default-src 'self'" in console.headers["content-security-policy"]
    assert console.headers["referrer-policy"] == "no-referrer"
    assert console.headers["x-content-type-options"] == "nosniff"

    script = anonymous_client.get("/console/app.js")
    assert script.status_code == 200
    assert "text/javascript" in script.headers["content-type"]
    assert "sessionStorage" in script.text

    stylesheet = anonymous_client.get("/console/app.css")
    assert stylesheet.status_code == 200
    assert "text/css" in stylesheet.headers["content-type"]

    logo = anonymous_client.get("/console/logo.svg")
    assert logo.status_code == 200
    assert "image/svg+xml" in logo.headers["content-type"]
    assert 'href="/console/logo.svg"' in console.text
    assert 'src="/console/logo.svg"' in console.text


def test_signer_action_prompts_round_trip(api_client):
    actions = [
        {"action": 1, "text": "checkin"},
        {"action": 4, "prompt": "只看中间\n忽略背景"},
        {"action": 5, "prompt": "只算最后一行"},
    ]
    payload = signer_payload()
    payload["chats"] = [{"chat_id": 123, "actions": actions}]
    assert api_client.put(DAILY, json=payload).status_code == 200
    saved = api_client.get(DAILY).json()["payload"]
    assert saved["chats"][0]["actions"] == actions


def test_signer_schedule_validation(api_client):
    payload = signer_payload()
    payload["sign_at"] = "invalid"
    for response in (
        api_client.post(DAILY + "/validate", json=payload),
        api_client.put(DAILY, json=payload),
    ):
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_schedule"
    assert api_client.get(DAILY).status_code == 404


def test_config_crud_and_validation(api_client):
    payload = signer_payload()
    created = api_client.put(DAILY, json=payload)
    assert created.status_code == 200
    assert created.json()["payload"]["sign_at"] == "0 6 * * *"
    assert api_client.get("/api/v1/configs/signer").json() == [
        {"kind": "signer", "name": "daily"}
    ]
    assert api_client.get(DAILY).status_code == 200
    assert api_client.post(DAILY + "/validate", json=payload).json()["valid"] is True

    invalid = api_client.put("/api/v1/configs/signer/task%5Cescape", json=payload)
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "invalid_data"

    assert api_client.delete(DAILY).status_code == 204
    assert api_client.get(DAILY).status_code == 404


def test_task_start_duplicate_stop_and_config_conflict(settings, monkeypatch):
    async def run(_self, _spec, stop_event):
        await stop_event.wait()

    monkeypatch.setattr(WorkerRuntime, "run", run)
    payload = {
        "kind": "signer",
        "task_name": "daily",
        "account": "acct",
        "num_of_dialogs": 20,
    }
    with auth_client(settings) as client:
        client.put(DAILY, json=signer_payload()).raise_for_status()
        started = client.post("/api/v1/tasks", json=payload)
        assert started.status_code == 201
        stop = f"/api/v1/tasks/{started.json()['id']}/stop"

        duplicate = client.post("/api/v1/tasks", json=payload)
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "task_conflict"
        assert client.put(DAILY, json=signer_payload()).status_code == 409

        stopped = client.post(stop)
        assert stopped.status_code == 200
        assert stopped.json()["status"] == "stopped"
        assert client.post(stop).status_code == 200


def test_restart_restores_persistent_task_with_separate_history(settings, monkeypatch):
    starts = []

    async def run(_self, spec, stop_event):
        spec.on_login(123456)
        starts.append(spec.task_name)
        spec.on_progress("INFO", "等待下次签到")
        await stop_event.wait()

    monkeypatch.setattr(WorkerRuntime, "run", run)
    payload = {
        "kind": "signer",
        "task_name": "daily",
        "account": "alice",
        "num_of_dialogs": 34,
        "folder": "Sign",
    }
    with auth_client(settings) as client:
        client.put(DAILY, json=signer_payload())
        task = client.post("/api/v1/tasks", json=payload).json()
        path = f"/api/v1/tasks/{task['id']}"
        assert client.get(path).json()["status"] == "running"

    with auth_client(settings) as client:
        previous = client.get(path).json()
        assert previous["status"] == "stopped"
        assert previous["finished_at"]
        assert all(previous[key] == value for key, value in payload.items())
        current, old = client.get("/api/v1/tasks").json()
        assert old == previous
        assert current["id"] != previous["id"]
        assert current["status"] == "running"
        assert all(current[key] == value for key, value in payload.items())
        log = client.get(path + "/logs").json()
        assert "等待下次签到" in str(log)
        assert "服务正在关闭" in str(log)
        assert log["lines"][-1].endswith("任务已停止")
        current_path = f"/api/v1/tasks/{current['id']}"
        assert "自动恢复" in client.get(current_path + "/logs").text
        assert client.post("/api/v1/tasks", json=payload).status_code == 409
        assert client.post(current_path + "/stop").json()["status"] == "stopped"
        assert client.get(path + "/logs").json() == log

    with auth_client(settings) as client:
        tasks = client.get("/api/v1/tasks").json()
        assert [task["status"] for task in tasks] == ["stopped", "stopped"]
    assert starts == ["daily", "daily"]


@pytest.mark.parametrize("folder", [None, "7"], ids=["recent-chats", "folder-id"])
def test_run_once_returns_result_and_forwards_folder(settings, monkeypatch, folder):
    async def run(_self, spec, _stop_event):
        return {"task": spec.task_name, "folder": spec.folder}

    monkeypatch.setattr(WorkerRuntime, "run", run)
    payload = {"task_name": "daily"}
    if folder is not None:
        payload["folder"] = folder

    with auth_client(settings) as client:
        client.put(DAILY, json=signer_payload()).raise_for_status()
        accepted = client.post("/api/v1/actions/run-once", json=payload)
        assert accepted.status_code == 202
        assert accepted.json()["folder"] == folder
        path = f"/api/v1/tasks/{accepted.json()['id']}"
        task = wait_task(client, path, lambda t: t["status"] == "completed")
        assert task["folder"] == folder
        assert task["result"] == {"task": "daily", "folder": folder}


def test_task_start_forwards_folder_selector(settings, monkeypatch):
    started = Queue()

    async def run(_self, spec, stop_event):
        started.put(spec)
        await stop_event.wait()

    monkeypatch.setattr(WorkerRuntime, "run", run)
    payload = {
        "kind": "signer",
        "task_name": "daily",
        "account": "acct",
        "num_of_dialogs": 20,
        "folder": " Sign ",
    }
    with auth_client(settings) as client:
        client.put(DAILY, json=signer_payload()).raise_for_status()
        response = client.post("/api/v1/tasks", json=payload)
        assert response.status_code == 201
        assert response.json()["folder"] == "Sign"
        path = f"/api/v1/tasks/{response.json()['id']}"
        spec = started.get(timeout=0.5)
        assert spec.folder == "Sign"
        assert spec.num_of_dialogs == 20
        assert client.get(path).json()["folder"] == "Sign"
        client.post(path + "/stop").raise_for_status()


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/v1/tasks", {"kind": "signer", "task_name": "daily", "folder": "  "}),
        ("/api/v1/actions/run-once", {"task_name": "daily", "folder": "\x00"}),
    ],
)
def test_blank_folder_selector_is_rejected(api_client, path, payload):
    response = api_client.post(path, json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_large_schedule_batch_is_submitted_to_task_manager(settings, monkeypatch):
    async def fake_run(_self, spec, _stop_event):
        return spec.options["payload"]

    monkeypatch.setattr(WorkerRuntime, "run", fake_run)
    with auth_client(settings) as client:
        response = client.post(
            "/api/v1/actions/schedule-messages",
            json={
                "chat_id": "@room",
                "text": "hello",
                "crontab": "0 0 * * *",
                "next_times": settings.sync_schedule_limit + 1,
            },
        )

    assert response.status_code == 202
    assert response.json()["task_name"] == "schedule-messages"
    with auth_client(settings) as client:
        record = client.get(f"/api/v1/tasks/{response.json()['id']}").json()
        assert record["result"] is None
        assert b"hello" not in (settings.workdir / "data.sqlite3").read_bytes()


def test_actions_create_worker_inside_request_loop(settings, monkeypatch):
    observed = {}

    class FakeSigner:
        def __init__(self, **kwargs):
            observed["loop"] = kwargs["loop"]
            observed["account"] = kwargs["account"]

        async def send_text(self, *args, **kwargs):
            observed["args"] = args
            observed["kwargs"] = kwargs
            observed["running_loop"] = asyncio.get_running_loop()
            return {"id": 123}

    monkeypatch.setattr("tg_signer.api.routes.UserSigner", FakeSigner)
    with auth_client(settings) as client:
        response = client.post(
            "/api/v1/actions/send-text",
            json={
                "chat_id": "@room",
                "text": "hello",
                "account": "acct",
                "message_thread_id": 42,
            },
        )

    assert response.status_code == 200
    assert response.json() == {"message": {"id": 123}}
    assert observed["loop"] is observed["running_loop"]
    assert observed["account"] == "acct"
    assert observed["args"][:2] == ("@room", "hello")
    assert observed["kwargs"]["message_thread_id"] == 42


def test_users_records_and_log_whitelist(settings):
    user_dir = settings.workdir / "users" / "1001"
    user_dir.mkdir(parents=True)
    (user_dir / "me.json").write_text('{"id": 1001}', encoding="utf-8")
    (user_dir / "latest_chats.json").write_text('[{"id": -1}]', encoding="utf-8")
    store = SignRecordStore(settings.workdir)
    store.upsert_record("daily", "1001", "2026-01-01", "2026-01-01T06:00:00Z")
    settings.log_dir.mkdir()
    (settings.log_dir / "app.log").write_text("one\ntwo\n", encoding="utf-8")
    (settings.log_dir / "secret.txt").write_text("secret", encoding="utf-8")

    with auth_client(settings) as client:
        assert client.get("/api/v1/users").json()[0]["user_id"] == "1001"
        assert client.get("/api/v1/users/1001/chats").json() == [{"id": -1}]
        assert client.get("/api/v1/sign-records").json()[0]["source"] == "sqlite"
        assert client.get("/api/v1/logs").json() == [
            "signer.log",
            "tasks.log",
        ]
        assert client.get("/api/v1/logs/app.log").status_code == 404
        assert client.get("/api/v1/logs/secret.txt").status_code == 404


def test_token_file_is_generated_with_restricted_permissions(tmp_path):
    workdir = tmp_path / ".signer"

    token, path = resolve_api_token(workdir)

    assert token
    assert path == workdir / "api.token"
    assert path.read_text(encoding="utf-8").strip() == token
    if path.stat().st_mode and Path(path).exists():
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0


def test_validation_errors_use_uniform_shape(api_client):
    response = api_client.post(
        "/api/v1/actions/send-dice",
        json={"chat_id": "invalid-user", "emoji": "x"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert json.dumps(response.json())


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/actions/topics?chat_id=plain-name",
        "/api/v1/actions/members?chat_id=plain-name",
        "/api/v1/actions/scheduled-messages?chat_id=plain-name",
        "/api/v1/actions/topics?chat_id=%40room&account=..%2Fescape",
        "/api/v1/users/%5Cescape/chats",
    ],
)
def test_invalid_get_parameters_return_422(api_client, path):
    response = api_client.get(path)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_data"


def test_task_stop_cleanup_timeout_returns_504(api_client, monkeypatch):
    async def timeout(_self, _task_id):
        raise TaskStopTimeoutError("任务取消清理超时: task_id=task-id")

    monkeypatch.setattr(TaskManager, "stop", timeout)
    response = api_client.post("/api/v1/tasks/task-id/stop")

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "task_stop_timeout"


def test_lifespan_initialization_failure_releases_server_lock(
    settings,
    monkeypatch,
):
    def fail_token(*_args, **_kwargs):
        raise RuntimeError("token failed")

    monkeypatch.setattr("tg_signer.api.app.resolve_api_token", fail_token)
    app = create_app(settings)

    with pytest.raises(RuntimeError, match="token failed"):
        with TestClient(app):
            pass

    lock = server_instance_lock(settings.workdir).acquire()
    lock.release()


def test_console_maintenance(settings, monkeypatch):
    async def run(_self, spec, stop_event):
        if spec.mode == "persistent":
            await stop_event.wait()

    monkeypatch.setattr(WorkerRuntime, "run", run)
    workdir = settings.workdir
    user_dir = workdir / "users" / "123"
    user_dir.mkdir(parents=True)
    account_dir = workdir / "users" / ".accounts"
    account_dir.mkdir()
    for user_id in (123, 456):
        (account_dir / f"{user_id}.json").write_text(
            json.dumps({"profile": {"user_id": user_id}})
        )
    for name in ("me.json", "latest_chats.json", "folders.json", "other.json"):
        (user_dir / name).write_text("{}")
    record = workdir / "signs" / "test" / "sign_record.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"2026-01-01": "one", "2026-02-02": "two"}))
    with TestClient(create_app(settings)) as client:
        assert client.delete("/api/v1/users/123/cache").status_code == 401
        assert client.delete("/api/v1/task-history").status_code == 401
        client.headers.update(AUTH)
        assert client.post("/api/v1/sign-records/migrate").json()["records"] == 2
        assert client.post("/api/v1/sign-records/migrate").json()["records"] == 0
        assert client.delete("/api/v1/sign-records").status_code == 422
        assert (
            client.delete("/api/v1/sign-records?before=2026-02-01").json()["records"]
            == 1
        )
        assert client.delete("/api/v1/users/123/cache").status_code == 204
        assert sorted(p.name for p in user_dir.iterdir()) == ["other.json"]
        assert sorted(p.name for p in account_dir.iterdir()) == ["456.json"]
        assert record.exists()

        client.put(DAILY, json=signer_payload())
        client.post("/api/v1/actions/run-once", json={"task_name": "daily"})
        client.post(
            "/api/v1/tasks",
            json={"task_name": "daily", "kind": "signer", "account": "other"},
        )
        assert client.delete("/api/v1/task-history").json() == {"removed": 1}
        assert [task["status"] for task in client.get("/api/v1/tasks").json()] == [
            "running"
        ]
    with auth_client(settings) as client:
        assert [t["mode"] for t in client.get("/api/v1/tasks").json()] == ["persistent"]
