"""
Central SQLite access for immich-drop.
All connections go through connect(); all tables and migrations are created
once at startup via init_db() instead of ad hoc DDL in request handlers.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import datetime, timezone

from app.utils import EMAIL_RE

logger = logging.getLogger("immich_drop.db")

_DB_PATH: str = ""


def configure(path: str) -> None:
    global _DB_PATH
    _DB_PATH = path


def connect() -> sqlite3.Connection:
    """Return a new connection to the state DB (short-lived, caller closes)."""
    conn = sqlite3.connect(_DB_PATH, timeout=10)
    # Per connection in SQLite: without it deleting an invite would leave its guests behind
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _normalize_expiries(cur) -> None:
    """Rewrite expiries stored with a timezone by an older version as naive UTC, which is what every comparison expects."""
    for token, value in cur.execute("SELECT token, expires_at FROM invites WHERE expires_at IS NOT NULL").fetchall():
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            continue
        if parsed.tzinfo:
            naive = parsed.astimezone(timezone.utc).replace(tzinfo=None)
            cur.execute("UPDATE invites SET expires_at = ? WHERE token = ?", (naive.isoformat(), token))


def _drop_emails(conn) -> None:
    conn.execute("ALTER TABLE invites DROP COLUMN emails")


def _migrate_guests() -> None:
    """Move the old `invites.emails` column into `invite_guests` and drop it, all or nothing; a failure stops the startup.

    Idempotent: without the column there is nothing to do, and a rolled back run leaves the column for the next one.
    Without guests an email-restricted invite would let nobody in, so this never continues past an error.
    """
    conn = connect()
    try:
        if "emails" not in {row[1] for row in conn.execute("PRAGMA table_info(invites)")}:
            return
        if sqlite3.sqlite_version_info < (3, 35):
            raise RuntimeError("SQLite 3.35 or newer is needed to migrate the invite emails")
        conn.execute("BEGIN IMMEDIATE")
        moved = skipped = 0
        for token, value in conn.execute("SELECT token, emails FROM invites WHERE COALESCE(emails,'') != ''").fetchall():
            for email in {e.strip().lower() for e in re.split(r"[\s,;]+", value)} - {""}:
                if EMAIL_RE.match(email):
                    moved += conn.execute("INSERT OR IGNORE INTO invite_guests (invite_token, email) VALUES (?,?)", (token, email)).rowcount
                else:
                    skipped += 1
        _drop_emails(conn)
        conn.commit()
        logger.info("Moved %d invite emails to invite_guests (%d not valid, skipped)", moved, skipped)
    except Exception as e:
        conn.rollback()
        logger.error("Could not move the invite emails to invite_guests (%s): fix this and restart; nothing was changed", type(e).__name__)
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create all tables and run best-effort column migrations (idempotent)."""
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS uploads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                checksum TEXT UNIQUE,
                filename TEXT,
                size INTEGER,
                device_asset_id TEXT,
                immich_asset_id TEXT,
                created_at TEXT,
                inserted_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS invites (
                token TEXT PRIMARY KEY,
                album_id TEXT,
                album_name TEXT,
                max_uses INTEGER DEFAULT 1,
                used_count INTEGER DEFAULT 0,
                expires_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        # Best-effort column migrations for older databases
        for ddl in (
            "ALTER TABLE invites ADD COLUMN claimed INTEGER DEFAULT 0",
            "ALTER TABLE invites ADD COLUMN claimed_at TEXT",
            "ALTER TABLE invites ADD COLUMN claimed_by_session TEXT",
            "ALTER TABLE invites ADD COLUMN password_hash TEXT",
            "ALTER TABLE invites ADD COLUMN owner_user_id TEXT",
            "ALTER TABLE invites ADD COLUMN owner_email TEXT",
            "ALTER TABLE invites ADD COLUMN owner_name TEXT",
            "ALTER TABLE invites ADD COLUMN name TEXT",
            "ALTER TABLE invites ADD COLUMN disabled INTEGER DEFAULT 0",
            "ALTER TABLE invites ADD COLUMN allow_url_uploads INTEGER DEFAULT 0",
            "ALTER TABLE invites ADD COLUMN sender_name TEXT",
        ):
            try:
                cur.execute(ddl)
            except sqlite3.OperationalError:
                pass
        _normalize_expiries(cur)
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS invite_guests (
                invite_token TEXT NOT NULL REFERENCES invites(token) ON DELETE CASCADE,
                email TEXT NOT NULL,
                lang TEXT,
                sent INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (invite_token, email)
            );
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS platform_cookies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT NOT NULL UNIQUE,
                cookie_string TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS upload_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token TEXT,
                uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
                ip TEXT,
                user_agent TEXT,
                fingerprint TEXT,
                filename TEXT,
                size INTEGER,
                checksum TEXT,
                immich_asset_id TEXT
            );
            """
        )
        try:
            cur.execute("ALTER TABLE upload_events ADD COLUMN access_email TEXT")
        except sqlite3.OperationalError:
            pass
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.commit()
    except Exception as e:
        logger.exception("Failed to initialize state DB: %s", e)
    finally:
        conn.close()
    _migrate_guests()


def get_app_settings(state_db: str, keys: list[str]) -> dict[str, str]:
    """Return the stored values for the given keys (missing keys are omitted)."""
    if not keys:
        return {}
    conn = sqlite3.connect(state_db, timeout=10)
    try:
        marks = ",".join("?" * len(keys))
        rows = conn.execute(
            f"SELECT key, value FROM app_settings WHERE key IN ({marks})", list(keys)
        ).fetchall()
        return {k: v for k, v in rows}
    except sqlite3.Error as e:
        logger.error("Failed to read app settings: %s", e)
        return {}
    finally:
        conn.close()


def set_app_settings(state_db: str, values: dict[str, str]) -> None:
    """Upsert each key/value pair."""
    conn = sqlite3.connect(state_db, timeout=10)
    try:
        conn.executemany(
            "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP",
            list(values.items()),
        )
        conn.commit()
    finally:
        conn.close()


def delete_app_settings(state_db: str, keys: list[str]) -> None:
    """Delete the given keys if present."""
    if not keys:
        return
    conn = sqlite3.connect(state_db, timeout=10)
    try:
        marks = ",".join("?" * len(keys))
        conn.execute(f"DELETE FROM app_settings WHERE key IN ({marks})", list(keys))
        conn.commit()
    finally:
        conn.close()
