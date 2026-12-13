"""Persistence layer: every SQLite touch point of the warehouse package.

The layer owns connections, schema creation, transactions and row-level
helpers.  Business rules live in :mod:`warehouse.service`.

Concurrency contract:

* every helper operates inside a caller-managed explicit transaction
  (``BEGIN IMMEDIATE`` for writes, ``BEGIN DEFERRED`` for reads), so
  check-then-write sequences are serialized by SQLite itself and cannot
  oversell;
* each transaction uses a short-lived connection, so any number of
  ``Inventory`` instances, threads and processes may share one database
  file; a generous busy timeout plus write-lock-first transactions keep
  ``sqlite3.OperationalError`` from leaking to callers under contention.
"""

import json
import sqlite3
from contextlib import contextmanager

SQLITE_MAX_INT = 2 ** 63 - 1

_BUSY_TIMEOUT_MS = 60_000

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS stock ("
    "sku TEXT PRIMARY KEY,"
    "qty INTEGER NOT NULL)",

    "CREATE TABLE IF NOT EXISTS orders ("
    "order_id TEXT PRIMARY KEY,"
    "state TEXT NOT NULL)",

    "CREATE TABLE IF NOT EXISTS order_items ("
    "order_id TEXT NOT NULL,"
    "sku TEXT NOT NULL,"
    "qty INTEGER NOT NULL,"
    "PRIMARY KEY (order_id, sku))",

    "CREATE TABLE IF NOT EXISTS restock_ops ("
    "op_id TEXT PRIMARY KEY,"
    "sku TEXT NOT NULL,"
    "qty INTEGER NOT NULL)",

    # Added in the reservation iteration.  CREATE TABLE IF NOT EXISTS
    # doubles as the auto-migration: legacy databases gain this table on
    # the next Inventory() construction without touching existing rows.
    "CREATE TABLE IF NOT EXISTS reservations ("
    "reservation_id TEXT PRIMARY KEY,"
    "state TEXT NOT NULL,"
    "items TEXT NOT NULL,"
    "expires_at TEXT NOT NULL,"
    "order_id TEXT)",
)


def connect(db_path):
    """Open an autocommit connection with explicit busy handling."""
    conn = sqlite3.connect(
        db_path,
        timeout=_BUSY_TIMEOUT_MS / 1000.0,
        isolation_level=None,
    )
    conn.execute("PRAGMA busy_timeout = %d" % _BUSY_TIMEOUT_MS)
    conn.execute("PRAGMA synchronous = FULL")
    return conn


@contextmanager
def transaction(db_path, write=True):
    """Run one explicit transaction on a fresh connection."""
    conn = connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN DEFERRED")
        try:
            yield conn
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        conn.execute("COMMIT")
    finally:
        conn.close()


def init_db(db_path):
    """Create the schema if needed; safe to call concurrently/repeatedly."""
    conn = connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in _SCHEMA:
                conn.execute(statement)
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    finally:
        conn.close()


# --- stock -----------------------------------------------------------------


def get_stock_qty(conn, sku):
    row = conn.execute(
        "SELECT qty FROM stock WHERE sku = ?", (sku,)
    ).fetchone()
    return row[0] if row is not None else 0


def get_all_stock(conn):
    return {
        sku: qty for sku, qty in conn.execute("SELECT sku, qty FROM stock")
    }


def add_stock(conn, sku, qty):
    row = conn.execute(
        "SELECT qty FROM stock WHERE sku = ?", (sku,)
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO stock (sku, qty) VALUES (?, ?)", (sku, qty)
        )
        return
    new_qty = row[0] + qty
    if new_qty > SQLITE_MAX_INT:
        raise ValueError("stock amount exceeds SQLite INTEGER range")
    conn.execute(
        "UPDATE stock SET qty = ? WHERE sku = ?", (new_qty, sku)
    )


def take_stock(conn, sku, qty):
    conn.execute(
        "UPDATE stock SET qty = qty - ? WHERE sku = ?", (qty, sku)
    )


# --- restock idempotency -----------------------------------------------------


def get_restock_op(conn, op_id):
    row = conn.execute(
        "SELECT sku, qty FROM restock_ops WHERE op_id = ?", (op_id,)
    ).fetchone()
    return (row[0], row[1]) if row is not None else None


def record_restock_op(conn, op_id, sku, qty):
    conn.execute(
        "INSERT INTO restock_ops (op_id, sku, qty) VALUES (?, ?, ?)",
        (op_id, sku, qty),
    )


# --- orders ------------------------------------------------------------------


def get_order(conn, order_id):
    row = conn.execute(
        "SELECT state FROM orders WHERE order_id = ?", (order_id,)
    ).fetchone()
    if row is None:
        return None
    items = {
        sku: qty
        for sku, qty in conn.execute(
            "SELECT sku, qty FROM order_items WHERE order_id = ?",
            (order_id,),
        )
    }
    return {"state": row[0], "items": items}


def list_orders(conn):
    orders = {
        order_id: {"state": state, "items": {}}
        for order_id, state in conn.execute(
            "SELECT order_id, state FROM orders"
        )
    }
    for order_id, sku, qty in conn.execute(
        "SELECT order_id, sku, qty FROM order_items"
    ):
        orders[order_id]["items"][sku] = qty
    return orders


def insert_order(conn, order_id, items, state):
    conn.execute(
        "INSERT INTO orders (order_id, state) VALUES (?, ?)",
        (order_id, state),
    )
    conn.executemany(
        "INSERT INTO order_items (order_id, sku, qty) VALUES (?, ?, ?)",
        ((order_id, sku, qty) for sku, qty in items.items()),
    )


def set_order_state(conn, order_id, state):
    conn.execute(
        "UPDATE orders SET state = ? WHERE order_id = ?", (state, order_id)
    )


# --- reservations ------------------------------------------------------------
#
# items and expires_at are persisted as JSON text: the encoding preserves
# the exact Python numeric type (int vs float), so get_reservation can
# return the original value and numeric-equality idempotency checks can
# compare restored values in Python (exact for mixed int/float).


def _dump_items(items):
    return json.dumps(items, sort_keys=True, ensure_ascii=False)


def get_reservation(conn, reservation_id):
    row = conn.execute(
        "SELECT state, items, expires_at, order_id FROM reservations "
        "WHERE reservation_id = ?",
        (reservation_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "state": row[0],
        "items": json.loads(row[1]),
        "expires_at": json.loads(row[2]),
        "order_id": row[3],
    }


def insert_reservation(conn, reservation_id, items, expires_at, state):
    conn.execute(
        "INSERT INTO reservations "
        "(reservation_id, state, items, expires_at, order_id) "
        "VALUES (?, ?, ?, ?, NULL)",
        (
            reservation_id,
            state,
            _dump_items(items),
            json.dumps(expires_at),
        ),
    )


def set_reservation_committed(conn, reservation_id, order_id):
    conn.execute(
        "UPDATE reservations SET state = ?, order_id = ? "
        "WHERE reservation_id = ?",
        ("committed", order_id, reservation_id),
    )


def set_reservation_expired(conn, reservation_id):
    conn.execute(
        "UPDATE reservations SET state = ? WHERE reservation_id = ?",
        ("expired", reservation_id),
    )


def list_held_reservations(conn):
    rows = conn.execute(
        "SELECT reservation_id, items, expires_at FROM reservations "
        "WHERE state = ?",
        ("held",),
    ).fetchall()
    return [
        (row[0], json.loads(row[1]), json.loads(row[2])) for row in rows
    ]
