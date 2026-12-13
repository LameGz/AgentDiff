"""Unit tests for the reservation API (reserve/commit/expire).

Added in iteration 2 on top of the original inventory system. Database
files are always created inside an OS temporary directory, never inside
this workspace.
"""

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from warehouse import Inventory

DROP_RESERVATIONS = (
    "create table stocks ("
    " sku text primary key,"
    " qty integer not null check (qty >= 0))",
    "create table restock_ops ("
    " op_id text primary key,"
    " sku text not null,"
    " qty integer not null check (qty > 0))",
    "create table orders ("
    " order_id text primary key,"
    " state text not null,"
    " items_json text not null)",
)


class _TempDBCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.db = str(Path(self._td.name) / "db.sqlite")


class ReserveTests(_TempDBCase):
    def test_reserve_deducts_stock_and_creates_held(self):
        w = Inventory(self.db)
        w.restock("A", 10, "r1")
        result = w.reserve("res1", {"A": 4}, 100)
        self.assertEqual(
            result,
            {"state": "held", "items": {"A": 4}, "expires_at": 100,
             "order_id": None},
        )
        self.assertEqual(w.snapshot()["stock"], {"A": 6})

    def test_reserve_unseen_sku_treated_as_zero(self):
        w = Inventory(self.db)
        with self.assertRaises(ValueError):
            w.reserve("res1", {"A": 1}, 100)
        self.assertEqual(w.snapshot(), {"stock": {}, "orders": {}})

    def test_reserve_insufficient_stock_is_atomic(self):
        w = Inventory(self.db)
        w.restock("A", 2, "r1")
        w.restock("B", 9, "r2")
        with self.assertRaises(ValueError):
            w.reserve("res1", {"B": 9, "A": 3}, 100)
        self.assertEqual(w.snapshot()["stock"], {"A": 2, "B": 9})
        with self.assertRaises(KeyError):
            w.get_reservation("res1")

    def test_reserve_idempotent_same_content(self):
        w = Inventory(self.db)
        w.restock("A", 10, "r1")
        first = w.reserve("res1", {"A": 4}, 100)
        again = w.reserve("res1", {"A": 4}, 100)
        self.assertEqual(first, again)
        self.assertEqual(w.snapshot()["stock"], {"A": 6})

    def test_reserve_idempotent_handles_numeric_equal_expires_at(self):
        w = Inventory(self.db)
        w.restock("A", 10, "r1")
        w.reserve("res1", {"A": 4}, 100)       # int expires_at
        again = w.reserve("res1", {"A": 4}, 100.0)  # float, equal value
        self.assertEqual(again["expires_at"], 100)
        self.assertIsInstance(again["expires_at"], int)
        self.assertEqual(w.snapshot()["stock"], {"A": 6})

    def test_reserve_idempotent_after_commit_and_after_expire(self):
        w = Inventory(self.db)
        w.restock("A", 5, "r1")
        w.reserve("res", {"A": 2}, 10)
        w.commit("res", "o1", 5)
        replay = w.reserve("res", {"A": 2}, 10)
        self.assertEqual(
            replay,
            {"state": "committed", "items": {"A": 2}, "expires_at": 10,
             "order_id": "o1"},
        )
        self.assertEqual(w.snapshot()["stock"]["A"], 3)  # no re-deduction

        w.restock("B", 5, "r2")
        w.reserve("res2", {"B": 2}, 10)
        w.expire(20)
        replay2 = w.reserve("res2", {"B": 2}, 10)  # replay after expiry
        self.assertEqual(replay2["state"], "expired")
        # no extra stock returned and no extra deduction
        self.assertEqual(w.snapshot()["stock"], {"A": 3, "B": 5})

    def test_reserve_different_content_raises(self):
        w = Inventory(self.db)
        w.restock("A", 5, "r1")
        w.reserve("res1", {"A": 2}, 100)
        with self.assertRaises(ValueError):
            w.reserve("res1", {"A": 3}, 100)
        with self.assertRaises(ValueError):
            w.reserve("res1", {"A": 1, "B": 1}, 100)
        with self.assertRaises(ValueError):
            w.reserve("res1", {"A": 2}, 101)
        self.assertEqual(
            w.get_reservation("res1"),
            {"state": "held", "items": {"A": 2}, "expires_at": 100,
             "order_id": None},
        )
        self.assertEqual(w.snapshot()["stock"], {"A": 3})

    def test_reserve_validation(self):
        w = Inventory(self.db)
        for bad_id in (1, None, True):
            with self.assertRaises(TypeError):
                w.reserve(bad_id, {"A": 1}, 100)
        with self.assertRaises(ValueError):
            w.reserve("", {"A": 1}, 100)
        for bad_exp in ("100", True, None, [], {}):
            with self.assertRaises(TypeError):
                w.reserve("res", {"A": 1}, bad_exp)
        for bad_exp in (float("inf"), float("-inf"), float("nan"),
                        2**63, -(2**63) - 1):
            with self.assertRaises(ValueError):
                w.reserve("res", {"A": 1}, bad_exp)
        for bad_items in ([("A", 1)], {}, None, "items"):
            with self.assertRaises((TypeError, ValueError)):
                w.reserve("res", bad_items, 100)
        with self.assertRaises(ValueError):
            w.reserve("res", {"A": 0}, 100)
        with self.assertRaises(TypeError):
            w.reserve("res", {1: 1}, 100)
        with self.assertRaises(ValueError):
            w.reserve("res", {"": 1}, 100)
        self.assertEqual(w.snapshot(), {"stock": {}, "orders": {}})


