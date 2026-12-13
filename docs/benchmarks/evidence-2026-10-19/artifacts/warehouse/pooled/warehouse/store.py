"""Persistence layer for the cross-module SQLite inventory and order system.

Only the Python standard library ``sqlite3`` module is used. Each call site
that opens a database file gets its own connection; every mutation runs
inside an explicit ``BEGIN IMMEDIATE`` transaction, and retryable SQLite
lock errors are retried so that several Inventory instances operating on
the same database never surface lock errors and never oversell.
"""

from __future__ import annotations

import json
import sqlite3
import time

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS stocks ("
    " sku TEXT PRIMARY KEY,"
    " qty INTEGER NOT NULL CHECK (qty >= 0))",
    "CREATE TABLE IF NOT EXISTS restock_ops ("
    " op_id TEXT PRIMARY KEY,"
    " sku TEXT NOT NULL,"
    " qty INTEGER NOT NULL CHECK (qty > 0))",
    "CREATE TABLE IF NOT EXISTS orders ("
    " order_id TEXT PRIMARY KEY,"
    " state TEXT NOT NULL,"
    " items_json TEXT NOT NULL)",
)

_MAX_ATTEMPTS = 8
_RETRY_DELAY = 0.05


def _is_lock_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


class Store:
    """SQLite-backed persistence: schema, transactions and row helpers."""

    def __init__(self, db_path):
        self._path = str(db_path)
        self.run(_create_schema)

    # -- connections -----------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        # A fresh connection per transaction: no file handle is kept
        # between operations, so foreign TemporaryDirectory cleanups (e.g.
        # the smoke test) never block on a locked database file.
        return sqlite3.connect(self._path, timeout=15.0, isolation_level=None)

    def close(self) -> None:
        pass  # connections are already closed after every transaction

    # -- transaction machinery -------------------------------------------
    def run(self, work):
        """Apply ``work(cursor)`` inside one BEGIN IMMEDIATE transaction.

        Lock errors trigger a whole-transaction retry (contributed writes
        are rolled back first), so business results are never lost and
        sqlite lock errors are never surfaced by the business layer.
        """
        delay = _RETRY_DELAY
        last: BaseException | None = None
        for attempt in range(_MAX_ATTEMPTS):
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    result = work(conn.cursor())
                    conn.execute("COMMIT")
                except BaseException:
                    self._rollback(conn)
                    raise
                return result
            except sqlite3.OperationalError as exc:
                if _is_lock_error(exc) and attempt + 1 < _MAX_ATTEMPTS:
                    last = exc
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise
            finally:
                conn.close()
        assert last is not None
        raise last

    @staticmethod
    def _rollback(conn: sqlite3.Connection) -> None:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    # -- low level helpers (cursor-scoped, composable in one transaction) --
    @staticmethod
    def read_stock(cur: sqlite3.Cursor, sku: str) -> int:
        row = cur.execute("SELECT qty FROM stocks WHERE sku = ?", (sku,)).fetchone()
        return 0 if row is None else int(row[0])

    @staticmethod
    def read_all_stock(cur: sqlite3.Cursor) -> dict[str, int]:
        rows = cur.execute("SELECT sku, qty FROM stocks").fetchall()
        return {sku: int(qty) for sku, qty in rows}

    @staticmethod
    def add_stock(cur: sqlite3.Cursor, sku: str, amount: int) -> None:
        cur.execute(
            "INSERT INTO stocks (sku, qty) VALUES (?, ?)"
            " ON CONFLICT(sku) DO UPDATE SET qty = qty + excluded.qty",
            (sku, int(amount)),
        )

    @staticmethod
    def subtract_stock(cur: sqlite3.Cursor, sku: str, amount: int) -> None:
        cur.execute(
            "UPDATE stocks SET qty = qty - ? WHERE sku = ?", (int(amount), sku),
        )

    @staticmethod
    def read_restock_op(cur: sqlite3.Cursor, op_id: str):
        row = cur.execute(
            "SELECT sku, qty FROM restock_ops WHERE op_id = ?", (op_id,)
        ).fetchone()
        return None if row is None else (row[0], int(row[1]))

    @staticmethod
    def add_restock_op(cur: sqlite3.Cursor, op_id: str, sku: str, qty: int) -> None:
        cur.execute(
            "INSERT INTO restock_ops (op_id, sku, qty) VALUES (?, ?, ?)",
            (op_id, sku, int(qty)),
        )

    @staticmethod
    def read_order(cur: sqlite3.Cursor, order_id: str):
        row = cur.execute(
            "SELECT state, items_json FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        if row is None:
            return None
        return row[0], json.loads(row[1])

    @staticmethod
    def read_all_orders(cur: sqlite3.Cursor) -> dict[str, tuple[str, dict]]:
        rows = cur.execute(
            "SELECT order_id, state, items_json FROM orders"
        ).fetchall()
        return {oid: (state, json.loads(items)) for oid, state, items in rows}

    @staticmethod
    def write_order(
        cur: sqlite3.Cursor, order_id: str, state: str, items: dict[str, int]
    ) -> None:
        cur.execute(
            "INSERT INTO orders (order_id, state, items_json) VALUES (?, ?, ?)",
            (order_id, state, json.dumps(items)),
        )

    @staticmethod
    def set_order_state(cur: sqlite3.Cursor, order_id: str, state: str) -> None:
        cur.execute(
            "UPDATE orders SET state = ? WHERE order_id = ?", (state, order_id),
        )


def _create_schema(cur: sqlite3.Cursor) -> None:
    for statement in _SCHEMA:
        cur.execute(statement)
