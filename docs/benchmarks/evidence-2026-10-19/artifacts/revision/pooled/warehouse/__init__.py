"""Cross-module SQLite inventory and order system.

Public entry point: ``warehouse.Inventory``. The package import itself never
touches the filesystem; a database file is only created (if needed) when
``Inventory(db_path)`` is instantiated with an explicit path supplied by
the caller.
"""

from __future__ import annotations

import math
import threading

from warehouse import store

__all__ = ["Inventory"]


# -- validation helpers (shared by every business method) ----------------

def _require_id(value, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str")
    if not value:
        raise ValueError(f"{name} must be a non-empty str")
    return value


def _require_qty(value, name: str = "qty") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be a positive int")
    if value <= 0:
        raise ValueError(f"{name} must be a positive int")
        return value


def _require_time(value, name: str) -> int | float:
    """Finite int/float (bools rejected); too-large ints are ValueError.

    Ints beyond SQLite's signed 64-bit range cannot round-trip the store,
    so they are reported as ValueError like other non-finite inputs.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a finite int or float")
    if isinstance(value, int):
        if not -(2**63) <= value < 2**63:
            raise ValueError(f"{name} must fit a signed 64-bit integer")
    elif not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return value


def _require_items(items) -> dict:
    if not isinstance(items, dict):
        raise TypeError("items must be a non-empty dict")
    if not items:
        raise ValueError("items must be a non-empty dict")
    for sku, qty in items.items():
        _require_id(sku, "sku")
        _require_qty(qty, "item qty")
    return items


def _order_view(state: str, items: dict) -> dict:
    return {"state": state, "items": dict(items)}


class Inventory:
    """Business interface: restock / place / cancel / fulfill / inspect.

    A single instance serializes its own method calls with a lock; several
    instances may share the same database file concurrently -- SQLite
    write transactions (BEGIN IMMEDIATE, retried on lock errors) keep
    every operation atomic.
    """

    def __init__(self, db_path):
        self._lock = threading.RLock()
        self._store = store.Store(db_path)

    def close(self) -> None:
        self._store.close()

    # -- stock ------------------------------------------------------------
    def restock(self, sku, qty, op_id):
        _require_id(sku, "sku")
        _require_qty(qty)
        _require_id(op_id, "op_id")

        def work(cur):
            existing = self._store.read_restock_op(cur, op_id)
            if existing is not None:
                prev_sku, prev_qty = existing
                if prev_sku != sku or prev_qty != qty:
                    raise ValueError(
                        f"op_id {op_id!r} already used with different sku/qty"
                    )
                return  # idempotent replay: nothing changes, ever
            self._store.add_restock_op(cur, op_id, sku, qty)
            self._store.add_stock(cur, sku, qty)

        with self._lock:
            self._store.run(work)

    # -- orders -----------------------------------------------------------
    def place(self, order_id, items):
        _require_id(order_id, "order_id")
        _require_items(items)

        def work(cur):
            existing = self._store.read_order(cur, order_id)
            if existing is not None:
                state, prev_items = existing
                if prev_items != items:
                    raise ValueError(
                        f"order_id {order_id!r} already used with different items"
                    )
                return _order_view(state, prev_items)  # idempotent replay
            for sku, qty in items.items():
                if self._store.read_stock(cur, sku) < qty:
                    raise ValueError(f"insufficient stock for sku {sku!r}")
            # All checks passed: deduct every sku atomically and record order.
            for sku, qty in items.items():
                self._store.subtract_stock(cur, sku, qty)
            self._store.write_order(cur, order_id, "open", items)
            return _order_view("open", items)

        with self._lock:
            return self._store.run(work)

    def cancel(self, order_id):
        _require_id(order_id, "order_id")

        def work(cur):
            found = self._store.read_order(cur, order_id)
            if found is None:
                raise KeyError(order_id)
            state, items = found
            if state == "cancelled":
                return _order_view(state, items)  # idempotent replay
            if state != "open":
                raise ValueError(
                    f"order {order_id!r} is fulfilled and cannot be cancelled"
                )
            for sku, qty in items.items():
                self._store.add_stock(cur, sku, qty)
            self._store.set_order_state(cur, order_id, "cancelled")
            return _order_view("cancelled", items)

        with self._lock:
            return self._store.run(work)

    def fulfill(self, order_id):
        _require_id(order_id, "order_id")

        def work(cur):
            found = self._store.read_order(cur, order_id)
            if found is None:
                raise KeyError(order_id)
            state, items = found
            if state == "fulfilled":
                return _order_view(state, items)  # idempotent replay
            if state != "open":
                raise ValueError(
                    f"order {order_id!r} is cancelled and cannot be fulfilled"
                )
            self._store.set_order_state(cur, order_id, "fulfilled")
            return _order_view("fulfilled", items)

        with self._lock:
            return self._store.run(work)

    # -- inspection ---------------------------------------------------------
    def get_order(self, order_id):
        _require_id(order_id, "order_id")

        def work(cur):
            found = self._store.read_order(cur, order_id)
            if found is None:
                raise KeyError(order_id)
            state, items = found
            return _order_view(state, items)

        with self._lock:
            return self._store.run(work)

    def snapshot(self):
        def work(cur):
            return {
                "stock": self._store.read_all_stock(cur),
                "orders": self._store.read_all_orders(cur),
            }

        with self._lock:
            result = self._store.run(work)
        orders = {
            oid: _order_view(state, items)
            for oid, (state, items) in result["orders"].items()
        }
        return {"stock": dict(result["stock"]), "orders": orders}

    # -- reservations ------------------------------------------------------

    @staticmethod
    def _reservation_view(state, items, expires_at, order_id):
        return {
            "state": state,
            "items": dict(items),
            "expires_at": expires_at,
            "order_id": order_id,
        }

    def reserve(self, reservation_id, items, expires_at):
        """Atomically deduct stock and create a held reservation."""
        _require_id(reservation_id, "reservation_id")
        _require_items(items)
        expires_at = _require_time(expires_at, "expires_at")

        def work(cur):
            found = self._store.read_reservation(cur, reservation_id)
            if found is not None:
                state, prev_items, prev_expires_at, prev_order = found
                if prev_items != items or prev_expires_at != expires_at:
                    raise ValueError(
                        f"reservation {reservation_id!r} already exists"
                        " with different items/expires_at"
                    )
                # Idempotent replay: even after expire/commit, never re-deducts.
                return self._reservation_view(
                    state, prev_items, prev_expires_at, prev_order
                )
            for sku, qty in items.items():
                if self._store.read_stock(cur, sku) < qty:
                    raise ValueError(f"insufficient stock for sku {sku!r}")
            for sku, qty in items.items():
                self._store.subtract_stock(cur, sku, qty)
            was_int = isinstance(expires_at, int)
            self._store.write_reservation(
                cur, reservation_id, "held", items, expires_at, was_int, None
            )
            return self._reservation_view("held", items, expires_at, None)

        with self._lock:
            return self._store.run(work)

    def get_reservation(self, reservation_id):
        _require_id(reservation_id, "reservation_id")

        def work(cur):
            found = self._store.read_reservation(cur, reservation_id)
            if found is None:
                raise KeyError(reservation_id)
            state, items, expires_at, order_id = found
            return self._reservation_view(state, items, expires_at, order_id)

        with self._lock:
            return self._store.run(work)

    def commit(self, reservation_id, order_id, now):
        """Turn an unexpired held reservation into an open order."""
        _require_id(reservation_id, "reservation_id")
        _require_id(order_id, "order_id")
        now = _require_time(now, "now")

        def work(cur):
            found = self._store.read_reservation(cur, reservation_id)
            if found is None:
                raise KeyError(reservation_id)
            state, items, expires_at, prev_order = found
            if state == "committed":
                if prev_order == order_id:
                    return self._reservation_view(
                        state, items, expires_at, prev_order
                    )
                raise ValueError(
                    f"reservation {reservation_id!r} is already committed"
                    f" to order {prev_order!r}"
                )
            if state == "expired":
                raise ValueError(
                    f"reservation {reservation_id!r} has expired"
                    " and cannot be committed"
                )
            if now >= expires_at:
                raise ValueError(
                    f"reservation {reservation_id!r} is not unexpired at"
                    f" now={now}"
                )
            # Failure paths above leave stock untouched; from here the
            # reservation's hold funds the new open order (no re-deduction).
            if self._store.read_order(cur, order_id) is not None:
                raise ValueError(
                    f"order_id {order_id!r} is already used by another order"
                )
            self._store.write_order(cur, order_id, "open", items)
            self._store.set_reservation_committed(cur, reservation_id, order_id)
            return self._reservation_view("committed", items, expires_at, order_id)

        with self._lock:
            return self._store.run(work)

    def expire(self, now):
        """Expire every held reservation with expires_at <= now; return ids
        sorted lexicographically (empty list when there is nothing to do)."""
        now = _require_time(now, "now")

        def work(cur):
            expired = self._store.read_expired_held(cur, now)
            for reservation_id, items in expired:
                for sku, qty in items.items():
                    self._store.add_stock(cur, sku, qty)
                self._store.set_reservation_state(
                    cur, reservation_id, "expired"
                )
            return [reservation_id for reservation_id, _ in expired]

        with self._lock:
            return self._store.run(work)
