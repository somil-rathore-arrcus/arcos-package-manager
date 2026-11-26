"""Durable automation state: SQLite behind one repository class.

v1 keeps everything in JSON/YAML files under out/, which is right for reports
and wrong for a pipeline: a pipeline needs transactions, unique keys that stop
the same commit being processed twice, and history that survives a crash. One
host and a low write rate make SQLite (WAL mode) enough; everything outside this
module talks to `StateStore`, so a server database can replace it later
without touching callers.

Conventions:
  * timestamps are UTC ISO-8601 strings;
  * a column named `x_json` holds JSON and is returned decoded as `x`;
  * every write goes through `transaction()`, serialised by one lock.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .redact import redact

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS tracks (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  config_hash TEXT,
  paused INTEGER NOT NULL DEFAULT 0,
  last_discovery_at TEXT,
  next_discovery_at TEXT,
  state_json TEXT NOT NULL DEFAULT '{}',
  synced_at TEXT
);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  status TEXT NOT NULL,
  trigger TEXT NOT NULL,
  requested_by TEXT,
  batch_id INTEGER,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  summary_json TEXT NOT NULL DEFAULT '{}',
  error TEXT
);
CREATE INDEX IF NOT EXISTS runs_track ON runs(track_id, id);

CREATE TABLE IF NOT EXISTS updates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id TEXT NOT NULL,
  component TEXT NOT NULL,
  sha TEXT NOT NULL,
  short_sha TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '',
  author TEXT,
  authored_at TEXT,
  repository TEXT NOT NULL,
  source_branch TEXT NOT NULL,
  position INTEGER NOT NULL DEFAULT 0,
  kind TEXT NOT NULL DEFAULT 'commit',
  stable_version TEXT,
  patch_id TEXT,
  cves_json TEXT NOT NULL DEFAULT '[]',
  fixes_json TEXT NOT NULL DEFAULT '[]',
  cc_stable INTEGER NOT NULL DEFAULT 0,
  criticality TEXT,
  priority TEXT NOT NULL,
  evidence_json TEXT NOT NULL DEFAULT '[]',
  relevance TEXT NOT NULL,
  relevance_reason TEXT,
  duplicate_status TEXT NOT NULL,
  duplicate_of TEXT,
  status TEXT NOT NULL,
  status_reason TEXT,
  approval_status TEXT NOT NULL DEFAULT 'NOT_REQUESTED',
  files_json TEXT NOT NULL DEFAULT '[]',
  batch_id INTEGER,
  discovered_run_id INTEGER,
  discovered_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (track_id, component, sha)
);
CREATE INDEX IF NOT EXISTS updates_track ON updates(track_id, status);

CREATE TABLE IF NOT EXISTS batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id TEXT NOT NULL,
  component TEXT NOT NULL,
  number INTEGER NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL,
  current_stage TEXT NOT NULL,
  working_branch TEXT NOT NULL,
  protected_branch TEXT NOT NULL,
  repository TEXT NOT NULL,
  base_sha TEXT,
  head_sha TEXT,
  checkpoint_sha TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  UNIQUE (track_id, number)
);

CREATE TABLE IF NOT EXISTS batch_items (
  batch_id INTEGER NOT NULL,
  update_id INTEGER NOT NULL,
  position INTEGER NOT NULL,
  pick_result TEXT,
  picked_sha TEXT,
  conflict_files_json TEXT NOT NULL DEFAULT '[]',
  error TEXT,
  attempted_at TEXT,
  PRIMARY KEY (batch_id, update_id)
);

CREATE TABLE IF NOT EXISTS stage_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL,
  stage TEXT NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  heartbeat_at TEXT,
  summary TEXT,
  failure_reason TEXT,
  owner TEXT,
  details_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE (batch_id, stage, attempt)
);

CREATE TABLE IF NOT EXISTS approvals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id TEXT NOT NULL,
  batch_id INTEGER,
  type TEXT NOT NULL,
  state TEXT NOT NULL,
  requested_action TEXT NOT NULL,
  risk TEXT NOT NULL,
  requested_by TEXT NOT NULL,
  requested_at TEXT NOT NULL,
  decided_by TEXT,
  decided_at TEXT,
  comment TEXT,
  details_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS approvals_state ON approvals(state, track_id);

CREATE TABLE IF NOT EXISTS builds (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL,
  track_id TEXT NOT NULL,
  attempt INTEGER NOT NULL,
  provider TEXT NOT NULL,
  job TEXT NOT NULL,
  branch TEXT NOT NULL,
  params_json TEXT NOT NULL DEFAULT '{}',
  external_id TEXT,
  build_number INTEGER,
  url TEXT,
  status TEXT NOT NULL,
  queued_at TEXT,
  started_at TEXT,
  finished_at TEXT,
  duration_seconds REAL,
  log_excerpt TEXT,
  artifacts_json TEXT NOT NULL DEFAULT '[]',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  failure_reason TEXT,
  failure_category TEXT,
  poll_errors INTEGER NOT NULL DEFAULT 0,
  UNIQUE (batch_id, attempt)
);

CREATE TABLE IF NOT EXISTS test_results (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL,
  track_id TEXT NOT NULL,
  build_id INTEGER,
  stage TEXT NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 1,
  required INTEGER NOT NULL,
  runner TEXT NOT NULL,
  status TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  summary TEXT,
  failure_reason TEXT,
  logs TEXT,
  owner TEXT,
  passed INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0,
  skipped INTEGER NOT NULL DEFAULT 0,
  external_url TEXT,
  recorded_by TEXT,
  state_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE (batch_id, stage, attempt)
);

CREATE TABLE IF NOT EXISTS pull_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL UNIQUE,
  track_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  status TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  base TEXT NOT NULL,
  head TEXT NOT NULL,
  repository TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  external_number TEXT,
  url TEXT,
  compare_url TEXT,
  review_status TEXT NOT NULL DEFAULT 'NOT_STARTED',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event TEXT NOT NULL,
  track_id TEXT,
  batch_id INTEGER,
  channel TEXT NOT NULL,
  target TEXT,
  subject TEXT NOT NULL,
  message TEXT NOT NULL,
  status TEXT NOT NULL,
  error TEXT,
  dedupe_key TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (channel, dedupe_key)
);

CREATE TABLE IF NOT EXISTS logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  level TEXT NOT NULL,
  track_id TEXT,
  batch_id INTEGER,
  run_id INTEGER,
  stage TEXT,
  message TEXT NOT NULL,
  data_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS logs_batch ON logs(batch_id, id);

CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  track_id TEXT,
  batch_id INTEGER,
  subject_type TEXT,
  subject_id TEXT,
  details_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS locks (
  name TEXT PRIMARY KEY,
  holder TEXT NOT NULL,
  acquired_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotency (
  key TEXT PRIMARY KEY,
  scope TEXT NOT NULL,
  result_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workers (
  id TEXT PRIMARY KEY,
  host TEXT,
  pid INTEGER,
  started_at TEXT NOT NULL,
  heartbeat_at TEXT NOT NULL,
  state TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    return datetime.fromisoformat(value)


def later(seconds: float) -> str:
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return moment.isoformat(timespec="seconds")


class StoreError(RuntimeError):
    pass


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(
            str(self.path), check_same_thread=False, isolation_level=None,
            timeout=30,
        )
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA busy_timeout=30000")
        self._migrate()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _migrate(self) -> None:
        with self._lock:
            self._db.executescript(SCHEMA)
            row = self._db.execute("SELECT version FROM schema_version").fetchone()
            if row is None:
                self._db.execute(
                    "INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,)
                )
            elif row["version"] > SCHEMA_VERSION:
                raise StoreError(
                    f"state database {self.path} is schema {row['version']}, newer "
                    f"than this code ({SCHEMA_VERSION}); refusing to touch it"
                )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def transaction(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            else:
                self._db.execute("COMMIT")

    # -- generic helpers ---------------------------------------------------

    def execute(self, sql: str, params: Iterable = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, tuple(params))

    def insert(self, table: str, **values) -> int:
        values = _encode(values)
        columns = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cursor = self.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({marks})", values.values()
        )
        return int(cursor.lastrowid)

    def insert_ignore(self, table: str, **values) -> Optional[int]:
        """Insert unless a unique key already holds the row; None when it does."""
        values = _encode(values)
        columns = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cursor = self.execute(
            f"INSERT OR IGNORE INTO {table} ({columns}) VALUES ({marks})",
            values.values(),
        )
        return int(cursor.lastrowid) if cursor.rowcount else None

    def update(self, table: str, row_id, key: str = "id", **values) -> None:
        if not values:
            return
        values = _encode(values)
        assignments = ", ".join(f"{column} = ?" for column in values)
        self.execute(
            f"UPDATE {table} SET {assignments} WHERE {key} = ?",
            [*values.values(), row_id],
        )

    def one(self, sql: str, params: Iterable = ()) -> Optional[Dict[str, Any]]:
        row = self.execute(sql, params).fetchone()
        return _decode(row) if row else None

    def all(self, sql: str, params: Iterable = ()) -> List[Dict[str, Any]]:
        return [_decode(row) for row in self.execute(sql, params).fetchall()]

    def get(self, table: str, row_id) -> Optional[Dict[str, Any]]:
        return self.one(f"SELECT * FROM {table} WHERE id = ?", (row_id,))

    def scalar(self, sql: str, params: Iterable = ()):
        row = self.execute(sql, params).fetchone()
        return row[0] if row else None

    # -- logs and audit ----------------------------------------------------

    def log(self, level: str, message: str, track_id: Optional[str] = None,
            batch_id: Optional[int] = None, run_id: Optional[int] = None,
            stage: Optional[str] = None, **data) -> None:
        self.insert(
            "logs", ts=now(), level=level.upper(), track_id=track_id,
            batch_id=batch_id, run_id=run_id, stage=stage,
            message=redact(message), data_json=redact(data),
        )

    def audit(self, actor: str, action: str, track_id: Optional[str] = None,
              batch_id: Optional[int] = None, subject_type: Optional[str] = None,
              subject_id=None, **details) -> None:
        self.insert(
            "audit", ts=now(), actor=actor, action=action, track_id=track_id,
            batch_id=batch_id, subject_type=subject_type,
            subject_id=None if subject_id is None else str(subject_id),
            details_json=redact(details),
        )

    # -- locks -------------------------------------------------------------

    def acquire_lock(self, name: str, holder: str, ttl_seconds: float) -> bool:
        """Take or renew a named lease. An expired lease can be taken over."""
        moment = now()
        with self.transaction():
            row = self.one("SELECT * FROM locks WHERE name = ?", (name,))
            if row and row["holder"] != holder and row["expires_at"] > moment:
                return False
            self.execute(
                "INSERT INTO locks (name, holder, acquired_at, expires_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                "holder = excluded.holder, acquired_at = excluded.acquired_at, "
                "expires_at = excluded.expires_at",
                (name, holder, moment, later(ttl_seconds)),
            )
            return True

    def release_lock(self, name: str, holder: str) -> None:
        self.execute("DELETE FROM locks WHERE name = ? AND holder = ?", (name, holder))

    def lock_holder(self, name: str) -> Optional[Dict[str, Any]]:
        row = self.one("SELECT * FROM locks WHERE name = ?", (name,))
        if row and row["expires_at"] > now():
            return row
        return None

    # -- idempotency -------------------------------------------------------

    def remembered(self, key: str, scope: str) -> Optional[Any]:
        row = self.one(
            "SELECT * FROM idempotency WHERE key = ? AND scope = ?", (key, scope)
        )
        return row["result"] if row else None

    def remember(self, key: str, scope: str, result: Any) -> None:
        self.insert_ignore(
            "idempotency", key=key, scope=scope, result_json=result, created_at=now()
        )


def _encode(values: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for key, value in values.items():
        if key.endswith("_json") and not isinstance(value, str):
            value = json.dumps(value, default=str)
        elif hasattr(value, "value") and not isinstance(value, (int, float, str)):
            value = value.value
        elif isinstance(value, bool):
            value = int(value)
        out[key] = value
    return out


def _decode(row: sqlite3.Row) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in row.keys():
        value = row[key]
        if key.endswith("_json"):
            out[key[:-5]] = json.loads(value) if value else None
        else:
            out[key] = value
    return out
