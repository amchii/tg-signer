import asyncio
import json
import stat
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tg_signer.api import ApiSettings, create_app
from tg_signer.api.security import resolve_api_token
from tg_signer.locks import server_instance_lock
from tg_signer.sign_record_store import SignRecordStore
from tg_signer.task_manager import (
    TaskManager,
    TaskStopTimeoutError,
    WorkerRuntime,
)

TOKEN = "test-api-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def signer_payload():
    return {
        "_version": 3,
        "chats": [],
        "sign_at": "0 6 * * *",
        "random_seconds": 0,
        "sign_interval": 1,
    }


@pytest.fixture
def api_settings(tmp_path):
    return ApiSettings(
        workdir=tmp_path / ".signer",
        session_dir=tmp_path / "sessions",
        log_dir=tmp_path / "logs",
        api_token=TOKEN,
        request_timeout=1,
        stop_timeout=0.1,
    )


@pytest.fixture
def api_client(api_settings):
    app = create_app(api_settings)
    with TestClient(app) as client:
        yield client


def test_health_is_anonymous_and_business_api_requires_token(api_client):
    assert api_client.get("/api/v1/health/live").json()["status"] == "ok"
    assert api_client.get("/api/v1/health/ready").json()["status"] == "ok"

    unauthorized = api_client.get("/api/v1/tasks")
    assert unauthorized.status_code == 401
    assert unauthorized.json()["error"]["code"] == "unauthorized"

    assert api_client.get("/api/v1/tasks", headers=AUTH).status_code == 200
    assert api_client.get("/openapi.json").status_code == 401
    assert api_client.get("/openapi.json", headers=AUTH).status_code == 200


def test_console_and_static_assets_are_served_without_api_token(api_client):
    root = api_client.get("/", follow_redirects=False)
    assert root.status_code == 307
    assert root.headers["location"] == "/console/"

    console = api_client.get("/console/")
    assert console.status_code == 200
    assert "tg-signer Console" in console.text
    assert 'href="https://github.com/amchii/tg-signer"' in console.text
    assert "default-src 'self'" in console.headers["content-security-policy"]
    assert console.headers["referrer-policy"] == "no-referrer"
    assert console.headers["x-content-type-options"] == "nosniff"

    script = api_client.get("/console/app.js")
    assert script.status_code == 200
    assert "text/javascript" in script.headers["content-type"]
    assert "sessionStorage" in script.text

    stylesheet = api_client.get("/console/app.css")
    assert stylesheet.status_code == 200
    assert "text/css" in stylesheet.headers["content-type"]

    logo = api_client.get("/console/logo.svg")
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
    path = "/api/v1/configs/signer/daily"
    assert api_client.put(path, headers=AUTH, json=payload).status_code == 200
    saved = api_client.get(path, headers=AUTH).json()["payload"]
    assert saved["chats"][0]["actions"] == actions


def test_signer_schedule_validation(api_client):
    path = "/api/v1/configs/signer/daily"
    payload = signer_payload()
    payload["sign_at"] = "invalid"
    for response in (
        api_client.post(path + "/validate", headers=AUTH, json=payload),
        api_client.put(path, headers=AUTH, json=payload),
    ):
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_schedule"
    assert api_client.get(path, headers=AUTH).status_code == 404


def test_config_crud_and_validation(api_client):
    created = api_client.put(
        "/api/v1/configs/signer/daily",
        headers=AUTH,
        json=signer_payload(),
    )
    assert created.status_code == 200
    assert created.json()["payload"]["sign_at"] == "0 6 * * *"

    assert api_client.get("/api/v1/configs/signer", headers=AUTH).json() == [
        {"kind": "signer", "name": "daily"}
    ]
    assert (
        api_client.get("/api/v1/configs/signer/daily", headers=AUTH).status_code == 200
    )
    assert (
        api_client.post(
            "/api/v1/configs/signer/daily/validate",
            headers=AUTH,
            json=signer_payload(),
        ).json()["valid"]
        is True
    )

    invalid_name = api_client.put(
        "/api/v1/configs/signer/task%5Cescape",
        headers=AUTH,
        json=signer_payload(),
    )
    assert invalid_name.status_code == 422
    assert invalid_name.json()["error"]["code"] == "invalid_data"

    deleted = api_client.delete(
        "/api/v1/configs/signer/daily",
        headers=AUTH,
    )
    assert deleted.status_code == 204
    assert (
        api_client.get("/api/v1/configs/signer/daily", headers=AUTH).status_code == 404
    )


