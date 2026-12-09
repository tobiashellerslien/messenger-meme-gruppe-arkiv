import os
import sqlite3
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
MEDIA_DIR = DATA_DIR / "media"
THUMB_DIR = DATA_DIR / "thumbs"
TMP_DIR = DATA_DIR / "tmp"
DB_PATH = DATA_DIR / "memes.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS memes (
    id             INTEGER PRIMARY KEY,
    media_key      TEXT NOT NULL UNIQUE,   -- filename from the export, e.g. 1157728360229128.jpg
    kind           TEXT NOT NULL,          -- image | gif | video
    sender         TEXT NOT NULL,
    timestamp_ms   INTEGER NOT NULL,
    year           INTEGER NOT NULL,
    reactions      TEXT NOT NULL DEFAULT '[]',  -- JSON list of {reaction, actor}
    reaction_count INTEGER NOT NULL DEFAULT 0,
    width          INTEGER,
    height         INTEGER,
    duration       REAL,
    ocr_text       TEXT NOT NULL DEFAULT '',
    ocr_done       INTEGER NOT NULL DEFAULT 0,
    added_at       INTEGER NOT NULL DEFAULT (strftime('%s','now'))
);
CREATE INDEX IF NOT EXISTS idx_memes_ts ON memes(timestamp_ms);
CREATE INDEX IF NOT EXISTS idx_memes_sender ON memes(sender);
CREATE INDEX IF NOT EXISTS idx_memes_pending ON memes(ocr_done);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init() -> None:
    for d in (DATA_DIR, MEDIA_DIR, THUMB_DIR, TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(SCHEMA)


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