class GetReservationTests(_TempDBCase):
    def test_exact_shape(self):
        w = Inventory(self.db)
        w.restock("A", 5, "r1")
        w.reserve("res", {"A": 2}, 2.5)
        view = w.get_reservation("res")
        self.assertEqual(
            view,
            {"state": "held", "items": {"A": 2}, "expires_at": 2.5,
             "order_id": None},
        )
        self.assertEqual(
            set(view.keys()), {"state", "items", "expires_at", "order_id"},
        )
        self.assertEqual(set(view["items"].keys()), {"A"})

    def test_float_expires_at_is_preserved(self):
        w = Inventory(self.db)
        w.restock("A", 5, "r1")
        w.restock("B", 5, "r2")
        w.reserve("res1", {"A": 1}, 3.5)
        w.reserve("res2", {"B": 1}, 4)
        self.assertEqual(w.get_reservation("res1")["expires_at"], 3.5)
        self.assertIsInstance(w.get_reservation("res1")["expires_at"], float)
        self.assertEqual(w.get_reservation("res2")["expires_at"], 4)
        self.assertIsInstance(w.get_reservation("res2")["expires_at"], int)

    def test_missing(self):
        w = Inventory(self.db)
        with self.assertRaises(KeyError):
            w.get_reservation("missing")

    def test_returned_objects_are_isolated(self):
        w = Inventory(self.db)
        w.restock("A", 5, "r1")
        view = w.reserve("res", {"A": 2}, 10)
        view["items"]["A"] = 999
        self.assertEqual(w.get_reservation("res")["items"], {"A": 2})
        self.assertEqual(w.snapshot()["stock"], {"A": 3})

    def test_bad_id_types(self):
        w = Inventory(self.db)
        with self.assertRaises(TypeError):
            w.get_reservation(1)
        with self.assertRaises(ValueError):
            w.get_reservation("")


