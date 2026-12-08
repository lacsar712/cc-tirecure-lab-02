# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("TIRECURE_DATA") or "/data")
DB_PATH = DATA / "tirecure.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS green_tire(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mold_lot TEXT NOT NULL,
  sku TEXT NOT NULL,
  blank_kg REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cure_batch(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_no TEXT NOT NULL,
  mold_lot TEXT NOT NULL,
  charge_pcs REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS press_curve(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  curve_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  peak_c REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- TC02 曲线段边表：正式曲线段主行与峰值挂靠边跨表同事务双写、联查对账。
CREATE TABLE IF NOT EXISTS press_curve_edge(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  edge_no TEXT NOT NULL,
  curve_id INTEGER,
  curve_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  edge_kind TEXT NOT NULL DEFAULT 'peak',
  seq INTEGER NOT NULL DEFAULT 0,
  peak_c REAL,
  track TEXT NOT NULL DEFAULT 'formal',
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS rheometer_point(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rheo_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  tc90_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS demold_cool(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cool_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  exit_c REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS uniformity_check(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uni_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  rfv REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS balance_recheck(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bal_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  gram_mm REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cure_cert(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  sign_grade REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
-- TC02 争用门闩：同一批次至多一条「正式」曲线主行，双开只成一路。
CREATE UNIQUE INDEX IF NOT EXISTS ux_press_curve_formal_batch
  ON press_curve(batch_no) WHERE status='正式';
-- 每条曲线的同一边种（峰值挂靠）只允许一条边，主行↔边一一挂靠。
CREATE UNIQUE INDEX IF NOT EXISTS ux_press_curve_edge_curve_kind
  ON press_curve_edge(curve_id, edge_kind);
CREATE INDEX IF NOT EXISTS ix_press_curve_edge_batch
  ON press_curve_edge(batch_no);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    # WAL + NORMAL：本实验库单容器使用，兼顾并发双开争用与提交延迟；
    # busy_timeout 让 BEGIN IMMEDIATE 写锁争用按毫秒级等待而非立即报错。
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def ensure_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()