def test_task_start_duplicate_stop_and_config_conflict(
    api_settings,
    monkeypatch,
):
    async def fake_run(_self, _spec, stop_event):
        await stop_event.wait()

    monkeypatch.setattr(WorkerRuntime, "run", fake_run)
    app = create_app(api_settings)
    with TestClient(app) as client:
        client.put(
            "/api/v1/configs/signer/daily",
            headers=AUTH,
            json=signer_payload(),
        )
        payload = {
            "kind": "signer",
            "task_name": "daily",
            "account": "acct",
            "num_of_dialogs": 20,
        }
        started = client.post("/api/v1/tasks", headers=AUTH, json=payload)
        assert started.status_code == 201
        task_id = started.json()["id"]

        duplicate = client.post("/api/v1/tasks", headers=AUTH, json=payload)
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "task_conflict"
        assert (
            client.put(
                "/api/v1/configs/signer/daily",
                headers=AUTH,
                json=signer_payload(),
            ).status_code
            == 409
        )

        stopped = client.post(f"/api/v1/tasks/{task_id}/stop", headers=AUTH)
        assert stopped.status_code == 200
        assert stopped.json()["status"] == "stopped"
        assert (
            client.post(f"/api/v1/tasks/{task_id}/stop", headers=AUTH).status_code
            == 200
        )


def test_restart_restores_persistent_task_with_separate_history(
    api_settings, monkeypatch
):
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
    with TestClient(create_app(api_settings), headers=AUTH) as client:
        client.put("/api/v1/configs/signer/daily", json=signer_payload())
        task = client.post("/api/v1/tasks", json=payload).json()
        path = f"/api/v1/tasks/{task['id']}"
        assert client.get(path).json()["status"] == "running"

    with TestClient(create_app(api_settings), headers=AUTH) as client:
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

    with TestClient(create_app(api_settings), headers=AUTH) as client:
        tasks = client.get("/api/v1/tasks").json()
        assert [task["status"] for task in tasks] == ["stopped", "stopped"]
    assert starts == ["daily", "daily"]


def test_run_once_returns_accepted_and_completed_result(api_settings, monkeypatch):
    async def fake_run(_self, spec, _stop_event):
        return {"task": spec.task_name}

    monkeypatch.setattr(WorkerRuntime, "run", fake_run)
    app = create_app(api_settings)
    with TestClient(app) as client:
        client.put(
            "/api/v1/configs/signer/daily",
            headers=AUTH,
            json=signer_payload(),
        )
        accepted = client.post(
            "/api/v1/actions/run-once",
            headers=AUTH,
            json={"task_name": "daily"},
        )
        assert accepted.status_code == 202
        task_id = accepted.json()["id"]

        result = None
        for _ in range(20):
            result = client.get(f"/api/v1/tasks/{task_id}", headers=AUTH)
            if result.json()["status"] == "completed":
                break
            time.sleep(0.01)
        assert result is not None
        assert result.json()["result"] == {"task": "daily"}


def test_task_start_forwards_folder_selector(api_settings, monkeypatch):
    observed = {}

    async def fake_run(_self, spec, stop_event):
        observed["spec"] = spec
        await stop_event.wait()

    monkeypatch.setattr(WorkerRuntime, "run", fake_run)
    app = create_app(api_settings)
    with TestClient(app) as client:
        client.put(
            "/api/v1/configs/signer/daily",
            headers=AUTH,
            json=signer_payload(),
        )
        started = client.post(
            "/api/v1/tasks",
            headers=AUTH,
            json={
                "kind": "signer",
                "task_name": "daily",
                "account": "acct",
                "num_of_dialogs": 20,
                "folder": " Sign ",
            },
        )
        assert started.status_code == 201
        assert started.json()["folder"] == "Sign"
        task_id = started.json()["id"]
        try:
            for _ in range(50):
                if "spec" in observed:
                    break
                time.sleep(0.01)
            assert observed["spec"].folder == "Sign"
            assert observed["spec"].num_of_dialogs == 20
            shown = client.get(f"/api/v1/tasks/{task_id}", headers=AUTH)
            assert shown.json()["folder"] == "Sign"
        finally:
            client.post(f"/api/v1/tasks/{task_id}/stop", headers=AUTH)