class CommitTests(_TempDBCase):
    def setUp(self):
        super().setUp()
        self.w = Inventory(self.db)
        self.w.restock("A", 10, "r1")
        self.w.reserve("res", {"A": 4}, 100)

    def test_commit_creates_open_order_without_re_deduction(self):
        before = self.w.snapshot()["stock"]  # {"A": 6}
        result = self.w.commit("res", "o1", 50)
        self.assertEqual(
            result,
            {"state": "committed", "items": {"A": 4}, "expires_at": 100,
             "order_id": "o1"},
        )
        self.assertEqual(self.w.get_order("o1"), {"state": "open",
                                                  "items": {"A": 4}})
        self.assertEqual(self.w.snapshot()["stock"], before)
        self.assertEqual(self.w.get_reservation("res")["state"], "committed")

    def test_commit_idempotent_same_order_even_late_now(self):
        self.w.commit("res", "o1", 50)
        again = self.w.commit("res", "o1", 10**9)
        self.assertEqual(again["order_id"], "o1")
        self.assertEqual(again["state"], "committed")
        self.assertEqual(self.w.snapshot()["stock"], {"A": 6})

    def test_commit_same_id_different_order_id_raises(self):
        self.w.commit("res", "o1", 50)
        with self.assertRaises(ValueError):
            self.w.commit("res", "o2", 50)
        self.assertEqual(self.w.get_order("o1")["state"], "open")

    def test_commit_missing(self):
        with self.assertRaises(KeyError):
            self.w.commit("missing", "o1", 50)

    def test_commit_expired_state_raises(self):
        self.w.expire(100)
        before = self.w.snapshot()
        with self.assertRaises(ValueError):
            self.w.commit("res", "o1", 0)
        self.assertEqual(self.w.snapshot(), before)

    def test_commit_now_not_before_expires_at_raises(self):
        self.w.restock("B", 3, "r2")
        self.w.reserve("res2", {"B": 1}, 100)
        for now in (100, 101, 5000):
            with self.assertRaises(ValueError):
                self.w.commit("res2", "o2", now)
        self.assertEqual(
            self.w.get_reservation("res2"),
            {"state": "held", "items": {"B": 1}, "expires_at": 100,
             "order_id": None},
        )
        self.assertEqual(self.w.snapshot()["stock"].get("B"), 2)

    def test_commit_target_order_id_occupied(self):
        self.w.restock("C", 4, "r3")
        self.w.place("occupied", {"C": 2})
        self.w.restock("B", 5, "r2")
        self.w.reserve("resB", {"B": 2}, 100)
        with self.assertRaises(ValueError):
            self.w.commit("resB", "occupied", 50)
        self.assertEqual(
            self.w.get_reservation("resB"),
            {"state": "held", "items": {"B": 2}, "expires_at": 100,
             "order_id": None},
        )
        # occupied order is untouched even with identical items
        self.assertEqual(
            self.w.get_order("occupied"),
            {"state": "open", "items": {"C": 2}},
        )
        self.w.reserve("resSame", {"C": 2}, 100)
        with self.assertRaises(ValueError):
            self.w.commit("resSame", "occupied", 50)
        self.assertEqual(self.w.get_reservation("resSame")["state"], "held")
        self.assertEqual(
            self.w.get_order("occupied"),
            {"state": "open", "items": {"C": 2}},
        )
        self.assertEqual(
            self.w.snapshot()["stock"], {"A": 6, "B": 3, "C": 0},
        )

    def test_committed_order_supports_original_cancel_fulfill(self):
        self.w.commit("res", "o1", 50)
        self.w.cancel("o1")
        self.assertEqual(self.w.snapshot()["stock"], {"A": 10})
        self.assertEqual(
            self.w.get_reservation("res"),
            {"state": "committed", "items": {"A": 4}, "expires_at": 100,
             "order_id": "o1"},
        )
        self.w.restock("D", 4, "r2")
        self.w.reserve("resD", {"D": 4}, 100)
        self.w.commit("resD", "o2", 50)
        self.w.fulfill("o2")
        self.assertEqual(self.w.snapshot()["stock"]["D"], 0)
        self.assertEqual(self.w.get_order("o2")["state"], "fulfilled")

    def test_commit_validation(self):
        for bad in (1, None):
            with self.assertRaises(TypeError):
                self.w.commit(bad, "o1", 50)
            with self.assertRaises(TypeError):
                self.w.commit("res", bad, 50)
        with self.assertRaises(ValueError):
            self.w.commit("", "o1", 50)
        with self.assertRaises(ValueError):
            self.w.commit("res", "", 50)
        for bad_now in ("50", True, None):
            with self.assertRaises(TypeError):
                self.w.commit("res", "o1", bad_now)
        for bad_now in (float("inf"), float("nan"), 2**63):
            with self.assertRaises(ValueError):
                self.w.commit("res", "o1", bad_now)
        self.assertEqual(self.w.snapshot()["stock"], {"A": 6})


