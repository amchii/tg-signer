import json

import pytest

from tests.api import auth_client, signer_payload
from tg_signer.automation.config_io import automation_path, read_automation
from tg_signer.sign_record_store import SignRecordStore
from tg_signer.task_manager import WorkerRuntime


@pytest.fixture
def client(api_settings, monkeypatch):
    async def run(_runtime, _spec, stop_event):
        await stop_event.wait()

    monkeypatch.setattr(WorkerRuntime, "run", run)
    with auth_client(api_settings) as client:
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


def test_monitor_preview_uses_template_without_sending(client, telegram_server):
    match = {
        "chat_id": "@group",
        "from_user_ids": ["@neo"],
        "always_ignore_me": True,
        "reply_to_message": True,
        "rule": "contains",
        "rule_value": "code",
        "send_text_search_regex": r"Code (\d+)",
        "send_text_template": "收到 {group1}",
        "push_via_server_chan": True,
        "server_chan_send_key": "secret",
        "external_forwards": [{"type": "udp", "host": "localhost", "port": 9200}],
    }
    path = "/api/v1/rules/monitor/preview"
    payload = {
        "config": {"match_cfgs": [match]},
        "chat_id": "@group",
        "sender": "Neo",
        "text": "Code 1234",
    }
    result = client.post(path, json=payload)
    assert result.json()[0]["reply"] == "收到 1234"
    assert result.json()[0]["reply_to_message"] is True
    assert "secret" not in result.text
    assert client.post(path, json={**payload, "is_self": True}).json() == []
    as_channel = {**payload, "is_sender_chat": True}
    assert client.post(path, json=as_channel).json() == []
    match.pop("from_user_ids")
    match["forward_to_chat_id"] = "@another_group"
    assert client.post(path, json=as_channel).json()[0]["reply_to_message"] is False
    match["ignore_sender_chat"] = True
    assert client.post(path, json=as_channel).json() == []
    match["send_text_search_regex"] = "["
    assert client.post(path, json=payload).status_code == 422
    assert not telegram_server.started


@pytest.mark.parametrize(
    "source, target, enabled, expected",
    [
        (123, "@group", True, None),
        ("@group", 123, True, None),
        (123, "@group", False, False),
        (123, 123, True, True),
        (123, 456, True, False),
        ("@group", "@GROUP", True, True),
    ],
)
def test_monitor_preview_reply_target(
    client, telegram_server, source, target, enabled, expected
):
    match = {
        "chat_id": source,
        "rule": "all",
        "default_send_text": "ok",
        "reply_to_message": enabled,
        "forward_to_chat_id": target,
    }
    response = client.post(
        "/api/v1/rules/monitor/preview",
        json={"config": {"match_cfgs": [match]}, "chat_id": source, "text": "hello"},
    )
    assert response.json()[0]["reply_to_message"] is expected
    assert not telegram_server.started


def test_automation_preview_and_trigger_summary(client, api_settings, telegram_server):
    rule = {
        "id": "test",
        "triggers": [
            {"type": "message", "params": {"chat_id": -100, "reply_to_me": True}}
        ],
        "filters": {"text_rule": "regex", "text_value": "ok$"},
        "handlers": [
            {"handler": "custom", "params": {"token": "sensitive"}},
            {"handler": "send_text", "trigger_type": "timer"},
            {"handler": "extract_regex", "trigger_type": "message"},
        ],
    }
    data = {"rules": [rule, {**rule, "id": "disabled", "enabled": False}]}
    path = "/api/v1/rules/automation/preview"
    payload = {
        "config": data,
        "chat_id": "-100",
        "reply_to_me": True,
        "text": "hello OK",
    }
    assert client.post(path, json=payload).json() == [
        {"rule": "test", "trigger": "test:0", "handlers": ["custom", "extract_regex"]}
    ]
    assert client.post(path, json={**payload, "reply_to_me": False}).json() == []
    assert not telegram_server.started
    assert not (api_settings.workdir / "automations").exists()

    assert client.put(CONFIGS + "/demo", json=data).status_code == 200
    state = api_settings.workdir / "automations" / "demo" / "state.json"
    state.write_text(
        json.dumps(
            {
                "rules": {
                    "test": {
                        "vars": {"a": "sensitive"},
                        "triggers": {"test:0": {"count": 3, "outcome": "stop"}},
                    }
                }
            }
        )
    )
    result = client.get(CONFIGS + "/demo/triggers")
    assert result.json()[0]["count"] == 3 and result.json()[0]["outcome"] == "stop"
    assert not result.json()[1]["enabled"] and "sensitive" not in result.text


def test_schedule_preview_in_server_timezone(client, monkeypatch):
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 1, 1, 11, 0, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setattr("tg_signer.services.get_now", lambda: now)
    path = "/api/v1/actions/preview-schedule"
    response = client.get(path, params={"expression": "06:05", "daily": True})
    assert response.json()["times"][0] == "2026-01-02T06:05:00+08:00"
    assert len(response.json()["times"]) == 5
    cron = client.get(path, params={"expression": "*/5 * * * *"})
    assert cron.json()["times"][0] == "2026-01-01T11:05:00+08:00"
    assert client.get(path, params={"expression": "31 2 31 2 *"}).status_code == 422
    assert client.get(path, params={"expression": "oops"}).status_code == 422
