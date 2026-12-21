from contextlib import contextmanager
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional


class LocalSyncStore:
    """Persistent SQLite storage for revision tracking, checksums, and offline retry queue."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.recovered_from_corruption = False
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _create_schema(self) -> None:
        with self._tx() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sync_kv (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS known_revisions (
                    job_key TEXT PRIMARY KEY,
                    sync_revision INTEGER NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS row_snapshots (
                    job_key TEXT PRIMARY KEY,
                    vals_json TEXT NOT NULL,
                    base_rev INTEGER NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idempotency_key TEXT UNIQUE NOT NULL,
                    file_checksum TEXT,
                    payload_json TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    next_retry_at REAL NOT NULL,
                    last_error TEXT,
                    created_at REAL NOT NULL
                );
                """
            )

    def _init_db(self) -> None:
        try:
            self._create_schema()
        except sqlite3.DatabaseError:
            self.recovered_from_corruption = True
            backup_path = self.db_path.with_name(f"{self.db_path.name}.corrupt.{int(time.time())}")
            try:
                if self.db_path.exists():
                    self.db_path.replace(backup_path)
            except OSError:
                self.db_path.unlink(missing_ok=True)
            for suffix in ("-wal", "-shm", "-journal"):
                sidecar = Path(f"{self.db_path}{suffix}")
                if sidecar.exists():
                    sidecar.unlink(missing_ok=True)
            self._create_schema()

    def get_kv(self, key: str, default: str = "") -> str:
        with self._tx() as conn:
            row = conn.execute("SELECT v FROM sync_kv WHERE k = ?", (key,)).fetchone()
            return str(row["v"]) if row else default

    def set_kv(self, key: str, value: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO sync_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                (key, value),
            )

    def get_known_revisions(self) -> Dict[str, int]:
        with self._tx() as conn:
            rows = conn.execute("SELECT job_key, sync_revision FROM known_revisions").fetchall()
            return {str(r["job_key"]): int(r["sync_revision"]) for r in rows}

    def replace_known_revisions(self, rev_map: Dict[str, int]) -> None:
        now = time.time()
        with self._tx() as conn:
            conn.execute("DELETE FROM known_revisions")
            conn.executemany(
                "INSERT INTO known_revisions (job_key, sync_revision, updated_at) VALUES (?, ?, ?)",
                [(k.lower(), int(v), now) for k, v in rev_map.items()],
            )

    # ---- Per-row base snapshots (three-way merge: base snapshot vs local file vs server) ----
    def get_snapshots(self) -> Dict[str, Dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute("SELECT job_key, vals_json, base_rev FROM row_snapshots").fetchall()
            out: Dict[str, Dict[str, Any]] = {}
            for r in rows:
                try:
                    out[str(r["job_key"])] = {"vals": json.loads(r["vals_json"]), "rev": int(r["base_rev"])}
                except (ValueError, TypeError):
                    continue
            return out

    def replace_snapshots(self, snaps: Dict[str, Dict[str, Any]]) -> None:
        now = time.time()
        with self._tx() as conn:
            conn.execute("DELETE FROM row_snapshots")
            conn.executemany(
                "INSERT INTO row_snapshots (job_key, vals_json, base_rev, updated_at) VALUES (?, ?, ?, ?)",
                [(k.lower(), json.dumps(v["vals"]), int(v["rev"]), now) for k, v in snaps.items()],
            )

    def upsert_snapshots(self, snaps: Dict[str, Dict[str, Any]]) -> None:
        now = time.time()
        with self._tx() as conn:
            conn.executemany(
                """
                INSERT INTO row_snapshots (job_key, vals_json, base_rev, updated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(job_key) DO UPDATE SET vals_json = excluded.vals_json,
                    base_rev = excluded.base_rev, updated_at = excluded.updated_at
                """,
                [(k.lower(), json.dumps(v["vals"]), int(v["rev"]), now) for k, v in snaps.items()],
            )

    def enqueue_push(self, idempotency_key: str, file_checksum: str, payload: Dict[str, Any]) -> None:
        now = time.time()
        with self._tx() as conn:
            # Keep only latest queued snapshot unless older ones still hold distinct idempotency keys
            conn.execute(
                """
                INSERT INTO offline_queue (idempotency_key, file_checksum, payload_json, retry_count, next_retry_at, created_at)
                VALUES (?, ?, ?, 0, ?, ?)
                ON CONFLICT(idempotency_key) DO NOTHING
                """,
                (idempotency_key, file_checksum, json.dumps(payload), now, now),
            )

    def next_due_queue_item(self, ignore_backoff: bool = False) -> Optional[Dict[str, Any]]:
        with self._tx() as conn:
            if ignore_backoff:
                row = conn.execute("SELECT * FROM offline_queue ORDER BY id ASC LIMIT 1").fetchone()
            else:
                now = time.time()
                row = conn.execute(
                    "SELECT * FROM offline_queue WHERE next_retry_at <= ? ORDER BY id ASC LIMIT 1",
                    (now,),
                ).fetchone()
            return dict(row) if row else None

    def count_queue(self) -> int:
        with self._tx() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM offline_queue").fetchone()
            return int(row["cnt"]) if row else 0

    def mark_queue_done(self, queue_id: int) -> None:
        with self._tx() as conn:
            conn.execute("DELETE FROM offline_queue WHERE id = ?", (queue_id,))

    def mark_queue_retry(self, queue_id: int, error_msg: str) -> float:
        with self._tx() as conn:
            row = conn.execute("SELECT retry_count FROM offline_queue WHERE id = ?", (queue_id,)).fetchone()
            retries = (int(row["retry_count"]) if row else 0) + 1
            backoff_seconds = min(300.0, 5.0 * (2 ** min(retries - 1, 6)))
            next_at = time.time() + backoff_seconds
            conn.execute(
                "UPDATE offline_queue SET retry_count = ?, next_retry_at = ?, last_error = ? WHERE id = ?",
                (retries, next_at, error_msg[:500], queue_id),
            )
            return backoff_seconds
