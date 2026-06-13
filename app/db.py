"""SQLite persistence for Stripe events.

The Stripe event id is the primary key, which makes inserts idempotent: a
retried webhook for the same event will be ignored rather than duplicated.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator, Optional

# Discord delivery states stored on each row.
DISCORD_PENDING = "pending"
DISCORD_SENT = "sent"
DISCORD_FAILED = "failed"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    stripe_event_id   TEXT PRIMARY KEY,
    event_type        TEXT NOT NULL,
    object_type       TEXT,
    created           INTEGER,
    payload           TEXT NOT NULL,
    discord_status    TEXT NOT NULL DEFAULT 'pending',
    discord_error     TEXT,
    received_at       TEXT NOT NULL DEFAULT (datetime('now')),
    discord_sent_at   TEXT
);
"""


def connect(database_path: str) -> sqlite3.Connection:
    """Open a SQLite connection with sensible defaults."""

    conn = sqlite3.connect(database_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create the events table if it does not already exist."""

    with conn:
        conn.executescript(_SCHEMA)


@contextmanager
def _tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    with conn:
        yield conn


def insert_event(
    conn: sqlite3.Connection,
    *,
    stripe_event_id: str,
    event_type: str,
    object_type: Optional[str],
    created: Optional[int],
    payload: str,
) -> bool:
    """Insert a new event row, ignoring duplicates.

    Returns ``True`` when a new row was inserted, ``False`` when an event with
    the same id already existed (i.e. a Stripe retry).
    """

    with _tx(conn):
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO events
                (stripe_event_id, event_type, object_type, created, payload,
                 discord_status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                stripe_event_id,
                event_type,
                object_type,
                created,
                payload,
                DISCORD_PENDING,
            ),
        )
        return cur.rowcount > 0


def mark_discord_result(
    conn: sqlite3.Connection,
    *,
    stripe_event_id: str,
    success: bool,
    error: Optional[str] = None,
) -> None:
    """Record the outcome of the Discord delivery attempt."""

    with _tx(conn):
        conn.execute(
            """
            UPDATE events
               SET discord_status = ?,
                   discord_error = ?,
                   discord_sent_at = CASE WHEN ? THEN datetime('now') ELSE discord_sent_at END
             WHERE stripe_event_id = ?
            """,
            (
                DISCORD_SENT if success else DISCORD_FAILED,
                None if success else (error or "unknown error"),
                success,
                stripe_event_id,
            ),
        )


def get_event(
    conn: sqlite3.Connection, stripe_event_id: str
) -> Optional[sqlite3.Row]:
    """Fetch a single event row by id, or ``None`` if missing."""

    cur = conn.execute(
        "SELECT * FROM events WHERE stripe_event_id = ?", (stripe_event_id,)
    )
    return cur.fetchone()
