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


if __name__ == "__main__":
    unittest.main(verbosity=2)
