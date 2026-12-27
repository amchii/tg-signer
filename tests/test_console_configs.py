import json

import pytest
from fastapi.testclient import TestClient

from tests.test_api import AUTH, TOKEN, signer_payload
from tg_signer.api import ApiSettings, create_app
from tg_signer.automation.config_io import automation_path, read_automation
from tg_signer.sign_record_store import SignRecordStore
from tg_signer.task_manager import WorkerRuntime


@pytest.fixture
def api_settings(tmp_path):
    return ApiSettings(
        workdir=tmp_path, session_dir=tmp_path / "sessions", api_token=TOKEN
    )


@pytest.fixture
def client(api_settings, monkeypatch):
    async def run(_runtime, _spec, stop_event):
        await stop_event.wait()

    monkeypatch.setattr(WorkerRuntime, "run", run)
    with TestClient(create_app(api_settings), headers=AUTH) as client:
        yield client


CONFIGS = "/api/v1/configs/automation"
AUTOMATION = {
    "rules": [{"id": "welcome", "triggers": [{"type": "startup"}], "handlers": []}]
}


def test_automation_configs(client, api_settings):
    path = CONFIGS + "/welcome"
    assert client.post(path + "/validate", json={"rule": []}).status_code == 422
    invalid = {
        "rules": [{"id": "example", "triggers": [{"type": "bad"}], "handlers": []}]
    }
    response = client.put(path, json=invalid)
    assert response.status_code == 422
    assert "rules.0.triggers.0" in response.json()["error"]["message"]
    assert client.put(path, json=AUTOMATION).status_code == 200
    assert client.get(CONFIGS).json() == [{"kind": "automation", "name": "welcome"}]
    assert client.get(path).json()["payload"]["rules"][0]["enabled"]
    task = client.post(
        "/api/v1/tasks", json={"kind": "automation", "task_name": "welcome"}
    )
    assert task.status_code == 201
    assert client.put(path, json=AUTOMATION).status_code == 409
    assert client.delete(path).status_code == 409
    assert client.post(path + "/rename", json={"name": "copy"}).status_code == 409
    client.post(f"/api/v1/tasks/{task.json()['id']}/stop")
    state = api_settings.workdir / "automations" / "welcome" / "state.json"
    state.write_text("{}")
    assert client.post(path + "/rename", json={"name": "copy"}).status_code == 204
    assert (state.parent.parent / "copy" / "state.json").is_file()
    assert client.delete(CONFIGS + "/copy").status_code == 204
    assert client.get(CONFIGS).json() == []


def test_automation_yaml_round_trip(api_settings, client):
    pytest.importorskip("yaml")
    directory = api_settings.workdir / "automations" / "welcome"
    directory.mkdir(parents=True)
    path = CONFIGS + "/welcome"
    yaml_text = "# comment\nrules: []\n"
    (directory / "config.yml").write_text(yaml_text)
    assert client.get(CONFIGS).json()[0]["name"] == "welcome"
    assert client.get(path).json()["yaml_source"] == yaml_text
    assert client.put(path, json=AUTOMATION).status_code == 200
    assert automation_path(directory).suffix == ".yml"
    assert read_automation(automation_path(directory))[0]["rules"][0]["id"] == "welcome"
    assert client.put(path, json="secret: [").status_code == 422
    assert client.put(path, json=yaml_text).json()["yaml_source"] == yaml_text
    assert (directory / "config.yml").read_text() == yaml_text
    preview = client.post(path + "/validate?yaml=true", json=AUTOMATION)
    assert "welcome" in preview.json()["yaml_source"]
    assert client.put(CONFIGS + "/new", json=yaml_text).status_code == 200
    assert (directory.parent / "new" / "config.yaml").is_file()
    (directory / "config.json").write_text(json.dumps(AUTOMATION))
    assert client.get(path).json()["yaml_source"] is None
    assert client.get(path).json()["payload"]["rules"][0]["id"] == "welcome"
    assert client.put(path, json=yaml_text).json()["yaml_source"] is None


def test_rename_signer_keeps_records_and_checks_collisions(client, api_settings):
    store = SignRecordStore(api_settings.workdir)
    store.upsert_record("old", "2", "2026-01-02", "old")
    store.upsert_record("existing", "2", "2026-01-02", "other")
    path = "/api/v1/configs/signer/old"
    client.put(path, json=signer_payload())
    assert client.post(path + "/rename", json={"name": "../bad"}).status_code == 422
    assert client.post(path + "/rename", json={"name": "existing"}).status_code == 409
    assert client.post(path + "/rename", json={"name": "new"}).status_code == 204
    assert client.get(path).status_code == 404
    assert client.get("/api/v1/configs/signer/new").status_code == 200
    assert store.load_records("new", "2") == {"2026-01-02": "old"}
    assert store.load_records("old", "2") == {}