def test_run_once_forwards_folder_selector(api_settings, monkeypatch):
    observed = {}

    async def fake_run(_self, spec, _stop_event):
        observed["spec"] = spec
        return {"task": spec.task_name}

    monkeypatch.setattr(WorkerRuntime, "run", fake_run)
    app = create_app(api_settings)
    with TestClient(app) as client:
        client.put(
            "/api/v1/configs/signer/daily",
            headers=AUTH,
            json=signer_payload(),
        )
        accepted = client.post(
            "/api/v1/actions/run-once",
            headers=AUTH,
            json={"task_name": "daily", "folder": "7"},
        )
        assert accepted.status_code == 202
        assert accepted.json()["folder"] == "7"
        task_id = accepted.json()["id"]

        result = None
        for _ in range(20):
            result = client.get(f"/api/v1/tasks/{task_id}", headers=AUTH)
            if result.json()["status"] == "completed":
                break
            time.sleep(0.01)
        assert result is not None
        assert result.json()["folder"] == "7"

    assert observed["spec"].folder == "7"


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/v1/tasks", {"kind": "signer", "task_name": "daily", "folder": "  "}),
        ("/api/v1/actions/run-once", {"task_name": "daily", "folder": "\x00"}),
    ],
)
def test_blank_folder_selector_is_rejected(api_client, path, payload):
    response = api_client.post(path, headers=AUTH, json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_large_schedule_batch_is_submitted_to_task_manager(api_settings, monkeypatch):
    async def fake_run(_self, spec, _stop_event):
        return spec.options["payload"]

    monkeypatch.setattr(WorkerRuntime, "run", fake_run)
    app = create_app(api_settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/actions/schedule-messages",
            headers=AUTH,
            json={
                "chat_id": "@room",
                "text": "hello",
                "crontab": "0 0 * * *",
                "next_times": api_settings.sync_schedule_limit + 1,
            },
        )

    assert response.status_code == 202
    assert response.json()["task_name"] == "schedule-messages"
    with TestClient(create_app(api_settings), headers=AUTH) as client:
        record = client.get(f"/api/v1/tasks/{response.json()['id']}").json()
        assert record["result"] is None
        assert b"hello" not in (api_settings.workdir / "data.sqlite3").read_bytes()


def test_actions_create_worker_inside_request_loop(api_settings, monkeypatch):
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
    app = create_app(api_settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/actions/send-text",
            headers=AUTH,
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


def test_users_records_and_log_whitelist(api_settings):
    user_dir = api_settings.workdir / "users" / "1001"
    user_dir.mkdir(parents=True)
    (user_dir / "me.json").write_text('{"id": 1001}', encoding="utf-8")
    (user_dir / "latest_chats.json").write_text('[{"id": -1}]', encoding="utf-8")
    store = SignRecordStore(api_settings.workdir)
    store.upsert_record("daily", "1001", "2026-01-01", "2026-01-01T06:00:00Z")
    api_settings.log_dir.mkdir()
    (api_settings.log_dir / "app.log").write_text("one\ntwo\n", encoding="utf-8")
    (api_settings.log_dir / "secret.txt").write_text("secret", encoding="utf-8")

    app = create_app(api_settings)
    with TestClient(app) as client:
        assert client.get("/api/v1/users", headers=AUTH).json()[0]["user_id"] == "1001"
        assert client.get("/api/v1/users/1001/chats", headers=AUTH).json() == [
            {"id": -1}
        ]
        assert (
            client.get("/api/v1/sign-records", headers=AUTH).json()[0]["source"]
            == "sqlite"
        )
        assert client.get("/api/v1/logs", headers=AUTH).json() == [
            "signer.log",
            "tasks.log",
        ]
        assert client.get("/api/v1/logs/app.log", headers=AUTH).status_code == 404
        assert client.get("/api/v1/logs/secret.txt", headers=AUTH).status_code == 404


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
        headers=AUTH,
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
    response = api_client.get(path, headers=AUTH)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_data"


def test_task_stop_cleanup_timeout_returns_504(api_settings, monkeypatch):
    async def timeout(_self, _task_id):
        raise TaskStopTimeoutError("任务取消清理超时: task_id=task-id")

    monkeypatch.setattr(TaskManager, "stop", timeout)
    app = create_app(api_settings)

    with TestClient(app) as client:
        response = client.post("/api/v1/tasks/task-id/stop", headers=AUTH)

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "task_stop_timeout"


def test_lifespan_initialization_failure_releases_server_lock(
    api_settings,
    monkeypatch,
):
    def fail_token(*_args, **_kwargs):
        raise RuntimeError("token failed")

    monkeypatch.setattr("tg_signer.api.app.resolve_api_token", fail_token)
    app = create_app(api_settings)

    with pytest.raises(RuntimeError, match="token failed"):
        with TestClient(app):
            pass

    lock = server_instance_lock(api_settings.workdir).acquire()
    lock.release()


def test_console_maintenance(api_settings, monkeypatch):
    async def run(_self, spec, stop_event):
        if spec.mode == "persistent":
            await stop_event.wait()

    monkeypatch.setattr(WorkerRuntime, "run", run)
    workdir = api_settings.workdir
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
    with TestClient(create_app(api_settings)) as client:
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

        client.put("/api/v1/configs/signer/daily", json=signer_payload())
        client.post("/api/v1/actions/run-once", json={"task_name": "daily"})
        client.post(
            "/api/v1/tasks",
            json={"task_name": "daily", "kind": "signer", "account": "other"},
        )
        assert client.delete("/api/v1/task-history").json() == {"removed": 1}
        assert [task["status"] for task in client.get("/api/v1/tasks").json()] == [
            "running"
        ]
    with TestClient(create_app(api_settings), headers=AUTH) as client:
        assert [t["mode"] for t in client.get("/api/v1/tasks").json()] == ["persistent"]
