import json

from tg_signer.sign_record_store import SignRecordStore


def test_migrate_sign_records_command(tmp_path, invoke_cli):
    workdir = tmp_path / ".signer"
    record_file = workdir / "signs" / "linuxdo" / "sign_record.json"
    record_file.parent.mkdir(parents=True, exist_ok=True)
    with open(record_file, "w", encoding="utf-8") as fp:
        json.dump({"2026-03-17": "2026-03-17T06:00:00+08:00"}, fp)

    result = invoke_cli(
        "--workdir", str(workdir), "migrate-sign-records", "--legacy-user-id", "123456"
    )

    assert result.exit_code == 0
    assert "迁移文件数: 1" in result.output
    assert "迁移记录数: 1" in result.output
    assert (workdir / "data.sqlite3").is_file()


def test_list_sign_records_command(tmp_path, invoke_cli):
    workdir = tmp_path / ".signer"
    store = SignRecordStore(workdir)
    store.upsert_record(
        "linuxdo",
        "123456",
        "2026-03-17",
        "2026-03-17T06:00:00+08:00",
    )
    store.upsert_record(
        "linuxdo",
        "123456",
        "2026-03-18",
        "2026-03-18T06:00:00+08:00",
    )

    result = invoke_cli(
        "--workdir", str(workdir), "list-sign-records", "linuxdo", "--limit", "1"
    )

    assert result.exit_code == 0
    assert "2026-03-18T06:00:00+08:00" in result.output
    assert "task=linuxdo" in result.output
    assert "2026-03-17T06:00:00+08:00" not in result.output
