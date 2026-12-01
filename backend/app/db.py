from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """老库轻量补列；新库 DDL 已含这些列，PRAGMA 探测后跳过。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(sync_tickets)").fetchall()}
    additions = (
        ("target_basis", "ALTER TABLE sync_tickets ADD COLUMN target_basis TEXT NOT NULL DEFAULT '单源'"),
        ("composite_offset_ms", "ALTER TABLE sync_tickets ADD COLUMN composite_offset_ms INTEGER"),
        ("target_evidence", "ALTER TABLE sync_tickets ADD COLUMN target_evidence TEXT"),
    )
    for name, ddl in additions:
        if name not in cols:
            conn.execute(ddl)


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS devices (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          local_ms INTEGER NOT NULL,
          drift_ppm INTEGER NOT NULL DEFAULT 0,
          sync_state TEXT NOT NULL DEFAULT '空闲',
          note TEXT
        );
        CREATE TABLE IF NOT EXISTS sources (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          reachable INTEGER NOT NULL DEFAULT 1,
          offset_ms INTEGER NOT NULL DEFAULT 0,
          weight INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS sync_tickets (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          source_id INTEGER NOT NULL,
          mode TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT '在途',
          target_ms INTEGER NOT NULL,
          locked_offset_ms INTEGER,
          target_basis TEXT NOT NULL DEFAULT '单源',
          composite_offset_ms INTEGER,
          target_evidence TEXT,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(source_id) REFERENCES sources(id)
        );
        CREATE TABLE IF NOT EXISTS step_runs (
          id INTEGER PRIMARY KEY,
          ticket_id INTEGER NOT NULL,
          before_ms INTEGER NOT NULL,
          after_ms INTEGER NOT NULL,
          at TEXT NOT NULL,
          result TEXT NOT NULL,
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS slew_runs (
          id INTEGER PRIMARY KEY,
          ticket_id INTEGER NOT NULL,
          rate_ppm INTEGER NOT NULL,
          remain_ms INTEGER NOT NULL,
          at TEXT NOT NULL,
          result TEXT NOT NULL,
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS write_stamps (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          ticket_id INTEGER,
          stamp_ms INTEGER NOT NULL,
          follow TEXT NOT NULL,
          at TEXT NOT NULL,
          payload TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS drift_rows (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          ticket_id INTEGER,
          status TEXT NOT NULL DEFAULT '待核',
          gap_ms INTEGER NOT NULL,
          at TEXT NOT NULL,
          note TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS align_bucket (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref_id INTEGER NOT NULL,
          projection TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS clock_rules (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          default_mode TEXT NOT NULL DEFAULT '缓变',
          step_threshold_ms INTEGER NOT NULL DEFAULT 5000,
          slew_rate_ppm INTEGER NOT NULL DEFAULT 200,
          stamp_follow TEXT NOT NULL DEFAULT '跟新钟'
        );
        """
    )
    # 数据库层兜底：同一设备任意时刻至多一张在途单，挡住 check-then-insert 并发双开
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_ticket_one_inflight_per_device
        ON sync_tickets(device_id) WHERE status = '在途'
        """
    )
    _migrate(conn)
