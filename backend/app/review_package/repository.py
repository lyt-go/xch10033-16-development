"""复审材料包持久化：与主仓库共用同一个 SQLite 文件，独立表族。

所有写操作在单连接事务内完成；下载请求的幂等键与请求指纹各有唯一索引，
并发重复提交只会落一条下载记录。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterable

from app.store import store

CST = timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def today_compact() -> str:
    return datetime.now(CST).strftime("%Y%m%d")


class ReviewPackageRepo:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self.path = Path(db_path) if db_path else store.path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_tables()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_tables(self) -> None:
        with self.connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS rp_applications (
                    application_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS rp_scope_versions (
                    application_key TEXT NOT NULL,
                    plan_id INTEGER NOT NULL,
                    version TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    is_current INTEGER NOT NULL DEFAULT 0,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (application_key, version)
                );
                CREATE TABLE IF NOT EXISTS rp_chapters (
                    chapter_no TEXT PRIMARY KEY,
                    application_key TEXT NOT NULL,
                    review_id INTEGER NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS rp_downloads (
                    download_no TEXT PRIMARY KEY,
                    request_key TEXT,
                    fingerprint TEXT NOT NULL UNIQUE,
                    application_key TEXT NOT NULL,
                    review_id INTEGER,
                    plan_id INTEGER NOT NULL,
                    pinned_version TEXT NOT NULL,
                    processing_id TEXT NOT NULL,
                    version_set_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    replay_count INTEGER NOT NULL DEFAULT 0,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(request_key)
                );
                CREATE TABLE IF NOT EXISTS rp_slips (
                    slip_no TEXT PRIMARY KEY,
                    download_no TEXT NOT NULL UNIQUE,
                    idempotency_key TEXT,
                    application_key TEXT NOT NULL,
                    review_id INTEGER,
                    plan_id INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(idempotency_key)
                );
                CREATE TABLE IF NOT EXISTS rp_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    ref TEXT,
                    payload TEXT
                );
                """
            )

    # ---------- 通用 ----------
    @staticmethod
    def _dumps(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    @staticmethod
    def _loads(raw: str | None, default: Any = None) -> Any:
        if raw is None:
            return default
        return json.loads(raw)

    def add_event(self, kind: str, ref: str | None = None, payload: dict[str, Any] | None = None) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO rp_events(at, kind, ref, payload) VALUES (?,?,?,?)",
                (now_iso(), kind, ref, self._dumps(payload or {})),
            )

    def list_events(self, ref: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self.connect() as db:
            if ref:
                rows = db.execute(
                    "SELECT * FROM rp_events WHERE ref=? OR payload LIKE ? ORDER BY id DESC LIMIT ?",
                    (ref, f'%"{ref}"%', limit),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM rp_events ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [
            {"id": r["id"], "at": r["at"], "kind": r["kind"], "ref": r["ref"],
             "payload": self._loads(r["payload"], {})}
            for r in rows
        ]

    # ---------- 申请 / 范围版本 / 章节 ----------
    def upsert_application(self, app: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO rp_applications(application_key, payload) VALUES (?,?) "
                "ON CONFLICT(application_key) DO UPDATE SET payload=excluded.payload",
                (app["application_key"], self._dumps(app)),
            )

    def get_application(self, application_key: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM rp_applications WHERE application_key=?", (application_key,)
            ).fetchone()
        return self._loads(row["payload"]) if row else None

    def list_applications(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM rp_applications ORDER BY application_key").fetchall()
        return [self._loads(r["payload"]) for r in rows]

    def find_application_by_review(self, review_id: int) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM rp_applications WHERE json_extract(payload,'$.tech_review_id')=? LIMIT 1",
                (review_id,),
            ).fetchone()
        return self._loads(row["payload"]) if row else None

    def find_application_by_plan(self, plan_id: int) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM rp_applications WHERE json_extract(payload,'$.remedy_plan_id')=? LIMIT 1",
                (plan_id,),
            ).fetchone()
        return self._loads(row["payload"]) if row else None

    def insert_scope_version(self, version: dict[str, Any], *, current: bool = False) -> None:
        with self.connect() as db:
            db.execute("UPDATE rp_scope_versions SET is_current=0 WHERE application_key=?",
                       (version["application_key"],))
            db.execute(
                "INSERT INTO rp_scope_versions(application_key, plan_id, version, seq, is_current, payload) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(application_key, version) DO UPDATE SET "
                "seq=excluded.seq, is_current=excluded.is_current, payload=excluded.payload",
                (version["application_key"], version["plan_id"], version["version"], version["seq"],
                 1 if current else int(version.get("is_current", False)), self._dumps(version)),
            )

    def list_scope_versions(self, application_key: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT payload FROM rp_scope_versions WHERE application_key=? ORDER BY seq",
                (application_key,),
            ).fetchall()
        return [self._loads(r["payload"]) for r in rows]

    def get_scope_version(self, application_key: str, version: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM rp_scope_versions WHERE application_key=? AND version=?",
                (application_key, version),
            ).fetchone()
        return self._loads(row["payload"]) if row else None

    def current_scope_version(self, application_key: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM rp_scope_versions WHERE application_key=? AND is_current=1",
                (application_key,),
            ).fetchone()
            if row:
                return self._loads(row["payload"])
            row = db.execute(
                "SELECT payload FROM rp_scope_versions WHERE application_key=? ORDER BY seq DESC LIMIT 1",
                (application_key,),
            ).fetchone()
        return self._loads(row["payload"]) if row else None

    def upsert_chapter(self, chapter: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO rp_chapters(chapter_no, application_key, review_id, payload) VALUES (?,?,?,?) "
                "ON CONFLICT(chapter_no) DO UPDATE SET application_key=excluded.application_key, "
                "review_id=excluded.review_id, payload=excluded.payload",
                (chapter["chapter_no"], chapter["application_key"], chapter["review_id"],
                 self._dumps(chapter)),
            )

    def get_chapter(self, chapter_no: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM rp_chapters WHERE chapter_no=?", (chapter_no,)).fetchone()
        return self._loads(row["payload"]) if row else None

    def list_chapters(self, application_key: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT payload FROM rp_chapters WHERE application_key=? ORDER BY CAST(SUBSTR(chapter_no,3) AS INTEGER), chapter_no",
                (application_key,),
            ).fetchall()
        return [self._loads(r["payload"]) for r in rows]

    # ---------- 下载请求 / 材料包 ----------
    def insert_download(self, record: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO rp_downloads(download_no, request_key, fingerprint, application_key, review_id, "
                "plan_id, pinned_version, processing_id, version_set_id, status, replay_count, payload, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    record["download_no"], record.get("request_key"), record["fingerprint"],
                    record["application_key"], record.get("review_id"), record["plan_id"],
                    record["pinned_version"], record["processing_id"], record["version_set_id"],
                    record["status"], record.get("replay_count", 0), self._dumps(record), record["created_at"],
                ),
            )

    def update_download(self, download_no: str, record: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE rp_downloads SET request_key=?, replay_count=?, status=?, payload=? WHERE download_no=?",
                (record.get("request_key"), record.get("replay_count", 0), record["status"],
                 self._dumps(record), download_no),
            )

    def get_download_row(self, download_no: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM rp_downloads WHERE download_no=?", (download_no,)
            ).fetchone()

    def get_download(self, download_no: str) -> dict[str, Any] | None:
        row = self.get_download_row(download_no)
        return self._loads(row["payload"]) if row else None

    def find_download_by_key(self, request_key: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM rp_downloads WHERE request_key=?", (request_key,)
            ).fetchone()
        return self._loads(row["payload"]) if row else None

    def find_download_by_fingerprint(self, fingerprint: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM rp_downloads WHERE fingerprint=?", (fingerprint,)
            ).fetchone()
        return self._loads(row["payload"]) if row else None

    def list_downloads(self, application_key: str | None = None, plan_id: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT payload FROM rp_downloads WHERE 1=1"
        args: list[Any] = []
        if application_key:
            sql += " AND application_key=?"
            args.append(application_key)
        if plan_id is not None:
            sql += " AND plan_id=?"
            args.append(plan_id)
        sql += " ORDER BY created_at DESC, download_no DESC"
        with self.connect() as db:
            rows = db.execute(sql, args).fetchall()
        return [self._loads(r["payload"]) for r in rows]

    def next_download_seq(self) -> int:
        prefix = f"RMP-DL-{today_compact()}-%"
        with self.connect() as db:
            row = db.execute(
                "SELECT COUNT(*) AS c FROM rp_downloads WHERE download_no LIKE ?", (prefix,)
            ).fetchone()
        return int(row["c"]) + 1

    def next_slip_seq(self) -> int:
        prefix = f"RMP-BS-{today_compact()}-%"
        with self.connect() as db:
            row = db.execute(
                "SELECT COUNT(*) AS c FROM rp_slips WHERE slip_no LIKE ?", (prefix,)
            ).fetchone()
        return int(row["c"]) + 1

    # ---------- 补审联 ----------
    def insert_slip(self, slip: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO rp_slips(slip_no, download_no, idempotency_key, application_key, review_id, "
                "plan_id, payload, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (slip["slip_no"], slip["download_no"], slip.get("idempotency_key"),
                 slip["application_key"], slip.get("review_id"), slip["plan_id"],
                 self._dumps(slip), slip["submitted_at"]),
            )

    def get_slip(self, slip_no: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM rp_slips WHERE slip_no=?", (slip_no,)).fetchone()
        return self._loads(row["payload"]) if row else None

    def find_slip_by_download(self, download_no: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM rp_slips WHERE download_no=?", (download_no,)).fetchone()
        return self._loads(row["payload"]) if row else None

    def find_slip_by_key(self, idempotency_key: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM rp_slips WHERE idempotency_key=?", (idempotency_key,)
            ).fetchone()
        return self._loads(row["payload"]) if row else None

    def list_slips(self, application_key: str | None = None, plan_id: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT payload FROM rp_slips WHERE 1=1"
        args: list[Any] = []
        if application_key:
            sql += " AND application_key=?"
            args.append(application_key)
        if plan_id is not None:
            sql += " AND plan_id=?"
            args.append(plan_id)
        sql += " ORDER BY created_at DESC, slip_no DESC"
        with self.connect() as db:
            rows = db.execute(sql, args).fetchall()
        return [self._loads(r["payload"]) for r in rows]

    # ---------- 场景重置 ----------
    def reset_scenario_tables(self) -> None:
        with self.connect() as db:
            for table in ("rp_events", "rp_slips", "rp_downloads", "rp_chapters",
                          "rp_scope_versions", "rp_applications"):
                db.execute(f"DELETE FROM {table}")


repo = ReviewPackageRepo()
