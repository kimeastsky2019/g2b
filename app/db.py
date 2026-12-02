"""SQLite 저장소. 경로는 KSS_DB_PATH, 기본값은 작업 디렉터리의 data/kss.db."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.config import CORE_KEYWORDS, db_path, extra_keywords_from_env, split_keywords

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  client_token TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL,
  phone TEXT NOT NULL,
  phone_norm TEXT NOT NULL,
  addr TEXT NOT NULL,
  deliver_date TEXT NOT NULL,
  memo TEXT NOT NULL DEFAULT '',
  items_json TEXT NOT NULL,
  subtotal INTEGER NOT NULL,
  shipping INTEGER NOT NULL,
  total INTEGER NOT NULL,
  status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_phone ON orders(phone_norm);
CREATE INDEX IF NOT EXISTS idx_orders_token ON orders(client_token);

CREATE TABLE IF NOT EXISTS inquiries (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  category TEXT NOT NULL,
  summary TEXT NOT NULL,
  contact TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'chat'
);

CREATE TABLE IF NOT EXISTS bids (
  notice_no TEXT PRIMARY KEY,
  notice_ord TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  org TEXT NOT NULL DEFAULT '',
  ntce_instt TEXT NOT NULL DEFAULT '',
  item TEXT NOT NULL DEFAULT '',
  qty TEXT NOT NULL DEFAULT '',
  deadline TEXT NOT NULL DEFAULT '',
  price TEXT NOT NULL DEFAULT '',
  price_num INTEGER,
  region TEXT NOT NULL DEFAULT '',
  link TEXT NOT NULL DEFAULT '',
  delivery TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT '',
  keyword TEXT NOT NULL DEFAULT '',
  fit INTEGER NOT NULL DEFAULT 1,
  note TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT '검토',
  source TEXT NOT NULL DEFAULT 'g2b',
  raw_json TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""

BID_COLUMNS = (
    "notice_ord",
    "title",
    "org",
    "ntce_instt",
    "item",
    "qty",
    "deadline",
    "price",
    "price_num",
    "region",
    "link",
    "delivery",
    "category",
    "keyword",
    "fit",
    "note",
    "source",
    "raw_json",
)


def now_iso() -> str:
    return datetime.now(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    now = datetime.now(ZoneInfo("Asia/Seoul"))
    return f"{prefix}-{now.strftime('%y%m%d')}-{secrets.token_hex(2).upper()}"


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def ord_value(value: str) -> int:
    digits = re.sub(r"\D", "", value or "")
    return int(digits) if digits else 0


def merge_keywords(*parts: str) -> str:
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        for word in (part or "").split(","):
            word = word.strip()
            if word and word not in seen:
                seen.add(word)
                out.append(word[:30])
            if len(out) >= 20:
                return ",".join(out)
    return ",".join(out)


def active_keywords(conn: sqlite3.Connection) -> list[str]:
    stored = get_setting(conn, "extra_keywords", "")
    words: list[str] = []
    seen: set[str] = set()
    for word in (*CORE_KEYWORDS, *extra_keywords_from_env(), *split_keywords(stored)):
        if word not in seen:
            seen.add(word)
            words.append(word)
    return words


def save_bid(conn: sqlite3.Connection, notice_no: str, fields: dict[str, Any]) -> str:
    """공고번호로 저장합니다. 이미 있으면 내용은 갱신하고 상태는 유지합니다.

    수집분(source=g2b)은 저장된 차수보다 낮은 차수면 건너뜁니다.
    """
    now = now_iso()
    row = conn.execute(
        "SELECT notice_ord, keyword FROM bids WHERE notice_no = ?",
        (notice_no,),
    ).fetchone()
    if row is None:
        columns = ["notice_no", *BID_COLUMNS, "status", "created_at", "updated_at"]
        values = [
            notice_no,
            *[fields[column] for column in BID_COLUMNS],
            fields.get("status") or "검토",
            now,
            now,
        ]
        marks = ",".join("?" for _ in columns)
        conn.execute(
            f"INSERT INTO bids ({','.join(columns)}) VALUES ({marks})",
            values,
        )
        return "inserted"
    if fields.get("source") == "g2b" and ord_value(str(fields.get("notice_ord") or "")) < ord_value(row["notice_ord"]):
        return "skipped"
    keyword = merge_keywords(row["keyword"], str(fields.get("keyword") or ""))
    assignments: list[str] = []
    values = []
    for column in BID_COLUMNS:
        assignments.append(f"{column} = ?")
        if column == "keyword":
            values.append(keyword)
        else:
            values.append(fields[column])
    assignments.append("updated_at = ?")
    values.append(now)
    values.append(notice_no)
    conn.execute(
        f"UPDATE bids SET {', '.join(assignments)} WHERE notice_no = ?",
        values,
    )
    return "updated"


def list_bids(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM bids ORDER BY "
            "CASE WHEN deadline = '' THEN 1 ELSE 0 END, deadline ASC, updated_at DESC LIMIT 1000"
        )
    )


def update_bid_status(conn: sqlite3.Connection, notice_no: str, status: str) -> bool:
    cur = conn.execute(
        "UPDATE bids SET status = ?, updated_at = ? WHERE notice_no = ?",
        (status, now_iso(), notice_no),
    )
    return cur.rowcount > 0


def insert_order(conn: sqlite3.Connection, order: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO orders (
          id, created_at, client_token, name, phone, phone_norm, addr, deliver_date,
          memo, items_json, subtotal, shipping, total, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            order["id"],
            order["created_at"],
            order["client_token"],
            order["name"],
            order["phone"],
            order["phone_norm"],
            order["addr"],
            order["deliver_date"],
            order["memo"],
            json.dumps(order["items"], ensure_ascii=False),
            order["subtotal"],
            order["shipping"],
            order["total"],
            order["status"],
        ),
    )


def _orders(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        item = dict(row)
        item["items"] = json.loads(item.pop("items_json"))
        out.append(item)
    return out


def list_orders_by_token(conn: sqlite3.Connection, token: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM orders WHERE client_token = ? ORDER BY created_at DESC",
        (token,),
    ).fetchall()
    return _orders(list(rows))


def list_orders_by_phone(conn: sqlite3.Connection, phone_norm: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM orders WHERE phone_norm = ? ORDER BY created_at DESC",
        (phone_norm,),
    ).fetchall()
    return _orders(list(rows))


def list_all_orders(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM orders ORDER BY created_at DESC LIMIT 500").fetchall()
    return _orders(list(rows))


def update_order_status(conn: sqlite3.Connection, order_id: str, status: str) -> bool:
    cur = conn.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
    return cur.rowcount > 0


def insert_inquiry(conn: sqlite3.Connection, inquiry: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO inquiries (id, created_at, category, summary, contact, source)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            inquiry["id"],
            inquiry["created_at"],
            inquiry["category"],
            inquiry["summary"],
            inquiry["contact"],
            inquiry["source"],
        ),
    )


def list_inquiries(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM inquiries ORDER BY created_at DESC LIMIT 500").fetchall()
    return [dict(row) for row in rows]
