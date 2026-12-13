"""Business layer: the :class:`Inventory` facade over SQLite persistence.

Connections are deliberately short-lived: every public operation opens its
own connection, runs one transaction and closes it again.  This keeps file
handles released between calls (required on Windows, where an open database
file cannot be deleted) and lets several instances, threads or processes
operate on the same database file.

Concurrency model
-----------------
Every mutating method runs inside a single ``BEGIN IMMEDIATE`` transaction:
the write lock is taken up front, all reads and writes happen while it is
held, and any failure rolls the whole transaction back.  Combined with the
busy timeout configured in :mod:`warehouse.db`, competing writers simply
queue, so callers only ever see business errors (:class:`ValueError` etc.),
never SQLite lock errors, and concurrent ``place`` calls can never oversell.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager

from .db import connect

OPEN = "open"
CANCELLED = "cancelled"
FULFILLED = "fulfilled"


def _check_id(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError("%s must be str, got %s" % (name, type(value).__name__))
    if not value:
        raise ValueError("%s must not be empty" % name)
    return value


def _check_qty(value: object, name: str = "qty") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("%s must be int, got %s" % (name, type(value).__name__))
    if value <= 0:
        raise ValueError("%s must be a positive integer" % name)
    return value


def _check_items(items: object) -> None:
    if not isinstance(items, dict):
        raise TypeError("items must be dict, got %s" % type(items).__name__)
    if not items:
        raise ValueError("items must not be empty")
    for sku, qty in items.items():
        _check_id(sku, "sku")
        _check_qty(qty)


class Inventory:
    """Inventory and order book persisted in a SQLite database file."""

    def __init__(self, db_path: object):
        if not isinstance(db_path, (str, bytes, os.PathLike)):
            raise TypeError(
                "db_path must be a path, got %s" % type(db_path).__name__
            )
        self._db_path = db_path
        # Explicit initialisation: create the database file and schema now.
        conn = connect(db_path)
        conn.close()

    def close(self) -> None:
        """No-op retained for interface convenience; connections are closed
        after every operation automatically."""
        return None

    # -- transaction helper ---------------------------------------------------

    @contextmanager
    def _tx(self, write: bool):
        conn = connect(self._db_path)
        try:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN DEFERRED")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
        finally:
            conn.close()

    # -- internal queries (caller holds the transaction) ----------------------

    @staticmethod
    def _order_items(conn: sqlite3.Connection, order_id: str) -> dict[str, int]:
        rows = conn.execute(
            "SELECT sku, qty FROM order_items WHERE order_id = ?", (order_id,)
        ).fetchall()
        return {sku: qty for sku, qty in rows}

    @staticmethod
    def _order_state(conn: sqlite3.Connection, order_id: str) -> str:
        row = conn.execute(
            "SELECT state FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        if row is None:
            raise KeyError("order %r not found" % order_id)
        return row[0]

    # -- public API ------------------------------------------------------------

    def restock(self, sku: str, qty: int, op_id: str) -> None:
        """Add ``qty`` units of ``sku`` to available stock.

        Replaying the same ``(op_id, sku, qty)`` is an idempotent no-op no
        matter what happened in between; reusing ``op_id`` with different
        content raises :class:`ValueError`.
        """
        _check_id(sku, "sku")
        _check_qty(qty)
        _check_id(op_id, "op_id")
        with self._tx(write=True) as conn:
            row = conn.execute(
                "SELECT sku, qty FROM restock_ops WHERE op_id = ?", (op_id,)
            ).fetchone()
            if row is not None:
                if row[0] == sku and row[1] == qty:
                    return
                raise ValueError(
                    "op_id %r already recorded with different content" % op_id
                )
            conn.execute(
                "INSERT INTO stock (sku, qty) VALUES (?, ?) "
                "ON CONFLICT(sku) DO UPDATE SET qty = qty + excluded.qty",
                (sku, qty),
            )
            conn.execute(
                "INSERT INTO restock_ops (op_id, sku, qty) VALUES (?, ?, ?)",
                (op_id, sku, qty),
            )

    def place(self, order_id: str, items: dict) -> None:
        """Atomically deduct stock for all SKUs and create an open order.

        If any SKU has insufficient stock nothing is deducted and no order
        is created.  Replaying the same ``order_id`` with equal ``items``
        (dict order irrelevant) is an idempotent no-op even after the order
        was cancelled or fulfilled; different items raise :class:`ValueError`.
        """
        _check_id(order_id, "order_id")
        _check_items(items)
        with self._tx(write=True) as conn:
            row = conn.execute(
                "SELECT order_id FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            if row is not None:
                if self._order_items(conn, order_id) == dict(items):
                    return
                raise ValueError(
                    "order_id %r already exists with different items" % order_id
                )
            for sku, qty in items.items():
                stock_row = conn.execute(
                    "SELECT qty FROM stock WHERE sku = ?", (sku,)
                ).fetchone()
                available = stock_row[0] if stock_row is not None else 0
                if available < qty:
                    raise ValueError(
                        "insufficient stock for sku %r: have %d, need %d"
                        % (sku, available, qty)
                    )
            for sku, qty in items.items():
                conn.execute(
                    "UPDATE stock SET qty = qty - ? WHERE sku = ?", (qty, sku)
                )
            conn.execute(
                "INSERT INTO orders (order_id, state) VALUES (?, ?)",
                (order_id, OPEN),
            )
            conn.executemany(
                "INSERT INTO order_items (order_id, sku, qty) VALUES (?, ?, ?)",
                [(order_id, sku, qty) for sku, qty in items.items()],
            )

    def cancel(self, order_id: str) -> None:
        """Cancel an open order and return all its stock (idempotent)."""
        _check_id(order_id, "order_id")
        with self._tx(write=True) as conn:
            state = self._order_state(conn, order_id)
            if state == CANCELLED:
                return
            if state == FULFILLED:
                raise ValueError(
                    "order %r is fulfilled and cannot be cancelled" % order_id
                )
            for sku, qty in self._order_items(conn, order_id).items():
                conn.execute(
                    "INSERT INTO stock (sku, qty) VALUES (?, ?) "
                    "ON CONFLICT(sku) DO UPDATE SET qty = qty + excluded.qty",
                    (sku, qty),
                )
            conn.execute(
                "UPDATE orders SET state = ? WHERE order_id = ?",
                (CANCELLED, order_id),
            )

    def fulfill(self, order_id: str) -> None:
        """Fulfill an open order (idempotent); cancelled orders cannot fulfill."""
        _check_id(order_id, "order_id")
        with self._tx(write=True) as conn:
            state = self._order_state(conn, order_id)
            if state == FULFILLED:
                return
            if state == CANCELLED:
                raise ValueError(
                    "order %r is cancelled and cannot be fulfilled" % order_id
                )
            conn.execute(
                "UPDATE orders SET state = ? WHERE order_id = ?",
                (FULFILLED, order_id),
            )

    def get_order(self, order_id: str) -> dict:
        """Return ``{"state": ..., "items": {sku: qty}}`` for an order."""
        _check_id(order_id, "order_id")
        with self._tx(write=False) as conn:
            state = self._order_state(conn, order_id)
            items = self._order_items(conn, order_id)
        return {"state": state, "items": items}

    def snapshot(self) -> dict:
        """Return ``{"stock": {sku: qty}, "orders": {order_id: {...}}}``."""
        with self._tx(write=False) as conn:
            stock = {sku: qty for sku, qty in conn.execute("SELECT sku, qty FROM stock")}
            items_by_order: dict[str, dict[str, int]] = {}
            for order_id, sku, qty in conn.execute(
                "SELECT order_id, sku, qty FROM order_items"
            ):
                items_by_order.setdefault(order_id, {})[sku] = qty
            orders = {
                order_id: {"state": state, "items": items_by_order.get(order_id, {})}
                for order_id, state in conn.execute(
                    "SELECT order_id, state FROM orders"
                )
            }
        return {"stock": stock, "orders": orders}
