"""Persistence layer: SQLite connection factory and schema management.

Importing this module creates no files; a database file is only created
when :func:`connect` is called with an explicit path.
"""
from __future__ import annotations

import sqlite3

BUSY_TIMEOUT_MS = 30_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS stock (
    sku  TEXT PRIMARY KEY,
    qty  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    order_id  TEXT PRIMARY KEY,
    state     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_items (
    order_id  TEXT NOT NULL,
    sku       TEXT NOT NULL,
    qty       INTEGER NOT NULL,
    PRIMARY KEY (order_id, sku)
);
CREATE TABLE IF NOT EXISTS restock_ops (
    op_id  TEXT PRIMARY KEY,
    sku    TEXT NOT NULL,
    qty    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS reservations (
    reservation_id  TEXT PRIMARY KEY,
    state           TEXT NOT NULL,
    -- JSON-encoded number: preserves int vs float exactly and supports
    -- arbitrary-precision ints; comparisons happen in the business layer.
    expires_at      TEXT NOT NULL,
    order_id        TEXT
);
CREATE TABLE IF NOT EXISTS reservation_items (
    reservation_id  TEXT NOT NULL,
    sku             TEXT NOT NULL,
    qty             INTEGER NOT NULL,
    PRIMARY KEY (reservation_id, sku)
);
"""


def connect(db_path: object) -> sqlite3.Connection:
    """Open (creating if necessary) the warehouse database and ensure schema.

    The connection is configured so that multiple instances, threads and
    processes can safely operate on the same database file:

    * ``isolation_level=None`` gives full manual transaction control,
    * WAL mode lets readers proceed while a writer is active,
    * a busy timeout makes competing writers queue instead of failing.
    """
    conn = sqlite3.connect(
        str(db_path),
        timeout=BUSY_TIMEOUT_MS / 1000.0,
        isolation_level=None,
        check_same_thread=False,
    )
    conn.execute("PRAGMA busy_timeout = %d" % BUSY_TIMEOUT_MS)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(_SCHEMA)
    return conn
