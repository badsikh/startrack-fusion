"""
SQLite schema for satellite health cache.

Tables:
  1. daily_snapshot — one row per (task_id, satellite, date)
  2. anomaly_detail — per-timestamp anomaly records

Design:
  - WAL mode for concurrent read/write safety
  - UNIQUE constraint prevents duplicate daily scans
  - CASCADE delete: removing a snapshot cleans its details
"""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "satellite_health.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS daily_snapshot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    satellite TEXT NOT NULL,
    date TEXT NOT NULL,
    anomaly_summary TEXT NOT NULL,
    stats_detail TEXT NOT NULL,
    raw_result_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(task_id, satellite, date)
);

CREATE TABLE IF NOT EXISTS anomaly_detail (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id INTEGER NOT NULL REFERENCES daily_snapshot(id) ON DELETE CASCADE,
    timestamp TEXT NOT NULL,
    subsystem TEXT NOT NULL,
    anomaly_type TEXT NOT NULL,
    value REAL,
    threshold REAL,
    extra_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_ds_task_date 
    ON daily_snapshot(task_id, satellite, date);

CREATE INDEX IF NOT EXISTS idx_ad_subsystem_ts 
    ON anomaly_detail(subsystem, timestamp);

CREATE INDEX IF NOT EXISTS idx_ad_snapshot 
    ON anomaly_detail(snapshot_id);
"""


def get_db(readonly: bool = False):
    """Get a SQLite connection. Use readonly=True for queries that don't write."""
    if readonly:
        db_path = str(DB_PATH)
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    else:
        db = sqlite3.connect(str(DB_PATH))
    db.row_factory = sqlite3.Row
    if not readonly:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
    return db


def init_db():
    """Create tables if they don't exist. Idempotent."""
    db = get_db()
    db.executescript(SCHEMA_SQL)
    db.commit()
    db.close()
    return str(DB_PATH)
