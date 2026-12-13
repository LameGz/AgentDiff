"""Persistence layer: connections, schema and transaction helpers."""

import sqlite3
import time
from contextlib import contextmanager

BUSY_TIMEOUT_MS = 10000
_MAX_ATTEMPTS = 120
_RETRY_DELAY_S = 0.02

_SCHEMA_STATEMENTS = (
    "CREATE TABLE IF NOT EXISTS stock ("
    "sku TEXT PRIMARY KEY, "
    "qty INTEGER NOT NULL CHECK (qty >= 0))",
    "CREATE TABLE IF NOT EXISTS orders ("
    "order_id TEXT PRIMARY KEY, "
    "state TEXT NOT NULL CHECK (state IN ('open', 'cancelled', 'fulfilled')), "
    "items_json TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS restock_ops ("
    "op_id TEXT PRIMARY KEY, "
    "sku TEXT NOT NULL, "
    "qty INTEGER NOT NULL CHECK (qty > 0))",
)


def _is_busy_error(exc):
    message = str(exc).lower()
    return "locked" in message or "busy" in message


def _retry_on_busy(action):
    for attempt in range(_MAX_ATTEMPTS):
        try:
            return action()
        except sqlite3.OperationalError as exc:
            if not _is_busy_error(exc) or attempt == _MAX_ATTEMPTS - 1:
                raise
            time.sleep(_RETRY_DELAY_S)


def connect(db_path):
    conn = sqlite3.connect(
        str(db_path),
        isolation_level=None,
        check_same_thread=False,
        timeout=BUSY_TIMEOUT_MS / 1000.0,
    )
    _retry_on_busy(lambda: conn.execute("PRAGMA busy_timeout=%d" % BUSY_TIMEOUT_MS).fetchone())
    _retry_on_busy(lambda: conn.execute("PRAGMA journal_mode=WAL").fetchone())
    return conn


def initialize_schema(conn):
    with transaction(conn):
        for statement in _SCHEMA_STATEMENTS:
            conn.execute(statement)


@contextmanager
def transaction(conn):
    _retry_on_busy(lambda: conn.execute("BEGIN IMMEDIATE"))
    try:
        yield conn
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    _retry_on_busy(lambda: conn.execute("COMMIT"))


@contextmanager
def read_transaction(conn):
    conn.execute("BEGIN")
    try:
        yield conn
    finally:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
