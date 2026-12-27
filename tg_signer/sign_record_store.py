import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional


@dataclass
class SignRecordGroup:
    task_name: str
    user_id: Optional[str]
    records: list[tuple[str, str]]


@dataclass
class RecentSignRecord:
    task_name: str
    user_id: str
    sign_date: str
    signed_at: str
    account: Optional[str]
    source: str


@dataclass
class MigrationSummary:
    migrated_files: int = 0
    migrated_records: int = 0
    removed_files: int = 0
    skipped_files: list[Path] = field(default_factory=list)


class SignRecordStore:
    DB_FILENAME = "data.sqlite3"
    SCHEMA_VERSION = 2

    def __init__(self, workdir: str | Path):
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)

    @property
    def db_path(self) -> Path:
        return self.workdir / self.DB_FILENAME

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        self._ensure_schema(conn)
        return conn

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        version = self._get_schema_version(conn)
        if version >= self.SCHEMA_VERSION:
            return

        # 保持 schema 管理轻量，同时显式定义迁移，使后续 schema 变更可以追加为
        # v2/v3 步骤，无需重写初始化逻辑。
        migrations = {
            1: self._migrate_to_v1,
            2: self._migrate_to_v2,
        }
        for target_version in range(version + 1, self.SCHEMA_VERSION + 1):
            migration = migrations.get(target_version)
            if migration is None:
                raise RuntimeError(f"Missing schema migration for v{target_version}")
            migration(conn)
            self._set_schema_version(conn, target_version)
        conn.commit()

    @staticmethod
    def _get_schema_version(conn: sqlite3.Connection) -> int:
        return conn.execute("PRAGMA user_version").fetchone()[0]

    @staticmethod
    def _set_schema_version(conn: sqlite3.Connection, version: int) -> None:
        conn.execute(f"PRAGMA user_version = {version}")

    @staticmethod
    def _migrate_to_v1(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sign_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                sign_date TEXT NOT NULL,
                signed_at TEXT NOT NULL,
                account TEXT,
                source TEXT NOT NULL DEFAULT 'runtime',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(task_name, user_id, sign_date)
            );

            CREATE INDEX IF NOT EXISTS idx_sign_records_task_user_date
            ON sign_records(task_name, user_id, sign_date);
            """
        )

    @staticmethod
    def _migrate_to_v2(conn: sqlite3.Connection) -> None:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS sign_stats (
                task_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                sign_date TEXT NOT NULL,
                attempted INTEGER NOT NULL,
                succeeded INTEGER NOT NULL,
                PRIMARY KEY(task_name, user_id, sign_date)
            )"""
        )

    def record_stats(
        self,
        task_name: str,
        user_id: str,
        sign_date: str,
        attempted: int,
        succeeded: int,
    ) -> None:
        """按天累计实际执行的对话数，不能从去重后的签到日期反推成功率。"""
        if not attempted:
            return
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO sign_stats VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(task_name, user_id, sign_date) DO UPDATE SET
                       attempted=attempted+excluded.attempted,
                       succeeded=succeeded+excluded.succeeded""",
                (task_name, user_id, sign_date, attempted, succeeded),
            )

    def daily_stats(self, day: str | None = None) -> list[dict]:
        query = "SELECT task_name AS task, user_id, sign_date AS date, attempted, succeeded FROM sign_stats"
        with self._connect() as conn:
            rows = (
                conn.execute(query + " WHERE sign_date=?", (day,))
                if day
                else conn.execute(query)
            )
            return [dict(row) for row in rows]

    def clear_before(self, before: str) -> dict[str, int]:
        # 每个任务和用户的最后一条记录仍用于重启时判断是否到期。
        with self._connect() as conn:
            removed = conn.execute(
                """DELETE FROM sign_records WHERE sign_date < ? AND
                   (task_name, user_id, sign_date) NOT IN (
                       SELECT task_name, user_id, MAX(sign_date) FROM sign_records
                       GROUP BY task_name, user_id
                   )""",
                (before,),
            ).rowcount
            stats = conn.execute(
                "DELETE FROM sign_stats WHERE sign_date < ?", (before,)
            ).rowcount
        return {"records": removed, "stats": stats}

    def _upsert_records(
        self,
        conn: sqlite3.Connection,
        task_name: str,
        user_id: str,
        items: Iterable[tuple[str, str]],
        *,
        account: str | None = None,
        source: str = "runtime",
        preserve_existing: bool = False,
    ) -> int:
        rows = [
            (
                task_name,
                user_id,
                sign_date,
                signed_at,
                account,
                source,
            )
            for sign_date, signed_at in items
        ]
        if not rows:
            return 0
        query = """
            INSERT INTO sign_records (
                task_name,
                user_id,
                sign_date,
                signed_at,
                account,
                source
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_name, user_id, sign_date) DO
            """
        if preserve_existing:
            query += " NOTHING"
        else:
            query += """ UPDATE SET
                signed_at = excluded.signed_at,
                account = excluded.account,
                source = excluded.source"""
        return conn.executemany(query, rows).rowcount

    def upsert_record(
        self,
        task_name: str,
        user_id: str,
        sign_date: str,
        signed_at: str,
        *,
        account: str | None = None,
        source: str = "runtime",
    ) -> None:
        with self._connect() as conn:
            self._upsert_records(
                conn,
                task_name,
                user_id,
                [(sign_date, signed_at)],
                account=account,
                source=source,
            )
            conn.commit()

    def rename_task(self, source: Path, target: Path) -> None:
        old, new = source.name, target.name
        with self._connect() as conn:
            if conn.execute(
                "SELECT 1 FROM sign_records WHERE task_name=? UNION ALL SELECT 1 FROM sign_stats WHERE task_name=? LIMIT 1",
                (new, new),
            ).fetchone():
                raise FileExistsError(new)
            conn.execute(
                "UPDATE sign_records SET task_name=? WHERE task_name=?", (new, old)
            )
            conn.execute(
                "UPDATE sign_stats SET task_name=? WHERE task_name=?", (new, old)
            )
            source.rename(target)
            try:
                conn.commit()
            except sqlite3.Error:
                target.rename(source)
                raise

    def has_records(self, task_name: str, user_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1
                FROM sign_records
                WHERE task_name = ? AND user_id = ?
                LIMIT 1
                """,
                (task_name, user_id),
            ).fetchone()
        return row is not None

    def load_records(self, task_name: str, user_id: str) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT sign_date, signed_at
                FROM sign_records
                WHERE task_name = ? AND user_id = ?
                ORDER BY sign_date ASC
                """,
                (task_name, user_id),
            ).fetchall()
        return {row["sign_date"]: row["signed_at"] for row in rows}

    def list_record_groups(self) -> list[SignRecordGroup]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT task_name, user_id, sign_date, signed_at
                FROM sign_records
                ORDER BY task_name ASC, user_id ASC, sign_date DESC
                """
            ).fetchall()

        grouped: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for row in rows:
            key = (row["task_name"], row["user_id"])
            grouped.setdefault(key, []).append((row["sign_date"], row["signed_at"]))

        return [
            SignRecordGroup(task_name=task_name, user_id=user_id, records=records)
            for (task_name, user_id), records in grouped.items()
        ]

    def list_recent_records(
        self,
        limit: int = 10,
        *,
        task_name: str | None = None,
        user_id: str | None = None,
    ) -> list[RecentSignRecord]:
        query = [
            "SELECT task_name, user_id, sign_date, signed_at, account, source",
            "FROM sign_records",
        ]
        conditions = []
        params: list[object] = []
        if task_name:
            conditions.append("task_name = ?")
            params.append(task_name)
        if user_id:
            conditions.append("user_id = ?")
            params.append(user_id)
        if conditions:
            query.append("WHERE " + " AND ".join(conditions))
        query.append("ORDER BY signed_at DESC, task_name ASC, user_id ASC")
        query.append("LIMIT ?")
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute("\n".join(query), params).fetchall()

        return [
            RecentSignRecord(
                task_name=row["task_name"],
                user_id=row["user_id"],
                sign_date=row["sign_date"],
                signed_at=row["signed_at"],
                account=row["account"],
                source=row["source"],
            )
            for row in rows
        ]

    @staticmethod
    def load_json_records(path: str | Path) -> dict[str, str]:
        file_path = Path(path)
        if not file_path.is_file():
            return {}
        try:
            with open(file_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def import_json_file(
        self,
        task_name: str,
        user_id: str,
        path: str | Path,
        *,
        account: str | None = None,
        source: str = "json_migrated",
    ) -> int:
        records = self.load_json_records(path)
        if not records:
            return 0
        with self._connect() as conn:
            count = self._upsert_records(
                conn,
                task_name,
                user_id,
                records.items(),
                account=account,
                source=source,
            )
            conn.commit()
        return count

    def migrate_all_json_records(
        self,
        *,
        legacy_user_id: str | None = None,
        remove_files: bool = False,
        preserve_existing: bool = False,
        account: str | None = None,
    ) -> MigrationSummary:
        summary = MigrationSummary()
        signs_dir = self.workdir / "signs"
        if not signs_dir.is_dir():
            return summary

        with self._connect() as conn:
            for path in sorted(signs_dir.rglob("sign_record.json")):
                resolved = self.resolve_record_target(
                    path, legacy_user_id=legacy_user_id
                )
                if resolved is None:
                    summary.skipped_files.append(path)
                    continue
                task_name, user_id = resolved
                records = self.load_json_records(path)
                if not records:
                    summary.skipped_files.append(path)
                    continue
                count = self._upsert_records(
                    conn,
                    task_name,
                    user_id,
                    records.items(),
                    account=account,
                    source="json_migrated",
                    preserve_existing=preserve_existing,
                )
                if count == 0:
                    continue
                summary.migrated_files += 1
                summary.migrated_records += count
                if remove_files:
                    path.unlink()
                    summary.removed_files += 1
            conn.commit()
        return summary

    def resolve_record_target(
        self,
        path: str | Path,
        *,
        legacy_user_id: str | None = None,
    ) -> tuple[str, str] | None:
        file_path = Path(path)
        signs_dir = self.workdir / "signs"
        relative_parts = file_path.relative_to(signs_dir).parts
        if len(relative_parts) >= 3:
            return relative_parts[0], relative_parts[1]
        if len(relative_parts) == 2:
            # 旧版布局使用不含 user_id 层级的 signs/<task>/sign_record.json，
            # 因此需要显式指定 user_id，或确保只有一个已知用户。
            user_id = legacy_user_id or self._infer_single_user_id()
            if user_id:
                return relative_parts[0], user_id
        return None

    def _infer_single_user_id(self) -> str | None:
        users_dir = self.workdir / "users"
        if not users_dir.is_dir():
            return None
        user_ids = [
            path.name
            for path in users_dir.iterdir()
            if path.is_dir() and path.name.isdigit()
        ]
        if len(user_ids) == 1:
            return user_ids[0]
        return None
