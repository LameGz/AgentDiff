"""Business layer: the Inventory API backed by SQLite."""

import json
import os
from contextlib import closing, contextmanager

from . import db


class Inventory:
    def __init__(self, db_path):
        self._db_path = self._validate_db_path(db_path)
        conn = db.connect(self._db_path)
        try:
            db.initialize_schema(conn)
        finally:
            conn.close()

    @staticmethod
    def _validate_db_path(db_path):
        if isinstance(db_path, os.PathLike):
            db_path = os.fspath(db_path)
        if not isinstance(db_path, str):
            raise TypeError(
                "db_path must be str or os.PathLike, got %s" % type(db_path).__name__
            )
        if db_path == "":
            raise ValueError("db_path must not be empty")
        parent = os.path.dirname(os.path.abspath(db_path))
        if not os.path.isdir(parent):
            raise ValueError("parent directory does not exist: %s" % parent)
        return db_path

    @staticmethod
    def _check_id(value, name):
        if not isinstance(value, str):
            raise TypeError("%s must be str, got %s" % (name, type(value).__name__))
        if value == "":
            raise ValueError("%s must not be empty" % name)
        return value

    @staticmethod
    def _check_qty(value, name="qty"):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("%s must be int, got %s" % (name, type(value).__name__))
        if value <= 0:
            raise ValueError("%s must be a positive integer" % name)
        return value

    @classmethod
    def _check_items(cls, items):
        if not isinstance(items, dict):
            raise TypeError("items must be dict, got %s" % type(items).__name__)
        if not items:
            raise ValueError("items must not be empty")
        checked = {}
        for sku, qty in items.items():
            cls._check_id(sku, "sku")
            cls._check_qty(qty, "qty")
            checked[sku] = qty
        return checked

    @contextmanager
    def _write_txn(self):
        conn = db.connect(self._db_path)
        try:
            with db.transaction(conn):
                yield conn
        finally:
            conn.close()

    @contextmanager
    def _read_txn(self):
        conn = db.connect(self._db_path)
        try:
            with db.read_transaction(conn):
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _load_order(conn, order_id):
        row = conn.execute(
            "SELECT state, items_json FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        if row is None:
            raise KeyError(order_id)
        return row[0], row[1]

    @staticmethod
    def _canonical_items(items):
        return json.dumps(items, sort_keys=True, ensure_ascii=False)

    def restock(self, sku, qty, op_id):
        self._check_id(sku, "sku")
        self._check_qty(qty)
        self._check_id(op_id, "op_id")
        with self._write_txn() as conn:
            row = conn.execute(
                "SELECT sku, qty FROM restock_ops WHERE op_id = ?", (op_id,)
            ).fetchone()
            if row is not None:
                if row[0] == sku and row[1] == qty:
                    return
                raise ValueError(
                    "op_id %r already recorded with different content" % (op_id,)
                )
            conn.execute(
                "INSERT INTO restock_ops (op_id, sku, qty) VALUES (?, ?, ?)",
                (op_id, sku, qty),
            )
            conn.execute(
                "INSERT INTO stock (sku, qty) VALUES (?, ?) "
                "ON CONFLICT(sku) DO UPDATE SET qty = qty + excluded.qty",
                (sku, qty),
            )

    def place(self, order_id, items):
        self._check_id(order_id, "order_id")
        items = self._check_items(items)
        canonical = self._canonical_items(items)
        with self._write_txn() as conn:
            row = conn.execute(
                "SELECT items_json FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            if row is not None:
                if row[0] == canonical:
                    return
                raise ValueError(
                    "order_id %r already placed with different items" % (order_id,)
                )
            for sku in sorted(items):
                stock_row = conn.execute(
                    "SELECT qty FROM stock WHERE sku = ?", (sku,)
                ).fetchone()
                available = stock_row[0] if stock_row is not None else 0
                if available < items[sku]:
                    raise ValueError(
                        "insufficient stock for sku %r: available %d, requested %d"
                        % (sku, available, items[sku])
                    )
            for sku in sorted(items):
                conn.execute(
                    "UPDATE stock SET qty = qty - ? WHERE sku = ?", (items[sku], sku)
                )
            conn.execute(
                "INSERT INTO orders (order_id, state, items_json) VALUES (?, 'open', ?)",
                (order_id, canonical),
            )

    def cancel(self, order_id):
        self._check_id(order_id, "order_id")
        with self._write_txn() as conn:
            state, items_json = self._load_order(conn, order_id)
            if state == "cancelled":
                return
            if state == "fulfilled":
                raise ValueError(
                    "order %r is fulfilled and cannot be cancelled" % (order_id,)
                )
            items = json.loads(items_json)
            for sku in sorted(items):
                conn.execute(
                    "INSERT INTO stock (sku, qty) VALUES (?, ?) "
                    "ON CONFLICT(sku) DO UPDATE SET qty = qty + excluded.qty",
                    (sku, items[sku]),
                )
            conn.execute(
                "UPDATE orders SET state = 'cancelled' WHERE order_id = ?",
                (order_id,),
            )

    def fulfill(self, order_id):
        self._check_id(order_id, "order_id")
        with self._write_txn() as conn:
            state, _ = self._load_order(conn, order_id)
            if state == "fulfilled":
                return
            if state == "cancelled":
                raise ValueError(
                    "order %r is cancelled and cannot be fulfilled" % (order_id,)
                )
            conn.execute(
                "UPDATE orders SET state = 'fulfilled' WHERE order_id = ?",
                (order_id,),
            )

    def get_order(self, order_id):
        self._check_id(order_id, "order_id")
        with closing(db.connect(self._db_path)) as conn:
            state, items_json = self._load_order(conn, order_id)
            return {"state": state, "items": json.loads(items_json)}

    def snapshot(self):
        with self._read_txn() as conn:
            stock = {
                sku: qty for sku, qty in conn.execute("SELECT sku, qty FROM stock")
            }
            orders = {}
            for order_id, state, items_json in conn.execute(
                "SELECT order_id, state, items_json FROM orders"
            ):
                orders[order_id] = {"state": state, "items": json.loads(items_json)}
        return {"stock": stock, "orders": orders}
