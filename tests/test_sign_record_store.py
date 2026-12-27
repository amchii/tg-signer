import json
import sqlite3

from tg_signer.sign_record_store import SignRecordStore


def test_sign_record_store_upsert_and_list_groups(tmp_path):
    workdir = tmp_path / ".signer"
    store = SignRecordStore(workdir)

    store.upsert_record(
        "linuxdo",
        "123456",
        "2026-03-17",
        "2026-03-17T06:00:00+08:00",
        account="acct",
    )
    store.upsert_record(
        "linuxdo",
        "123456",
        "2026-03-18",
        "2026-03-18T06:00:00+08:00",
        account="acct",
    )

    assert store.db_path.is_file()
    assert store.load_records("linuxdo", "123456") == {
        "2026-03-17": "2026-03-17T06:00:00+08:00",
        "2026-03-18": "2026-03-18T06:00:00+08:00",
    }

    groups = store.list_record_groups()
    assert len(groups) == 1
    assert groups[0].task_name == "linuxdo"
    assert groups[0].user_id == "123456"
    assert groups[0].records == [
        ("2026-03-18", "2026-03-18T06:00:00+08:00"),
        ("2026-03-17", "2026-03-17T06:00:00+08:00"),
    ]


def test_sign_record_store_runs_explicit_schema_migrations(tmp_path):
    workdir = tmp_path / ".signer"
    workdir.mkdir(parents=True, exist_ok=True)
    db_path = workdir / "data.sqlite3"

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA user_version = 0")
        conn.commit()

    store = SignRecordStore(workdir)
    store.upsert_record(
        "linuxdo",
        "123456",
        "2026-03-17",
        "2026-03-17T06:00:00+08:00",
    )

    with sqlite3.connect(db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        count = conn.execute("SELECT COUNT(*) FROM sign_records").fetchone()[0]

    assert version == store.SCHEMA_VERSION
    assert count == 1


def test_sign_record_store_lists_recent_records_with_filters(tmp_path):
    workdir = tmp_path / ".signer"
    store = SignRecordStore(workdir)
    store.upsert_record(
        "linuxdo",
        "1001",
        "2026-03-17",
        "2026-03-17T06:00:00+08:00",
    )
    store.upsert_record(
        "linuxdo",
        "1001",
        "2026-03-18",
        "2026-03-18T06:00:00+08:00",
    )
    store.upsert_record(
        "v2ex",
        "2002",
        "2026-03-16",
        "2026-03-16T06:00:00+08:00",
    )

    recent = store.list_recent_records(limit=2)
    assert [(record.task_name, record.sign_date) for record in recent] == [
        ("linuxdo", "2026-03-18"),
        ("linuxdo", "2026-03-17"),
    ]

    filtered = store.list_recent_records(limit=10, task_name="v2ex", user_id="2002")
    assert [
        (record.task_name, record.user_id, record.sign_date) for record in filtered
    ] == [("v2ex", "2002", "2026-03-16")]


def test_sign_record_store_migrates_legacy_json_with_explicit_user_id(tmp_path):
    workdir = tmp_path / ".signer"
    record_file = workdir / "signs" / "linuxdo" / "sign_record.json"
    record_file.parent.mkdir(parents=True, exist_ok=True)
    with open(record_file, "w", encoding="utf-8") as fp:
        json.dump(
            {
                "2026-03-17": "2026-03-17T06:00:00+08:00",
                "2026-03-18": "2026-03-18T06:00:00+08:00",
            },
            fp,
        )

    store = SignRecordStore(workdir)
    summary = store.migrate_all_json_records(legacy_user_id="123456")

    assert summary.migrated_files == 1
    assert summary.migrated_records == 2
    assert summary.skipped_files == []
    assert store.load_records("linuxdo", "123456") == {
        "2026-03-17": "2026-03-17T06:00:00+08:00",
        "2026-03-18": "2026-03-18T06:00:00+08:00",
    }


def test_sign_record_store_skips_ambiguous_legacy_json(tmp_path):
    workdir = tmp_path / ".signer"
    (workdir / "users" / "1001").mkdir(parents=True, exist_ok=True)
    (workdir / "users" / "1002").mkdir(parents=True, exist_ok=True)
    record_file = workdir / "signs" / "linuxdo" / "sign_record.json"
    record_file.parent.mkdir(parents=True, exist_ok=True)
    with open(record_file, "w", encoding="utf-8") as fp:
        json.dump({"2026-03-17": "2026-03-17T06:00:00+08:00"}, fp)

    store = SignRecordStore(workdir)
    summary = store.migrate_all_json_records()

    assert summary.migrated_files == 0
    assert summary.migrated_records == 0
    assert summary.skipped_files == [record_file]


def test_upgrades_v1_and_accumulates_stats_separately(tmp_path):
    store = SignRecordStore(tmp_path)
    with sqlite3.connect(store.db_path) as connection:
        store._migrate_to_v1(connection)
        connection.execute("PRAGMA user_version=1")
        connection.execute(
            "INSERT INTO sign_records (task_name,user_id,sign_date,signed_at) VALUES ('old','42','2026-01-01','old')"
        )
    assert store.daily_stats() == []
    store.record_stats("old", "42", "2026-01-02", 2, 0)
    store.record_stats("old", "42", "2026-01-02", 2, 1)
    assert store.daily_stats() == [
        {
            "task": "old",
            "user_id": "42",
            "date": "2026-01-02",
            "attempted": 4,
            "succeeded": 1,
        }
    ]
    assert store.daily_stats("2026-01-01") == []
    assert store.daily_stats("2026-01-02") == store.daily_stats()
    assert store.load_records("old", "42") == {"2026-01-01": "old"}
    store.upsert_record("old", "42", "2026-01-02", "second")
    store.upsert_record("old", "43", "2026-01-01", "other")
    assert store.clear_before("2026-02-01") == {"records": 1, "stats": 1}
    assert store.load_records("old", "42") == {"2026-01-02": "second"}
    assert store.load_records("old", "43") == {"2026-01-01": "other"}
    assert store.clear_before("2026-02-01") == {"records": 0, "stats": 0}


def test_console_migration_ignores_bindings_and_preserves_sqlite(tmp_path):
    store = SignRecordStore(tmp_path)
    store.upsert_record("daily", "42", "2026-01-02", "newer")
    (tmp_path / "users" / ".accounts").mkdir(parents=True)
    (tmp_path / "users" / "42").mkdir()
    old = tmp_path / "signs" / "daily" / "sign_record.json"
    old.parent.mkdir(parents=True)
    old.write_text(json.dumps({"2026-01-01": "first", "2026-01-02": "second"}))
    assert store.migrate_all_json_records(preserve_existing=True).migrated_records == 1
    assert store.migrate_all_json_records(preserve_existing=True).migrated_records == 0
    assert old.exists()
    assert store.load_records("daily", "42") == {
        "2026-01-01": "first",
        "2026-01-02": "newer",
    }
