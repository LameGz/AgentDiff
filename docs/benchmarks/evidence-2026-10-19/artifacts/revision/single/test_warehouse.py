"""Executable unittest suite for the warehouse package.

Run with either::

    python test_warehouse.py
    python -m unittest -v test_warehouse

All databases are created inside temporary directories; nothing is
written into the workspace.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from warehouse import Inventory  # noqa: E402


class WarehouseBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = str(self.tmp / "db.sqlite")

    def cli(self, *args):
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run(
            [sys.executable, "-m", "warehouse", *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            env=env,
        )


class ImportTests(WarehouseBase):
    def test_import_creates_no_files(self):
        before = sorted(p.name for p in REPO_ROOT.iterdir())
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run(
            [sys.executable, "-c", "import warehouse"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        after = sorted(p.name for p in REPO_ROOT.iterdir())
        self.assertEqual(before, after)
        self.assertFalse(list(REPO_ROOT.glob("**/*.sqlite*")))

    def test_workspace_has_no_database_after_tests(self):
        # A fresh DB is created only at the explicitly given path.
        Inventory(self.db).snapshot()
        self.assertTrue(os.path.exists(self.db))
        self.assertFalse(list(REPO_ROOT.glob("**/*.sqlite*")))


class ValidationTests(WarehouseBase):
    def setUp(self):
        super().setUp()
        self.inv = Inventory(self.db)

    def test_bad_ids(self):
        cases = [
            (5, "sku"), (None, "sku"), (b"s", "sku"), (True, "sku"),
        ]
        for value, name in cases:
            with self.subTest(value=value):
                with self.assertRaises(TypeError):
                    self.inv.restock(value, 1, "op")
                with self.assertRaises(TypeError):
                    self.inv.place(value, {"a": 1})
                with self.assertRaises(TypeError):
                    self.inv.cancel(value)
                with self.assertRaises(TypeError):
                    self.inv.fulfill(value)
                with self.assertRaises(TypeError):
                    self.inv.get_order(value)
        for value in ("", ""):
            with self.assertRaises(ValueError):
                self.inv.restock(value, 1, "op")
            with self.assertRaises(ValueError):
                self.inv.place(value, {"a": 1})
            with self.assertRaises(ValueError):
                self.inv.cancel(value)
            with self.assertRaises(ValueError):
                self.inv.fulfill(value)
            with self.assertRaises(ValueError):
                self.inv.get_order(value)

    def test_bad_qty(self):
        for bad in (True, False, 2.0, "3", None, 0, -1, -100):
            with self.subTest(qty=bad):
                with self.assertRaises((TypeError, ValueError)):
                    self.inv.restock("sku", bad, "op")

    def test_bad_items(self):
        for bad in (None, [], [("a", 1)], "a=1", 42, {}):
            with self.subTest(items=bad):
                with self.assertRaises((TypeError, ValueError)):
                    self.inv.place("o", bad)

    def test_bad_items_members(self):
        bad_items = [
            {"": 1},          # empty sku -> ValueError
            {5: 1},           # non-str sku -> TypeError
            {"a": True},      # bool qty -> TypeError
            {"a": 0},         # non-positive -> ValueError
            {"a": -2},        # non-positive -> ValueError
            {"a": "2"},       # non-int qty -> TypeError
            {"a": 1.5},       # non-int qty -> TypeError
        ]
        for items in bad_items:
            with self.subTest(items=items):
                with self.assertRaises((TypeError, ValueError)):
                    self.inv.place("o", items)

    def test_type_vs_value_split(self):
        with self.assertRaises(TypeError):
            self.inv.restock("a", "x", "op")
        with self.assertRaises(TypeError):
            self.inv.restock("a", True, "op")
        with self.assertRaises(ValueError):
            self.inv.restock("a", 0, "op")
        with self.assertRaises(ValueError):
            self.inv.restock("", 1, "op")
        with self.assertRaises(TypeError):
            self.inv.restock(None, 1, "op")

    def test_missing_order_keyerror(self):
        for call in (
            lambda: self.inv.get_order("nope"),
            lambda: self.inv.cancel("nope"),
            lambda: self.inv.fulfill("nope"),
        ):
            with self.assertRaises(KeyError):
                call()

    def test_bad_db_path(self):
        with self.assertRaises(TypeError):
            Inventory(12345)
        with self.assertRaises(ValueError):
            Inventory("")


class RestockTests(WarehouseBase):
    def setUp(self):
        super().setUp()
        self.inv = Inventory(self.db)

    def test_restock_accumulates(self):
        self.inv.restock("a", 5, "r1")
        self.inv.restock("a", 3, "r2")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 8})

    def test_restock_idempotent_same_op_id(self):
        self.inv.restock("a", 5, "op1")
        self.inv.restock("a", 5, "op1")
        self.inv.restock("a", 5, "op1")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_restock_idempotent_forever(self):
        # Even after the stock was fully consumed/cancelled, the replayed
        # op never adds anything again.
        self.inv.restock("a", 5, "op1")
        self.inv.place("o1", {"a": 5})
        self.inv.cancel("o1")
        self.inv.restock("a", 5, "op1")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_restock_same_op_id_different_content(self):
        self.inv.restock("a", 5, "op1")
        with self.assertRaises(ValueError):
            self.inv.restock("b", 5, "op1")
        with self.assertRaises(ValueError):
            self.inv.restock("a", 6, "op1")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_zero_stock_stays_visible(self):
        self.inv.restock("a", 2, "r")
        self.inv.place("o", {"a": 2})
        snap = self.inv.snapshot()
        self.assertIn("a", snap["stock"])
        self.assertEqual(snap["stock"]["a"], 0)

    def test_unicode_and_space_sku(self):
        self.inv.restock("中文", 5, "r")
        self.inv.restock(" leading", 2, "r2")
        snap = self.inv.snapshot()["stock"]
        self.assertEqual(snap["中文"], 5)
        self.assertEqual(snap[" leading"], 2)


class PlaceTests(WarehouseBase):
    def setUp(self):
        super().setUp()
        self.inv = Inventory(self.db)
        self.inv.restock("a", 10, "ra")
        self.inv.restock("b", 3, "rb")

    def test_place_creates_open_order(self):
        self.inv.place("o1", {"a": 4, "b": 1})
        self.assertEqual(
            self.inv.get_order("o1"),
            {"state": "open", "items": {"a": 4, "b": 1}},
        )
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"], {"a": 6, "b": 2})

    def test_place_insufficient_atomic_rollback(self):
        with self.assertRaises(ValueError):
            self.inv.place("o1", {"a": 4, "b": 4})  # b short
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"], {"a": 10, "b": 3})
        self.assertEqual(snap["orders"], {})
        with self.assertRaises(KeyError):
            self.inv.get_order("o1")

    def test_place_unseen_sku_is_stock_zero(self):
        with self.assertRaises(ValueError):
            self.inv.place("o1", {"ghost": 1})
        self.assertEqual(self.inv.snapshot()["stock"].get("ghost", 0), 0)
        self.assertNotIn("ghost", self.inv.snapshot()["stock"])

    def test_place_idempotent_ignores_dict_order(self):
        self.inv.place("o1", {"a": 1, "b": 2})
        self.inv.place("o1", {"b": 2, "a": 1})
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"], {"a": 9, "b": 1})
        self.assertEqual(len(snap["orders"]), 1)

    def test_place_replay_after_cancel_does_not_deduct(self):
        self.inv.place("o1", {"a": 2})
        self.inv.cancel("o1")          # stock back to 10/3
        self.inv.place("o1", {"a": 2})  # idempotent replay
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"]["a"], 10)
        self.assertEqual(snap["orders"]["o1"]["state"], "cancelled")

    def test_place_replay_after_fulfill_does_not_deduct(self):
        self.inv.place("o1", {"a": 2})
        self.inv.fulfill("o1")
        self.inv.place("o1", {"a": 2})
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 8)

    def test_place_same_order_id_different_items(self):
        self.inv.place("o1", {"a": 1})
        with self.assertRaises(ValueError):
            self.inv.place("o1", {"a": 2})
        with self.assertRaises(ValueError):
            self.inv.place("o1", {"a": 1, "b": 1})
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 9)

    def test_place_zero_remaining_then_restock(self):
        self.inv.place("o1", {"b": 3})
        with self.assertRaises(ValueError):
            self.inv.place("o2", {"b": 1})
        self.inv.restock("b", 1, "rb2")
        self.inv.place("o2", {"b": 1})
        self.assertEqual(self.inv.snapshot()["stock"]["b"], 0)


class LifecycleTests(WarehouseBase):
    def setUp(self):
        super().setUp()
        self.inv = Inventory(self.db)
        self.inv.restock("a", 10, "ra")
        self.inv.place("o1", {"a": 4})

    def test_cancel_returns_stock(self):
        self.inv.cancel("o1")
        self.assertEqual(
            self.inv.get_order("o1"),
            {"state": "cancelled", "items": {"a": 4}},
        )
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 10)

    def test_cancel_idempotent(self):
        self.inv.cancel("o1")
        self.inv.cancel("o1")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 10)
        self.assertEqual(self.inv.get_order("o1")["state"], "cancelled")

    def test_cancel_after_fulfill_illegal(self):
        self.inv.fulfill("o1")
        with self.assertRaises(ValueError):
            self.inv.cancel("o1")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 6)

    def test_fulfill_keeps_stock_reserved(self):
        self.inv.fulfill("o1")
        self.assertEqual(
            self.inv.get_order("o1"),
            {"state": "fulfilled", "items": {"a": 4}},
        )
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 6)

    def test_fulfill_idempotent(self):
        self.inv.fulfill("o1")
        self.inv.fulfill("o1")
        self.assertEqual(self.inv.get_order("o1")["state"], "fulfilled")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 6)

    def test_fulfill_after_cancel_illegal(self):
        self.inv.cancel("o1")
        with self.assertRaises(ValueError):
            self.inv.fulfill("o1")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 10)

    def test_get_order_states_and_shape(self):
        self.assertEqual(self.inv.get_order("o1")["state"], "open")
        self.inv.cancel("o1")
        self.assertEqual(self.inv.get_order("o1")["state"], "cancelled")


class SnapshotTests(WarehouseBase):
    def setUp(self):
        super().setUp()
        self.inv = Inventory(self.db)

    def test_snapshot_exact_keys(self):
        snap = self.inv.snapshot()
        self.assertEqual(set(snap), {"stock", "orders"})
        self.assertEqual(snap, {"stock": {}, "orders": {}})

    def test_snapshot_result_is_isolated(self):
        self.inv.restock("a", 5, "r")
        self.inv.place("o1", {"a": 2})
        first = self.inv.snapshot()
        first["stock"]["a"] = 999
        first["stock"]["zzz"] = 1
        first["orders"]["o1"]["items"]["a"] = 999
        first["orders"]["new"] = {"state": "open", "items": {}}
        first["orders"]["o1"]["state"] = "fulfilled"
        second = self.inv.snapshot()
        self.assertEqual(second["stock"], {"a": 3})
        self.assertEqual(
            second["orders"]["o1"],
            {"state": "open", "items": {"a": 2}},
        )

    def test_get_order_result_is_isolated(self):
        self.inv.restock("a", 5, "r")
        self.inv.place("o1", {"a": 2})
        order = self.inv.get_order("o1")
        order["items"]["a"] = 777
        order["state"] = "cancelled"
        self.assertEqual(
            self.inv.get_order("o1"),
            {"state": "open", "items": {"a": 2}},
        )

    def test_snapshot_lists_all_states(self):
        self.inv.restock("a", 9, "r")
        self.inv.place("o1", {"a": 1})
        self.inv.place("o2", {"a": 2})
        self.inv.place("o3", {"a": 3})
        self.inv.cancel("o1")
        self.inv.fulfill("o2")
        snap = self.inv.snapshot()
        # 9 - (1 + 2 + 3) reserved, +1 returned by cancelling o1
        self.assertEqual(snap["stock"], {"a": 4})
        self.assertEqual(snap["orders"]["o1"]["state"], "cancelled")
        self.assertEqual(snap["orders"]["o2"]["state"], "fulfilled")
        self.assertEqual(snap["orders"]["o3"]["state"], "open")


class PersistenceTests(WarehouseBase):
    def test_reopen_keeps_history(self):
        inv = Inventory(self.db)
        inv.restock("中文", 5, "r")
        inv.place("o", {"中文": 2})
        inv2 = Inventory(self.db)
        self.assertEqual(
            inv2.get_order("o"),
            {"state": "open", "items": {"中文": 2}},
        )
        inv2.cancel("o")
        self.assertEqual(Inventory(self.db).snapshot()["stock"]["中文"], 5)
        self.assertEqual(
            Inventory(self.db).get_order("o")["state"], "cancelled"
        )

    def test_idempotency_survives_reopen(self):
        inv = Inventory(self.db)
        inv.restock("a", 5, "op1")
        inv.place("o1", {"a": 2})
        inv2 = Inventory(self.db)
        inv2.restock("a", 5, "op1")     # replay, no double add
        inv2.place("o1", {"a": 2})      # replay, no double deduct
        self.assertEqual(inv2.snapshot()["stock"]["a"], 3)

    def test_multiple_instances_see_same_state(self):
        inv1 = Inventory(self.db)
        inv2 = Inventory(self.db)
        inv1.restock("a", 5, "r")
        self.assertEqual(inv2.snapshot()["stock"], {"a": 5})
        inv2.place("o1", {"a": 5})
        self.assertEqual(inv1.snapshot()["stock"], {"a": 0})


class ConcurrencyTests(WarehouseBase):
    def test_concurrent_place_never_oversells(self):
        inv = Inventory(self.db)
        inv.restock("sku", 100, "seed")
        threads_count = 8
        orders_per_thread = 5
        qty = 10
        barrier = threading.Barrier(threads_count)
        errors = []
        ok_counts = []
        rejected = []

        def worker(idx):
            try:
                local = Inventory(self.db)
                barrier.wait()
                ok = 0
                for n in range(orders_per_thread):
                    oid = "t%d-o%d" % (idx, n)
                    try:
                        local.place(oid, {"sku": qty})
                        ok += 1
                    except ValueError:
                        rejected.append(oid)
                ok_counts.append(ok)
            except BaseException as exc:  # pragma: no cover - failure path
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(i,))
            for i in range(threads_count)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        self.assertFalse(errors)
        self.assertEqual(sum(ok_counts) + len(rejected),
                         threads_count * orders_per_thread)
        self.assertEqual(sum(ok_counts), 10)  # exactly the available stock
        snap = Inventory(self.db).snapshot()
        self.assertEqual(snap["stock"]["sku"], 0)
        placed = sum(
            o["items"]["sku"]
            for o in snap["orders"].values()
            if o["state"] == "open"
        )
        self.assertEqual(placed, 100)

    def test_concurrent_restock_distinct_ops(self):
        inv = Inventory(self.db)
        n = 6
        per = 5
        barrier = threading.Barrier(n)

        def worker(idx):
            local = Inventory(self.db)
            barrier.wait()
            local.restock("s", per, "op-%d" % idx)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        self.assertEqual(Inventory(self.db).snapshot()["stock"], {"s": n * per})


class CliTests(WarehouseBase):
    def test_snapshot_command(self):
        inv = Inventory(self.db)
        inv.restock("中文", 5, "r")
        inv.place("o1", {"中文": 2})
        proc = self.cli(self.db, "snapshot")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(proc.stdout.splitlines()), 1)
        self.assertEqual(json.loads(proc.stdout), inv.snapshot())

    def test_snapshot_command_fresh_db(self):
        fresh = str(self.tmp / "fresh.sqlite")
        proc = self.cli(fresh, "snapshot")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            json.loads(proc.stdout), {"stock": {}, "orders": {}}
        )

    def test_unknown_command_fails(self):
        proc = self.cli(self.db, "frobnicate")
        self.assertNotEqual(proc.returncode, 0)
        self.assertTrue(proc.stderr.strip())
        self.assertEqual(proc.stdout, "")

    def test_missing_args_fail(self):
        for args in ([], [self.db], [self.db, "snapshot", "extra"]):
            with self.subTest(args=args):
                proc = self.cli(*args)
                self.assertNotEqual(proc.returncode, 0)
                self.assertTrue(proc.stderr.strip())

    def test_bad_db_path_fails(self):
        proc = self.cli(
            str(self.tmp / "missing-dir" / "db.sqlite"), "snapshot"
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertTrue(proc.stderr.strip())


class ReservationValidationTests(WarehouseBase):
    def setUp(self):
        super().setUp()
        self.inv = Inventory(self.db)

    def test_bad_reservation_id(self):
        for bad in (5, None, b"r", True):
            with self.subTest(value=bad):
                with self.assertRaises(TypeError):
                    self.inv.reserve(bad, {"a": 1}, 10)
                with self.assertRaises(TypeError):
                    self.inv.get_reservation(bad)
                with self.assertRaises(TypeError):
                    self.inv.commit(bad, "o", 10)
        with self.assertRaises(ValueError):
            self.inv.reserve("", {"a": 1}, 10)
        with self.assertRaises(ValueError):
            self.inv.get_reservation("")
        with self.assertRaises(ValueError):
            self.inv.commit("r", "", 10)

    def test_bad_timestamp_types(self):
        for bad in (True, False, "10", None, [10], (10,)):
            with self.subTest(value=bad):
                with self.assertRaises(TypeError):
                    self.inv.reserve("r", {"a": 1}, bad)
                with self.assertRaises(TypeError):
                    self.inv.commit("r", "o", bad)
                with self.assertRaises(TypeError):
                    self.inv.expire(bad)

    def test_non_finite_timestamps(self):
        for bad in (float("inf"), float("-inf"), float("nan")):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    self.inv.reserve("r", {"a": 1}, bad)
                with self.assertRaises(ValueError):
                    self.inv.commit("r", "o", bad)
                with self.assertRaises(ValueError):
                    self.inv.expire(bad)

    def test_bad_items_reuse_place_rules(self):
        for bad in (None, [], "a=1", 42, {}):
            with self.subTest(items=bad):
                with self.assertRaises((TypeError, ValueError)):
                    self.inv.reserve("r", bad, 10)
        for bad in ({5: 1}, {"a": True}, {"a": 0}, {"a": -1}, {"a": "x"}):
            with self.subTest(items=bad):
                with self.assertRaises((TypeError, ValueError)):
                    self.inv.reserve("r", bad, 10)


class ReserveTests(WarehouseBase):
    def setUp(self):
        super().setUp()
        self.inv = Inventory(self.db)
        self.inv.restock("a", 10, "ra")
        self.inv.restock("b", 3, "rb")

    def test_reserve_deducts_stock_creates_held(self):
        self.inv.reserve("r1", {"a": 4}, 100.5)
        self.assertEqual(
            self.inv.get_reservation("r1"),
            {
                "state": "held",
                "items": {"a": 4},
                "expires_at": 100.5,
                "order_id": None,
            },
        )
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 6, "b": 3})

    def test_reserve_insufficient_is_atomic(self):
        with self.assertRaises(ValueError):
            self.inv.reserve("r1", {"a": 4, "b": 99}, 10)
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 10, "b": 3})
        with self.assertRaises(KeyError):
            self.inv.get_reservation("r1")

    def test_reserve_unseen_sku_is_stock_zero(self):
        with self.assertRaises(ValueError):
            self.inv.reserve("r1", {"ghost": 1}, 10)

    def test_reserve_idempotent_numeric_equal_expires_at(self):
        self.inv.reserve("r1", {"a": 2}, 10)
        self.inv.reserve("r1", {"a": 2}, 10.0)  # numerically equal
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 8)
        expires_at = self.inv.get_reservation("r1")["expires_at"]
        self.assertIsInstance(expires_at, int)  # original value preserved
        self.assertEqual(expires_at, 10)

    def test_reserve_dict_order_irrelevant(self):
        self.inv.reserve("r1", {"a": 1, "b": 2}, 10)
        self.inv.reserve("r1", {"b": 2, "a": 1}, 10)
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 9, "b": 1})

    def test_reserve_replay_after_expire_is_noop(self):
        self.inv.reserve("r1", {"a": 2}, 10)
        self.assertEqual(self.inv.expire(10), ["r1"])
        self.inv.reserve("r1", {"a": 2}, 10)  # replay, no deduction
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 10)
        self.assertEqual(
            self.inv.get_reservation("r1")["state"], "expired"
        )

    def test_reserve_replay_after_commit_is_noop(self):
        self.inv.reserve("r1", {"a": 2}, 10)
        self.inv.commit("r1", "o1", 5)
        self.inv.reserve("r1", {"a": 2}, 10)  # replay, no deduction
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 8)

    def test_reserve_conflicting_content(self):
        self.inv.reserve("r1", {"a": 2}, 10)
        with self.assertRaises(ValueError):
            self.inv.reserve("r1", {"a": 3}, 10)
        with self.assertRaises(ValueError):
            self.inv.reserve("r1", {"a": 2}, 11)
        with self.assertRaises(ValueError):
            self.inv.reserve("r1", {"a": 2, "b": 1}, 10)
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 8, "b": 3})

    def test_get_reservation_missing_keyerror(self):
        with self.assertRaises(KeyError):
            self.inv.get_reservation("nope")

    def test_get_reservation_result_is_isolated(self):
        self.inv.reserve("r1", {"a": 2}, 10)
        res = self.inv.get_reservation("r1")
        res["items"]["a"] = 999
        res["state"] = "committed"
        res["order_id"] = "hacked"
        self.assertEqual(
            self.inv.get_reservation("r1"),
            {
                "state": "held",
                "items": {"a": 2},
                "expires_at": 10,
                "order_id": None,
            },
        )

    def test_snapshot_shape_unchanged_by_reservations(self):
        self.inv.reserve("r1", {"a": 1}, 5)
        snap = self.inv.snapshot()
        self.assertEqual(set(snap), {"stock", "orders"})
        self.assertEqual(snap["stock"], {"a": 9, "b": 3})
        self.assertEqual(snap["orders"], {})

    def test_extreme_finite_timestamps(self):
        big = 10 ** 30
        self.inv.reserve("r1", {"a": 1}, big)
        self.assertEqual(self.inv.get_reservation("r1")["expires_at"], big)
        self.assertEqual(self.inv.expire(big - 1), [])
        self.assertEqual(self.inv.get_reservation("r1")["state"], "held")
        self.assertEqual(self.inv.expire(big), ["r1"])

    def test_zero_timestamp_numeric_idempotency(self):
        self.inv.reserve("r1", {"a": 1}, 0)
        self.inv.reserve("r1", {"a": 1}, 0.0)
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 9)
        self.assertEqual(self.inv.get_reservation("r1")["expires_at"], 0)


class CommitTests(WarehouseBase):
    def setUp(self):
        super().setUp()
        self.inv = Inventory(self.db)
        self.inv.restock("a", 10, "ra")
        self.inv.reserve("r1", {"a": 4}, 100)

    def test_commit_creates_open_order_without_new_deduction(self):
        self.inv.commit("r1", "o1", 50)
        self.assertEqual(
            self.inv.get_order("o1"),
            {"state": "open", "items": {"a": 4}},
        )
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 6)
        self.assertEqual(
            self.inv.get_reservation("r1"),
            {
                "state": "committed",
                "items": {"a": 4},
                "expires_at": 100,
                "order_id": "o1",
            },
        )

    def test_commit_idempotent_same_order_id(self):
        self.inv.commit("r1", "o1", 50)
        self.inv.commit("r1", "o1", 50)
        # idempotent even once now >= expires_at
        self.inv.commit("r1", "o1", 10_000)
        self.assertEqual(len(self.inv.snapshot()["orders"]), 1)
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 6)

    def test_commit_different_order_id_valueerror(self):
        self.inv.commit("r1", "o1", 50)
        with self.assertRaises(ValueError):
            self.inv.commit("r1", "o2", 50)
        with self.assertRaises(KeyError):
            self.inv.get_order("o2")
        self.assertEqual(self.inv.get_reservation("r1")["order_id"], "o1")

    def test_commit_expired_reservation_valueerror(self):
        self.inv.expire(100)
        with self.assertRaises(ValueError):
            self.inv.commit("r1", "o1", 50)
        with self.assertRaises(KeyError):
            self.inv.get_order("o1")

    def test_commit_boundary_now_equal_expires_at(self):
        with self.assertRaises(ValueError):
            self.inv.commit("r1", "o1", 100)
        with self.assertRaises(ValueError):
            self.inv.commit("r1", "o1", 101)
        self.assertEqual(
            self.inv.get_reservation("r1")["state"], "held"
        )
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 6)
        with self.assertRaises(KeyError):
            self.inv.get_order("o1")

    def test_commit_target_order_occupied_keeps_held(self):
        self.inv.restock("a", 2, "ra2")
        self.inv.place("o1", {"a": 2})
        with self.assertRaises(ValueError):
            self.inv.commit("r1", "o1", 50)
        self.assertEqual(
            self.inv.get_reservation("r1")["state"], "held"
        )
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 6)

    def test_commit_target_order_occupied_same_items_keeps_original(self):
        # Identical items must not let the commit overwrite the order.
        self.inv.reserve("r2", {"a": 2}, 100)
        self.inv.place("o2", {"a": 2})
        with self.assertRaises(ValueError):
            self.inv.commit("r2", "o2", 50)
        self.assertEqual(
            self.inv.get_order("o2"),
            {"state": "open", "items": {"a": 2}},
        )
        self.assertEqual(self.inv.get_reservation("r2")["state"], "held")

    def test_commit_missing_reservation_keyerror(self):
        with self.assertRaises(KeyError):
            self.inv.commit("nope", "o1", 50)

    def test_committed_order_cancel_returns_stock(self):
        self.inv.commit("r1", "o1", 50)
        self.inv.cancel("o1")
        self.assertEqual(self.inv.get_order("o1")["state"], "cancelled")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 10)
        self.assertEqual(
            self.inv.get_reservation("r1")["state"], "committed"
        )

    def test_committed_order_fulfill_keeps_stock(self):
        self.inv.commit("r1", "o1", 50)
        self.inv.fulfill("o1")
        self.assertEqual(self.inv.get_order("o1")["state"], "fulfilled")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 6)

    def test_commit_float_vs_int_now_comparison(self):
        self.inv.reserve("r2", {"a": 1}, 10)
        self.inv.commit("r2", "o9", 9.5)  # 9.5 < 10
        self.assertEqual(self.inv.get_order("o9")["state"], "open")


class ExpireTests(WarehouseBase):
    def setUp(self):
        super().setUp()
        self.inv = Inventory(self.db)
        self.inv.restock("a", 20, "ra")

    def test_expire_sorted_ids_and_stock_return(self):
        self.inv.reserve("r-b", {"a": 2}, 10)
        self.inv.reserve("r-a", {"a": 3}, 5)
        self.inv.reserve("r-c", {"a": 4}, 15)
        self.inv.reserve("r-d", {"a": 1}, 100)
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 10)
        expired = self.inv.expire(10)  # boundary: 10 <= 10 expires
        self.assertEqual(expired, ["r-a", "r-b"])
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 15)
        self.assertEqual(
            self.inv.get_reservation("r-a")["state"], "expired"
        )
        self.assertEqual(
            self.inv.get_reservation("r-b")["state"], "expired"
        )
        self.assertEqual(
            self.inv.get_reservation("r-c")["state"], "held"
        )
        self.assertEqual(
            self.inv.get_reservation("r-d")["state"], "held"
        )

    def test_expire_repeat_returns_empty(self):
        self.inv.reserve("r1", {"a": 1}, 5)
        self.assertEqual(self.inv.expire(5), ["r1"])
        self.assertEqual(self.inv.expire(5), [])
        self.assertEqual(self.inv.expire(1_000), [])

    def test_expire_does_not_touch_committed(self):
        self.inv.reserve("r1", {"a": 4}, 100)
        self.inv.commit("r1", "o1", 50)
        self.assertEqual(self.inv.expire(1_000), [])
        self.assertEqual(
            self.inv.get_reservation("r1")["state"], "committed"
        )
        self.assertEqual(self.inv.get_order("o1")["state"], "open")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 16)

    def test_expire_keeps_cancelled_committed_stock_out(self):
        self.inv.reserve("r1", {"a": 4}, 100)
        self.inv.commit("r1", "o1", 50)
        self.inv.cancel("o1")  # stock back to 20
        self.inv.expire(1_000)
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 20)
        self.assertEqual(
            self.inv.get_reservation("r1")["state"], "committed"
        )

    def test_expired_reservation_cannot_recommit(self):
        self.inv.reserve("r1", {"a": 1}, 5)
        self.inv.expire(5)
        with self.assertRaises(ValueError):
            self.inv.commit("r1", "o1", 0)

    def test_expire_nothing_held(self):
        self.assertEqual(self.inv.expire(1_000), [])
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 20})


class ReservationPersistenceTests(WarehouseBase):
    def test_reservation_history_survives_reopen(self):
        inv = Inventory(self.db)
        inv.restock("a", 5, "r")
        inv.reserve("res1", {"a": 2}, 10)
        inv2 = Inventory(self.db)
        self.assertEqual(
            inv2.get_reservation("res1"),
            {
                "state": "held",
                "items": {"a": 2},
                "expires_at": 10,
                "order_id": None,
            },
        )
        inv2.expire(10)
        self.assertEqual(
            Inventory(self.db).get_reservation("res1")["state"], "expired"
        )
        self.assertEqual(Inventory(self.db).snapshot()["stock"]["a"], 5)

    def test_reserve_idempotency_survives_reopen(self):
        inv = Inventory(self.db)
        inv.restock("a", 5, "r")
        inv.reserve("res1", {"a": 2}, 10)
        Inventory(self.db).reserve("res1", {"a": 2}, 10)
        self.assertEqual(Inventory(self.db).snapshot()["stock"]["a"], 3)


class ReservationConcurrencyTests(WarehouseBase):
    def test_concurrent_reserve_never_oversells(self):
        inv = Inventory(self.db)
        inv.restock("sku", 100, "seed")
        threads_count = 8
        per_thread = 5
        qty = 10
        barrier = threading.Barrier(threads_count)
        errors = []
        ok_counts = []
        rejected = []

        def worker(idx):
            try:
                local = Inventory(self.db)
                barrier.wait()
                ok = 0
                for n in range(per_thread):
                    rid = "t%d-r%d" % (idx, n)
                    try:
                        local.reserve(rid, {"sku": qty}, 1_000)
                        ok += 1
                    except ValueError:
                        rejected.append(rid)
                ok_counts.append(ok)
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(i,))
            for i in range(threads_count)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        self.assertFalse(errors)
        self.assertEqual(sum(ok_counts) + len(rejected),
                         threads_count * per_thread)
        self.assertEqual(sum(ok_counts), 10)
        snap = Inventory(self.db).snapshot()
        self.assertEqual(snap["stock"]["sku"], 0)
        expired = Inventory(self.db).expire(1_000)
        self.assertEqual(len(expired), 10)
        self.assertEqual(expired, sorted(expired))
        self.assertEqual(
            Inventory(self.db).snapshot()["stock"]["sku"], 100
        )


class MigrationTests(WarehouseBase):
    def _build_legacy_db(self):
        import sqlite3

        conn = sqlite3.connect(self.db)
        conn.executescript(
            "CREATE TABLE stock ("
            "sku TEXT PRIMARY KEY, qty INTEGER NOT NULL);"
            "CREATE TABLE orders ("
            "order_id TEXT PRIMARY KEY, state TEXT NOT NULL);"
            "CREATE TABLE order_items ("
            "order_id TEXT NOT NULL, sku TEXT NOT NULL, qty INTEGER NOT NULL,"
            " PRIMARY KEY (order_id, sku));"
            "CREATE TABLE restock_ops ("
            "op_id TEXT PRIMARY KEY, sku TEXT NOT NULL, qty INTEGER NOT NULL);"
            "INSERT INTO stock (sku, qty) VALUES ('a', 5);"
            "INSERT INTO orders (order_id, state) VALUES ('old', 'fulfilled');"
            "INSERT INTO order_items (order_id, sku, qty)"
            " VALUES ('old', 'a', 2);"
            "INSERT INTO restock_ops (op_id, sku, qty)"
            " VALUES ('op1', 'a', 7);"
        )
        conn.commit()
        conn.close()

    def test_legacy_db_auto_migrates_preserving_history(self):
        self._build_legacy_db()
        inv = Inventory(self.db)
        snap = inv.snapshot()
        self.assertEqual(snap["stock"], {"a": 5})
        self.assertEqual(
            snap["orders"]["old"],
            {"state": "fulfilled", "items": {"a": 2}},
        )
        # legacy idempotency record still suppresses a replayed restock
        inv.restock("a", 7, "op1")
        self.assertEqual(inv.snapshot()["stock"]["a"], 5)
        # reservation API works on the migrated database
        inv.reserve("r1", {"a": 2}, 100)
        self.assertEqual(inv.snapshot()["stock"]["a"], 3)
        inv.commit("r1", "new-order", 50)
        self.assertEqual(
            inv.get_order("new-order"),
            {"state": "open", "items": {"a": 2}},
        )
        self.assertEqual(inv.snapshot()["stock"]["a"], 3)
        # and the legacy DB kept its pre-migration rows intact
        inv2 = Inventory(self.db)
        self.assertEqual(
            inv2.get_order("old")["state"], "fulfilled"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
