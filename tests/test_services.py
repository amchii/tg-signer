import json

import pytest

from tg_signer.services import (
    MAX_LOG_TAIL,
    MAX_RUN_LOG_TAIL,
    RunLog,
    TaskLog,
    config_path,
    list_log_names,
    list_task_names,
    load_config,
    load_log,
    load_sign_records,
    load_user_infos,
    save_config,
    validate_resource_name,
)
from tg_signer.sign_record_store import SignRecordStore


def signer_payload():
    return {
        "_version": 3,
        "chats": [],
        "sign_at": "0 6 * * *",
        "random_seconds": 0,
        "sign_interval": 1,
    }


@pytest.mark.parametrize(
    "name",
    ["", " ", ".", "..", "../task", "task/name", "task\\name", "/tmp/task"],
)
def test_validate_resource_name_rejects_unsafe_names(name):
    with pytest.raises(ValueError):
        validate_resource_name(name)


def test_config_crud_is_validated_and_atomic(tmp_path):
    workdir = tmp_path / ".signer"

    entry = save_config("signer", "daily", signer_payload(), workdir)

    assert entry.path == workdir / "signs" / "daily" / "config.json"
    assert entry.path.read_text(encoding="utf-8").endswith("\n")
    assert list(entry.path.parent.glob("*.tmp")) == []
    assert list_task_names("signer", workdir) == ["daily"]
    loaded = load_config("signer", "daily", workdir)
    assert loaded.payload["sign_at"] == "0 6 * * *"


def test_config_path_stays_within_config_root(tmp_path):
    workdir = tmp_path / ".signer"
    with pytest.raises(ValueError):
        config_path("signer", "../escape", workdir)
    assert not (workdir / "escape").exists()


def test_load_user_infos_ignores_invalid_json(tmp_path):
    workdir = tmp_path / ".signer"
    valid_dir = workdir / "users" / "1001"
    valid_dir.mkdir(parents=True)
    (valid_dir / "me.json").write_text('{"id": 1001}', encoding="utf-8")
    (valid_dir / "latest_chats.json").write_text('[{"id": 1}]', encoding="utf-8")
    invalid_dir = workdir / "users" / "1002"
    invalid_dir.mkdir()
    (invalid_dir / "me.json").write_text("{", encoding="utf-8")

    users = load_user_infos(workdir)

    assert [(user.user_id, user.data, user.latest_chats) for user in users] == [
        ("1001", {"id": 1001}, [{"id": 1}])
    ]


def test_load_sign_records_prefers_sqlite_over_legacy_json(tmp_path):
    workdir = tmp_path / ".signer"
    record_file = workdir / "signs" / "daily" / "1001" / "sign_record.json"
    record_file.parent.mkdir(parents=True)
    record_file.write_text(
        json.dumps({"2026-01-01": "legacy"}),
        encoding="utf-8",
    )
    store = SignRecordStore(workdir)
    store.upsert_record("daily", "1001", "2026-01-01", "sqlite")

    records = load_sign_records(workdir)

    assert len(records) == 1
    assert records[0].source == "sqlite"
    assert records[0].records == [("2026-01-01", "sqlite")]


def test_logs_are_selected_from_whitelist_and_tail_is_bounded(tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "app.log").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (log_dir / "secret.txt").write_text("secret", encoding="utf-8")

    assert list_log_names(log_dir) == ["app.log"]
    assert load_log(log_dir, "app.log", limit=2) == ["two", "three"]
    with pytest.raises(FileNotFoundError):
        load_log(log_dir, "secret.txt")
    with pytest.raises(ValueError):
        load_log(log_dir, "app.log", limit=MAX_LOG_TAIL + 1)
    with pytest.raises(ValueError):
        load_log(log_dir, "../app.log")


def test_run_log_is_bounded_and_keeps_one_line_per_event():
    log = RunLog()
    for index in range(MAX_RUN_LOG_TAIL + 1):
        log.record("INFO", f"step\n{index}")
    lines = log.tail(MAX_RUN_LOG_TAIL)
    assert len(lines) == MAX_RUN_LOG_TAIL
    assert lines[0].endswith("[INFO] step 1")
    assert lines[-1].endswith(f"[INFO] step {MAX_RUN_LOG_TAIL}")


def test_task_log_retains_only_latest_events():
    log = TaskLog()
    for index in range(MAX_LOG_TAIL + 1):
        log.record(str(index), "monitor", "persistent", "running")
    lines = log.tail(MAX_LOG_TAIL)
    assert len(lines) == MAX_LOG_TAIL
    assert lines[0].split()[1] == "1"
    assert lines[-1].split()[1] == str(MAX_LOG_TAIL)
