"""SQLite storage. Each transaction has its own connection for concurrent HTTP workers."""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .accounts import SCHEMA as ACCOUNT_SCHEMA


def json_value(value):
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("nonfinite decimal")
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def encode(value):
    return json.dumps(
        value, default=json_value, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS credentials (
    digest TEXT PRIMARY KEY, role TEXT NOT NULL, subject TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, spec TEXT NOT NULL, stopped REAL
);
CREATE INDEX IF NOT EXISTS owner_assets ON assets(owner);
CREATE TABLE IF NOT EXISTS planner_access (
    id INTEGER PRIMARY KEY, asset TEXT NOT NULL REFERENCES assets(id),
    mechanism TEXT NOT NULL, at REAL NOT NULL, planners TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS planner_access_history ON planner_access(asset, mechanism, at, id);
CREATE TABLE IF NOT EXISTS planners (
    hotkey TEXT NOT NULL, at REAL NOT NULL, available INTEGER NOT NULL,
    PRIMARY KEY (hotkey, at)
);
CREATE TABLE IF NOT EXISTS window_evidence (reference TEXT PRIMARY KEY, evidence TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rankings (
    mechanism TEXT NOT NULL, market TEXT NOT NULL, template TEXT NOT NULL,
    at REAL NOT NULL, scores TEXT NOT NULL, reference TEXT NOT NULL,
    PRIMARY KEY (mechanism, market, template, at)
);
CREATE TABLE IF NOT EXISTS ranking_checks (
    mechanism TEXT NOT NULL, market TEXT NOT NULL, template TEXT NOT NULL,
    reference TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY (mechanism, market, template, reference, at)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, asset TEXT NOT NULL REFERENCES assets(id), day TEXT NOT NULL,
    mechanism TEXT NOT NULL, round TEXT NOT NULL, visibility TEXT NOT NULL,
    seed_at REAL NOT NULL, commit_at REAL NOT NULL, close_at REAL NOT NULL, checkpoint REAL NOT NULL,
    revision TEXT NOT NULL, inputs TEXT NOT NULL, scenario TEXT NOT NULL, assigned TEXT,
    ranking TEXT, private_proposal TEXT, baseline TEXT, delivery TEXT, result TEXT,
    baseline_ref TEXT, baseline_day TEXT, baseline_published REAL, result_ref TEXT, selection TEXT,
    UNIQUE (asset, day, mechanism)
);
CREATE TABLE IF NOT EXISTS private_performance (
    job TEXT PRIMARY KEY REFERENCES jobs(id),
    owner TEXT NOT NULL, mechanism TEXT NOT NULL, market TEXT NOT NULL, template TEXT NOT NULL,
    hotkey TEXT NOT NULL, day TEXT NOT NULL, committed REAL NOT NULL, expires REAL NOT NULL,
    observed REAL, kind TEXT CHECK(kind IN ('compared','missed','unrated')),
    change TEXT, per_mw TEXT, suspended_until REAL
);
CREATE INDEX IF NOT EXISTS private_history_by_group
    ON private_performance(owner,mechanism,market,template,committed);
CREATE TABLE IF NOT EXISTS recurrences(
    asset TEXT NOT NULL REFERENCES assets(id), mechanism TEXT NOT NULL, rule TEXT NOT NULL,
    PRIMARY KEY(asset,mechanism)
);
CREATE TABLE IF NOT EXISTS recurring_jobs(
    job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS job_due ON jobs(close_at) WHERE delivery IS NULL;
CREATE INDEX IF NOT EXISTS job_unassigned ON jobs(commit_at) WHERE ranking IS NULL;
CREATE INDEX IF NOT EXISTS private_due ON jobs(checkpoint) WHERE visibility='private';
CREATE INDEX IF NOT EXISTS job_assignment ON jobs(assigned, close_at);
CREATE TABLE IF NOT EXISTS customer_lists (
    round TEXT PRIMARY KEY, envelope TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
    job TEXT NOT NULL REFERENCES jobs(id), hotkey TEXT NOT NULL, proposal TEXT NOT NULL,
    reference TEXT NOT NULL, seen_at REAL NOT NULL, PRIMARY KEY(job, hotkey)
);
CREATE TABLE IF NOT EXISTS submissions (
    reference TEXT PRIMARY KEY, evidence TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS webhooks (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, url TEXT NOT NULL, secret TEXT NOT NULL,
    UNIQUE(owner,url)
);
CREATE TABLE IF NOT EXISTS events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
    event_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS webhook_requests (
    owner TEXT PRIMARY KEY, url TEXT NOT NULL, requested REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS email_receipts (
    org TEXT NOT NULL, user TEXT NOT NULL, sequence INTEGER NOT NULL REFERENCES events(sequence),
    status TEXT NOT NULL CHECK(status IN ('accepted','failed')), PRIMARY KEY(org,user,sequence),
    FOREIGN KEY(org,user) REFERENCES members(org,user) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS outbox (
    subscription TEXT NOT NULL REFERENCES webhooks(id), sequence INTEGER NOT NULL REFERENCES events(sequence),
    attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL, sent INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(subscription,sequence)
);
"""


class Store:
    def __init__(self, path):
        if str(path) == ":memory:":
            raise ValueError("use a database file; the service uses multiple connections")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA + ACCOUNT_SCHEMA)
        with self.connection(write=True) as conn:
            if "selection" not in {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}:
                conn.execute("ALTER TABLE jobs ADD COLUMN selection TEXT")
            if "expires" not in {row[1] for row in conn.execute("PRAGMA table_info(planners)")}:
                conn.execute("ALTER TABLE planners ADD COLUMN expires REAL")

    @contextmanager
    def connection(self, *, write=False):
        conn = sqlite3.connect(self.path, isolation_level=None, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write:
                conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