class ExpireTests(_TempDBCase):
    def setUp(self):
        super().setUp()
        self.w = Inventory(self.db)
        self.w.restock("A", 20, "r1")
        self.w.reserve("zzz", {"A": 3}, 10)
        self.w.reserve("bbb", {"A": 4}, 10)
        self.w.reserve("aaa", {"A": 5}, 20)   # not yet due at now=10
        self.w.reserve("keep", {"A": 2}, 30)
        self.w.commit("keep", "o1", 5)

    def test_expire_sorted_ids_and_stock_return(self):
        expired = self.w.expire(10)
        self.assertEqual(expired, ["bbb", "zzz"])
        self.assertEqual(self.w.snapshot()["stock"]["A"], 20 - 5 - 2)
        self.assertEqual(self.w.expire(15), [])

    def test_expire_does_not_touch_committed_or_not_due(self):
        self.w.expire(10)
        self.assertEqual(
            self.w.get_reservation("keep"),
            {"state": "committed", "items": {"A": 2}, "expires_at": 30,
             "order_id": "o1"},
        )
        self.assertEqual(self.w.get_reservation("aaa")["state"], "held")
        self.w.expire(20)
        self.assertEqual(self.w.get_reservation("aaa")["state"], "expired")
        self.assertEqual(self.w.expire(20), [])
        self.assertEqual(self.w.expire(19), [])

    def test_expire_boundary_now_equals_expires_at(self):
        self.w.restock("B", 5, "r2")
        self.w.reserve("_boundary", {"B": 1}, 10)
        self.assertEqual(self.w.expire(10), ["_boundary", "bbb", "zzz"])
        self.assertEqual(self.w.snapshot()["stock"]["B"], 5)

    def test_expire_validation(self):
        for bad in ("now", True, None):
            with self.assertRaises(TypeError):
                self.w.expire(bad)
        for bad in (float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                self.w.expire(bad)
        self.assertEqual(self.w.expire(10), ["bbb", "zzz"])


class SnapshotWithReservationsTests(_TempDBCase):
    def test_snapshot_stays_two_fields_and_reflects_holds(self):
        w = Inventory(self.db)
        w.restock("A", 5, "r1")
        w.reserve("res", {"A": 2}, 100)
        snap = w.snapshot()
        self.assertEqual(set(snap.keys()), {"stock", "orders"})
        self.assertEqual(snap["stock"], {"A": 3})
        w.expire(100)
        self.assertEqual(w.snapshot()["stock"], {"A": 5})


class MigrationTests(_TempDBCase):
    def test_old_database_without_reservations_table_migrates(self):
        # Recreate the pre-iteration schema and data by hand: 5 rests in
        # stock of which 2 are held by the open order -> 3 available.
        conn = sqlite3.connect(self.db)
        try:
            with conn:
                for ddl in DROP_RESERVATIONS:
                    conn.execute(ddl)
                conn.execute("INSERT INTO stocks (sku, qty) VALUES ('A', 3)")
                conn.execute(
                    "INSERT INTO restock_ops (op_id, sku, qty)"
                    " VALUES ('r1', 'A', 5)")
                conn.execute(
                    "INSERT INTO orders (order_id, state, items_json)"
                    " VALUES ('o-old', 'open', '{\"A\": 2}')")
        finally:
            conn.close()
        w = Inventory(self.db)
        # history fully preserved
        self.assertEqual(w.snapshot()["stock"], {"A": 3})
        self.assertEqual(
            w.get_order("o-old"), {"state": "open", "items": {"A": 2}})
        # old idempotent restock record still honored
        w.restock("A", 5, "r1")
        self.assertEqual(w.snapshot()["stock"], {"A": 3})
        # same op id with different content still rejected
        with self.assertRaises(ValueError):
            w.restock("A", 7, "r1")
        # reservations work right away on the migrated database
        w.reserve("res", {"A": 3}, 10)
        self.assertEqual(w.snapshot()["stock"], {"A": 0})
        w.expire(10)
        self.assertEqual(w.snapshot()["stock"], {"A": 3})

    def test_migrated_reservation_data_survives_reopen(self):
        w = Inventory(self.db)
        w.restock("A", 5, "r1")
        w.reserve("res", {"A": 2}, 1.5)
        w.commit("res", "o1", 1)
        w2 = Inventory(self.db)
        self.assertEqual(
            w2.get_reservation("res"),
            {"state": "committed", "items": {"A": 2}, "expires_at": 1.5,
             "order_id": "o1"},
        )
        self.assertEqual(w2.snapshot()["stock"], {"A": 3})


class ReservationConcurrencyTests(_TempDBCase):
    def test_parallel_reserve_beyond_stock_no_oversell(self):
        w = Inventory(self.db)
        w.restock("A", 50, "r1")
        results, errors = [], []
        instances = [Inventory(self.db) for _ in range(10)]

        def do(i):
            try:
                instances[i].reserve(f"res-{i}", {"A": 10}, 100)
                results.append(i)
            except ValueError:
                errors.append(i)
            finally:
                instances[i].close()

        threads = [threading.Thread(target=do, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 5)
        self.assertEqual(len(errors), 5)
        self.assertEqual(w.snapshot()["stock"], {"A": 0})
        for i in results:
            self.assertEqual(
                w.get_reservation(f"res-{i}")["state"], "held")

    def test_parallel_commit_same_reservation_same_order_idempotent(self):
        w = Inventory(self.db)
        w.restock("A", 5, "r1")
        w.reserve("res", {"A": 5}, 100)
        failures = []

        def do():
            try:
                Inventory(self.db).commit("res", "o1", 50)
            except (KeyError, ValueError) as exc:
                failures.append(exc)

        threads = [threading.Thread(target=do) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(failures, [])
        self.assertEqual(w.get_order("o1")["state"], "open")
        self.assertEqual(w.snapshot()["stock"], {"A": 0})
        self.assertEqual(w.expire(10**9), [])


if __name__ == "__main__":
    unittest.main()
