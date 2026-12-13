"""Business layer: the :class:`Inventory` facade.

Validation and business rules live here; every operation is executed as
one atomic SQLite transaction via :mod:`warehouse.store`, so failed calls
leave no trace and concurrent callers cannot oversell.
"""

import os

from . import store

OPEN = "open"
CANCELLED = "cancelled"
FULFILLED = "fulfilled"


def _require_id(value, name):
    if not isinstance(value, str):
        raise TypeError(
            "%s must be str, got %s" % (name, type(value).__name__)
        )
    if not value:
        raise ValueError("%s must be a non-empty str" % name)
    return value


def _require_qty(value, name="qty"):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(
            "%s must be int, got %s" % (name, type(value).__name__)
        )
    if value <= 0:
        raise ValueError("%s must be a positive int" % name)
    if value > store.SQLITE_MAX_INT:
        raise ValueError("%s exceeds SQLite INTEGER range" % name)
    return value


def _require_items(items):
    if not isinstance(items, dict):
        raise TypeError(
            "items must be dict, got %s" % type(items).__name__
        )
    if not items:
        raise ValueError("items must be a non-empty dict")
    clean = {}
    for sku, qty in items.items():
        _require_id(sku, "sku")
        _require_qty(qty)
        clean[sku] = qty
    return clean


class Inventory:
    """SQLite-backed inventory and order book.

    ``db_path`` points at a database file whose parent directory already
    exists.  The file (and schema) is created on construction and every
    method call is durably committed before it returns.  Multiple
    instances, threads and processes may share the same file; each single
    instance expects its methods to be used serially.
    """

    def __init__(self, db_path):
        if isinstance(db_path, bool) or not isinstance(
            db_path, (str, os.PathLike)
        ):
            raise TypeError(
                "db_path must be str or os.PathLike, got %s"
                % type(db_path).__name__
            )
        path = os.fspath(db_path)
        if not path:
            raise ValueError("db_path must be non-empty")
        self._db_path = path
        store.init_db(self._db_path)

    # --- stock -----------------------------------------------------------

    def restock(self, sku, qty, op_id):
        """Add ``qty`` units of ``sku``; idempotent per (``op_id``, sku, qty)."""
        sku = _require_id(sku, "sku")
        qty = _require_qty(qty)
        op_id = _require_id(op_id, "op_id")
        with store.transaction(self._db_path) as conn:
            existing = store.get_restock_op(conn, op_id)
            if existing is not None:
                if existing != (sku, qty):
                    raise ValueError(
                        "op_id %r already recorded with different sku/qty"
                        % op_id
                    )
                return
            store.record_restock_op(conn, op_id, sku, qty)
            store.add_stock(conn, sku, qty)

    # --- orders ----------------------------------------------------------

    def place(self, order_id, items):
        """Atomically reserve stock and create an ``open`` order.

        Idempotent when ``order_id`` is replayed with identical items
        (dict order irrelevant); a replay never deducts stock again.
        Raises ``ValueError`` if any sku lacks available stock (unseen
        skus count as 0), leaving stock and orders untouched.
        """
        order_id = _require_id(order_id, "order_id")
        clean = _require_items(items)
        with store.transaction(self._db_path) as conn:
            existing = store.get_order(conn, order_id)
            if existing is not None:
                if existing["items"] != clean:
                    raise ValueError(
                        "order_id %r already exists with different items"
                        % order_id
                    )
                return
            for sku, qty in clean.items():
                if store.get_stock_qty(conn, sku) < qty:
                    raise ValueError("insufficient stock for sku %r" % sku)
            for sku, qty in clean.items():
                store.take_stock(conn, sku, qty)
            store.insert_order(conn, order_id, clean, OPEN)

    def cancel(self, order_id):
        """Move an ``open`` order to ``cancelled`` and return its stock.

        Cancelling an already cancelled order is an idempotent no-op;
        cancelling a fulfilled order is illegal.
        """
        order_id = _require_id(order_id, "order_id")
        with store.transaction(self._db_path) as conn:
            order = store.get_order(conn, order_id)
            if order is None:
                raise KeyError(order_id)
            if order["state"] == CANCELLED:
                return
            if order["state"] != OPEN:
                raise ValueError(
                    "order %r is %s and cannot be cancelled"
                    % (order_id, order["state"])
                )
            for sku, qty in order["items"].items():
                store.add_stock(conn, sku, qty)
            store.set_order_state(conn, order_id, CANCELLED)

    def fulfill(self, order_id):
        """Move an ``open`` order to ``fulfilled`` (stock stays reserved).

        Fulfilling an already fulfilled order is an idempotent no-op;
        fulfilling a cancelled order is illegal.
        """
        order_id = _require_id(order_id, "order_id")
        with store.transaction(self._db_path) as conn:
            order = store.get_order(conn, order_id)
            if order is None:
                raise KeyError(order_id)
            if order["state"] == FULFILLED:
                return
            if order["state"] != OPEN:
                raise ValueError(
                    "order %r is %s and cannot be fulfilled"
                    % (order_id, order["state"])
                )
            store.set_order_state(conn, order_id, FULFILLED)

    # --- reads -----------------------------------------------------------

    def get_order(self, order_id):
        """Return ``{"state": ..., "items": {sku: qty}}`` or raise KeyError."""
        order_id = _require_id(order_id, "order_id")
        with store.transaction(self._db_path, write=False) as conn:
            order = store.get_order(conn, order_id)
        if order is None:
            raise KeyError(order_id)
        return order

    def snapshot(self):
        """Return the full ``{"stock": ..., "orders": ...}`` view.

        The returned structure is freshly built from the database, so
        mutating it never affects stored state.  Skus that were restocked
        but fully consumed stay visible with stock ``0``.
        """
        with store.transaction(self._db_path, write=False) as conn:
            stock = store.get_all_stock(conn)
            orders = store.list_orders(conn)
        return {"stock": stock, "orders": orders}
