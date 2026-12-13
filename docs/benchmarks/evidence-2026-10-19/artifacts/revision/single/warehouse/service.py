"""Business layer: the :class:`Inventory` facade.

Validation and business rules live here; every operation is executed as
one atomic SQLite transaction via :mod:`warehouse.store`, so failed calls
leave no trace and concurrent callers cannot oversell.
"""

import math
import os

from . import store

OPEN = "open"
CANCELLED = "cancelled"
FULFILLED = "fulfilled"

HELD = "held"
RES_COMMITTED = "committed"
RES_EXPIRED = "expired"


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


def _require_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(
            "%s must be int or float, got %s"
            % (name, type(value).__name__)
        )
    if not math.isfinite(value):
        raise ValueError("%s must be a finite number" % name)
    return value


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

    # --- reservations ------------------------------------------------------

    def reserve(self, reservation_id, items, expires_at):
        """Atomically deduct stock and create a ``held`` reservation.

        Replaying the same ``reservation_id`` with equal items and a
        numerically equal ``expires_at`` (``10 == 10.0``) is an idempotent
        no-op regardless of the reservation's current state (held,
        expired, committed) and never deducts stock again; any other
        content under the same id raises ``ValueError``.
        """
        reservation_id = _require_id(reservation_id, "reservation_id")
        clean = _require_items(items)
        expires_at = _require_number(expires_at, "expires_at")
        with store.transaction(self._db_path) as conn:
            existing = store.get_reservation(conn, reservation_id)
            if existing is not None:
                if (
                    existing["items"] != clean
                    or existing["expires_at"] != expires_at
                ):
                    raise ValueError(
                        "reservation_id %r already exists with different "
                        "items/expires_at" % reservation_id
                    )
                return
            for sku, qty in clean.items():
                if store.get_stock_qty(conn, sku) < qty:
                    raise ValueError(
                        "insufficient stock for sku %r" % sku
                    )
            for sku, qty in clean.items():
                store.take_stock(conn, sku, qty)
            store.insert_reservation(
                conn, reservation_id, clean, expires_at, HELD
            )

    def get_reservation(self, reservation_id):
        """Return the reservation view or raise ``KeyError``.

        The dict contains exactly ``state``/``items``/``expires_at`` (the
        original int or float)/``order_id`` and is freshly built per call.
        """
        reservation_id = _require_id(reservation_id, "reservation_id")
        with store.transaction(self._db_path, write=False) as conn:
            reservation = store.get_reservation(conn, reservation_id)
        if reservation is None:
            raise KeyError(reservation_id)
        return reservation

    def commit(self, reservation_id, order_id, now):
        """Turn an unexpired ``held`` reservation into an ``open`` order.

        Requires ``now < expires_at``; stock was already deducted by
        ``reserve`` and is never deducted again.  Re-committing a
        committed reservation with the same ``order_id`` is idempotent
        (even once ``now >= expires_at``); with a different ``order_id``
        it raises ``ValueError``.  A target ``order_id`` already used by
        any order raises ``ValueError`` and leaves the reservation held.
        """
        reservation_id = _require_id(reservation_id, "reservation_id")
        order_id = _require_id(order_id, "order_id")
        now = _require_number(now, "now")
        with store.transaction(self._db_path) as conn:
            reservation = store.get_reservation(conn, reservation_id)
            if reservation is None:
                raise KeyError(reservation_id)
            if reservation["state"] == RES_COMMITTED:
                if reservation["order_id"] != order_id:
                    raise ValueError(
                        "reservation %r already committed as order %r"
                        % (reservation_id, reservation["order_id"])
                    )
                return
            if reservation["state"] != HELD:
                raise ValueError(
                    "reservation %r is %s and cannot be committed"
                    % (reservation_id, reservation["state"])
                )
            expires_at = reservation["expires_at"]
            if not now < expires_at:
                raise ValueError(
                    "reservation %r is expired for now=%r "
                    "(expires_at=%r)" % (reservation_id, now, expires_at)
                )
            if store.get_order(conn, order_id) is not None:
                raise ValueError(
                    "order_id %r already exists" % order_id
                )
            store.insert_order(conn, order_id, reservation["items"], OPEN)
            store.set_reservation_committed(conn, reservation_id, order_id)

    def expire(self, now):
        """Expire every ``held`` reservation with ``expires_at <= now``.

        Runs atomically: each expired reservation returns its full stock,
        committed reservations are untouched, and the lexicographically
        sorted list of ids expired by *this* call is returned.  Re-running
        with nothing due yields ``[]``.
        """
        now = _require_number(now, "now")
        expired_ids = []
        with store.transaction(self._db_path) as conn:
            due = [
                (reservation_id, items, expires_at)
                for reservation_id, items, expires_at in (
                    store.list_held_reservations(conn)
                )
                if expires_at <= now
            ]
            for reservation_id, items, _ in due:
                for sku, qty in items.items():
                    store.add_stock(conn, sku, qty)
                store.set_reservation_expired(conn, reservation_id)
                expired_ids.append(reservation_id)
        return sorted(expired_ids)
