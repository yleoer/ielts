"""Append-only answer log shared by desktop clients.

The server never schedules cards: each client replays the log with FSRS.
Rows are deduplicated by ``attempt_id`` and paged by the server row id, which
serves as the sync cursor.

FSRS parameters are optimized on one desktop only, the owner, which publishes the
set it adopted. Other desktops and the phone follow that set instead of optimizing,
so every device replays the log with the same parameters. The first desktop to
publish becomes the owner; another desktop takes over once the owner has not
published for ``OWNER_TIMEOUT`` (a replaced or retired computer).
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PAGE_SIZE = 500
MAX_UPLOAD = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id TEXT UNIQUE NOT NULL,
    device_id TEXT NOT NULL,
    received_at TEXT NOT NULL,
    word_key TEXT NOT NULL,
    word TEXT NOT NULL,
    chinese_meaning TEXT NOT NULL,
    category TEXT NOT NULL,
    user_input TEXT NOT NULL,
    is_correct INTEGER NOT NULL,
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 4),
    reviewed_at TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    first_input_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_attempts_word ON attempts(word_key, reviewed_at);
CREATE TABLE IF NOT EXISTS fsrs_parameters (
    id INTEGER PRIMARY KEY CHECK(id=1),
    device_id TEXT NOT NULL,
    parameters TEXT NOT NULL,
    adopted_at TEXT NOT NULL,
    published_at TEXT NOT NULL
);
"""

# FSRS 6 weights.
PARAMETER_COUNT = 21
# The owner publishes on every full sync (every few minutes while it runs).
OWNER_TIMEOUT = timedelta(days=30)

# Columns returned to clients, in order.
FIELDS = ("attempt_id", "word_key", "word", "chinese_meaning", "category", "user_input",
          "is_correct", "rating", "reviewed_at", "duration_ms", "first_input_ms")


def time_text(value: datetime) -> str:
    """UTC with microseconds, the format every client stores (`2026-01-01T00:00:00.000000Z`)."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _text(item: dict, name: str, maximum: int, minimum: int = 0) -> str:
    value = item.get(name)
    if not isinstance(value, str) or not minimum <= len(value) <= maximum:
        raise ValueError(f"需要有效的 {name}")
    return value


def _number(item: dict, name: str, optional: bool = False) -> float | None:
    value = item.get(name)
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} 必须是非负有限数值")
    return float(value)


def _time(item: dict, name: str) -> str:
    try:
        value = datetime.fromisoformat(_text(item, name, 64, 1).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"需要有效的 {name}") from None
    if value.tzinfo is None:
        raise ValueError(f"{name} 必须包含时区")
    return time_text(value)


def validate_attempt(item: Any) -> tuple:
    if not isinstance(item, dict):
        raise ValueError("作答必须是 JSON 对象")
    word_key = _text(item, "word_key", 200, 1)
    if not word_key.startswith("word-atlas:") or word_key == "word-atlas:":
        raise ValueError("需要有效的 word_key")
    if not isinstance(item.get("is_correct"), bool):
        raise ValueError("需要有效的 is_correct")
    rating = item.get("rating")
    if isinstance(rating, bool) or rating not in (1, 2, 3, 4):
        raise ValueError("需要有效的 rating")
    reviewed = _time(item, "reviewed_at")
    return (
        _text(item, "attempt_id", 100, 1), word_key, _text(item, "word", 1000),
        _text(item, "chinese_meaning", 1000), _text(item, "category", 1000), _text(item, "user_input", 1000),
        int(item["is_correct"]), rating, reviewed,
        _number(item, "duration_ms"), _number(item, "first_input_ms", optional=True),
    )


class Ledger:
    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def sync(self, payload: Any) -> dict[str, Any]:
        """Stores uploaded answers, then returns the log after the client's cursor."""
        if not isinstance(payload, dict):
            raise ValueError("请求必须是 JSON 对象")
        device_id = _text(payload, "device_id", 100, 1)
        cursor = payload.get("cursor", 0)
        if isinstance(cursor, bool) or not isinstance(cursor, int) or cursor < 0:
            raise ValueError("无效的同步游标")
        uploads = payload.get("attempts", [])
        if not isinstance(uploads, list) or len(uploads) > MAX_UPLOAD:
            raise ValueError(f"每次最多上传 {MAX_UPLOAD} 条作答")
        rows = []
        for index, item in enumerate(uploads):
            try:
                rows.append(validate_attempt(item))
            except ValueError as exc:
                raise ValueError(f"第 {index + 1} 条作答无效：{exc}") from None
        received = time_text(datetime.now(timezone.utc))
        with self.lock, self.db:
            accepted = 0
            for row in rows:
                # The first copy of an attempt wins; replays and retries are ignored.
                accepted += self.db.execute("""INSERT OR IGNORE INTO attempts
                    (attempt_id,word_key,word,chinese_meaning,category,user_input,is_correct,rating,
                     reviewed_at,duration_ms,first_input_ms,device_id,received_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (*row, device_id, received)).rowcount
            page = self.db.execute(f"SELECT id,{','.join(FIELDS)} FROM attempts WHERE id > ? ORDER BY id LIMIT ?",
                                   (cursor, PAGE_SIZE + 1)).fetchall()
        more = len(page) > PAGE_SIZE
        page = page[:PAGE_SIZE]
        attempts = [{**{name: row[name] for name in FIELDS}, "is_correct": bool(row["is_correct"])} for row in page]
        return {"accepted": accepted, "duplicates": len(rows) - accepted, "attempts": attempts,
                "next_cursor": page[-1]["id"] if page else cursor, "more": more}

    def parameters(self) -> dict[str, Any] | None:
        """The owner's parameter set, or None before any desktop published one."""
        with self.lock:
            row = self.db.execute("SELECT device_id,parameters,adopted_at FROM fsrs_parameters WHERE id=1").fetchone()
        if row is None:
            return None
        return {"device_id": row["device_id"], "parameters": json.loads(row["parameters"]), "adopted_at": row["adopted_at"]}

    def publish_parameters(self, payload: Any) -> dict[str, Any] | None:
        """Stores the set from the owner, or makes the device the owner when there is none
        or the owner has been silent for ``OWNER_TIMEOUT``. Returns the set now in force."""
        if not isinstance(payload, dict):
            raise ValueError("请求必须是 JSON 对象")
        device_id = _text(payload, "device_id", 100, 1)
        values = payload.get("parameters")
        if (not isinstance(values, list) or len(values) != PARAMETER_COUNT
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values)):
            raise ValueError(f"parameters 必须是 {PARAMETER_COUNT} 个有限数值")
        adopted = _time(payload, "adopted_at")
        now = datetime.now(timezone.utc)
        with self.lock, self.db:
            row = self.db.execute("SELECT device_id,published_at FROM fsrs_parameters WHERE id=1").fetchone()
            silent = row is not None and datetime.fromisoformat(row["published_at"].replace("Z", "+00:00")) < now - OWNER_TIMEOUT
            if row is None or row["device_id"] == device_id or silent:
                self.db.execute("INSERT OR REPLACE INTO fsrs_parameters VALUES(1,?,?,?,?)",
                                (device_id, json.dumps([float(v) for v in values]), adopted, time_text(now)))
        return self.parameters()
