"""Executable unittest suite for the warehouse package.

All databases live in temporary directories; nothing is written into the
workspace. Run from the workspace root:

    python -m unittest discover -s tests
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from warehouse import Inventory


def run_cli(*args):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(WORKSPACE_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", "-m", "warehouse"] + list(args),
        capture_output=True,
        text=True,
        env=env,
        cwd=str(WORKSPACE_ROOT),
        timeout=60,
    )


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmpdir = tmp.name
        self.db_path = str(Path(self.tmpdir) / "db.sqlite")

    def make(self):
        return Inventory(self.db_path)


class ConstructorTests(Base):
    def test_creates_db_only_on_construction(self):
        self.assertFalse(os.path.exists(self.db_path))
        Inventory(self.db_path)
        self.assertTrue(os.path.exists(self.db_path))

    def test_accepts_pathlike(self):
        Inventory(Path(self.db_path))
        self.assertTrue(os.path.exists(self.db_path))

    def test_rejects_missing_parent_dir(self):
        bad = str(Path(self.tmpdir) / "no-such-dir" / "db.sqlite")
        self.assertRaises(ValueError, Inventory, bad)

    def test_rejects_bad_path_types(self):
        self.assertRaises(TypeError, Inventory, 123)
        self.assertRaises(ValueError, Inventory, "")

    def test_import_creates_no_files(self):
        empty = Path(self.tmpdir) / "nest"
        empty.mkdir()
        env = os.environ.copy()
        env["PYTHONPATH"] = str(WORKSPACE_ROOT)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, "-B", "-c", "import warehouse"],
            capture_output=True,
            text=True,
            env=env,
            cwd=str(empty),
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(os.listdir(str(empty)), [])


class ValidationTests(Base):
    def setUp(self):
        super().setUp()
        self.inv = self.make()

    def assertSnapshotEmpty(self):
        self.assertEqual(self.inv.snapshot(), {"stock": {}, "orders": {}})

    def test_restock_type_errors(self):
        for sku in (1, None, b"x", 2.5, True, ["a"]):
            with self.subTest(sku=sku):
                self.assertRaises(TypeError, self.inv.restock, sku, 1, "op")
        for qty in (True, False, 1.0, "3", None, [2]):
            with self.subTest(qty=qty):
                self.assertRaises(TypeError, self.inv.restock, "a", qty, "op")
        for op_id in (1, None, b"x", 2.5):
            with self.subTest(op_id=op_id):
                self.assertRaises(TypeError, self.inv.restock, "a", 1, op_id)

    def test_restock_value_errors(self):
        self.assertRaises(ValueError, self.inv.restock, "", 1, "op")
        self.assertRaises(ValueError, self.inv.restock, "a", 1, "")
        for qty in (0, -1, -100):
            with self.subTest(qty=qty):
                self.assertRaises(ValueError, self.inv.restock, "a", qty, "op")

    def test_place_type_errors(self):
        for items in (None, [("a", 1)], "a", 5, {"a": 1}.keys()):
            with self.subTest(items=items):
                self.assertRaises(TypeError, self.inv.place, "o", items)
        self.assertRaises(TypeError, self.inv.place, "o", {1: 1})
        self.assertRaises(TypeError, self.inv.place, "o", {"a": True})
        self.assertRaises(TypeError, self.inv.place, "o", {"a": 1.5})
        self.assertRaises(TypeError, self.inv.place, "o", {"a": "2"})
        self.assertRaises(TypeError, self.inv.place, 1, {"a": 1})

    def test_place_value_errors(self):
        self.assertRaises(ValueError, self.inv.place, "o", {})
        self.assertRaises(ValueError, self.inv.place, "", {"a": 1})
        self.assertRaises(ValueError, self.inv.place, "o", {"": 1})
        self.assertRaises(ValueError, self.inv.place, "o", {"a": 0})
        self.assertRaises(ValueError, self.inv.place, "o", {"a": -2})

    def test_order_id_validation_on_all_methods(self):
        for method in ("get_order", "cancel", "fulfill"):
            with self.subTest(method=method):
                self.assertRaises(TypeError, getattr(self.inv, method), 7)
                self.assertRaises(ValueError, getattr(self.inv, method), "")

    def test_failed_calls_change_nothing(self):
        cases = [
            lambda: self.inv.restock(1, 1, "op"),
            lambda: self.inv.restock("", 1, "op"),
            lambda: self.inv.restock("a", True, "op"),
            lambda: self.inv.restock("a", 0, "op"),
            lambda: self.inv.place("o", {}),
            lambda: self.inv.place("o", "x"),
            lambda: self.inv.place("", {"a": 1}),
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertRaises((TypeError, ValueError), case)
        self.assertSnapshotEmpty()

    def test_ids_are_not_trimmed(self):
        self.inv.restock(" ", 2, " ")
        self.assertEqual(self.inv.snapshot(), {"stock": {" ": 2}, "orders": {}})


class RestockTests(Base):
    def setUp(self):
        super().setUp()
        self.inv = self.make()

    def test_accumulates_stock(self):
        self.inv.restock("a", 3, "r1")
        self.inv.restock("a", 4, "r2")
        self.inv.restock("b", 1, "r3")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 7, "b": 1})

    def test_same_op_id_same_content_is_idempotent(self):
        self.inv.restock("a", 5, "r1")
        self.inv.restock("a", 5, "r1")
        self.inv.restock("a", 5, "r1")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 5)

    def test_same_op_id_even_after_full_consumption(self):
        self.inv.restock("a", 5, "r1")
        self.inv.place("o", {"a": 5})
        self.inv.restock("a", 5, "r1")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 0)
        self.inv.restock("a", 2, "r2")
        self.assertEqual(self.inv.snapshot()["stock"]["a"], 2)

    def test_same_op_id_different_content_raises(self):
        self.inv.restock("a", 5, "r1")
        self.assertRaises(ValueError, self.inv.restock, "a", 6, "r1")
        self.assertRaises(ValueError, self.inv.restock, "b", 5, "r1")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_zero_stock_sku_retained_in_snapshot(self):
        self.inv.restock("a", 5, "r1")
        self.inv.place("o", {"a": 5})
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"], {"a": 0})
        self.assertEqual(snap["orders"], {"o": {"state": "open", "items": {"a": 5}}})


class PlaceTests(Base):
    def setUp(self):
        super().setUp()
        self.inv = self.make()

    def test_deducts_and_creates_open_order(self):
        self.inv.restock("a", 5, "r1")
        self.inv.place("o1", {"a": 2})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})
        self.assertEqual(
            self.inv.get_order("o1"), {"state": "open", "items": {"a": 2}}
        )

    def test_unseen_sku_treated_as_zero(self):
        self.inv.restock("a", 5, "r1")
        self.assertRaises(ValueError, self.inv.place, "o", {"c": 1})
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"], {"a": 5})
        self.assertEqual(snap["orders"], {})

    def test_insufficient_stock_is_atomic(self):
        self.inv.restock("a", 5, "r1")
        self.inv.restock("b", 2, "r2")
        self.assertRaises(ValueError, self.inv.place, "o", {"a": 2, "b": 3})
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"], {"a": 5, "b": 2})
        self.assertEqual(snap["orders"], {})
        self.assertRaises(KeyError, self.inv.get_order, "o")

    def test_exact_stock_allowed(self):
        self.inv.restock("a", 3, "r1")
        self.inv.place("o", {"a": 3})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 0})
        self.assertEqual(self.inv.get_order("o")["state"], "open")

    def test_idempotent_ignoring_dict_order(self):
        self.inv.restock("a", 10, "r1")
        self.inv.restock("b", 10, "r2")
        self.inv.place("o", {"a": 1, "b": 2})
        self.inv.place("o", {"b": 2, "a": 1})
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"], {"a": 9, "b": 8})
        self.assertEqual(list(snap["orders"]), ["o"])

    def test_same_order_id_different_items_raises(self):
        self.inv.restock("a", 10, "r1")
        self.inv.place("o", {"a": 1})
        self.assertRaises(ValueError, self.inv.place, "o", {"a": 2})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 9})
        self.assertEqual(self.inv.get_order("o")["items"], {"a": 1})

    def test_idempotent_after_fulfill_no_second_deduction(self):
        self.inv.restock("a", 5, "r1")
        self.inv.place("o", {"a": 2})
        self.inv.fulfill("o")
        self.inv.place("o", {"a": 2})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})
        self.assertEqual(self.inv.get_order("o")["state"], "fulfilled")

    def test_idempotent_after_cancel_no_second_deduction(self):
        self.inv.restock("a", 5, "r1")
        self.inv.place("o", {"a": 2})
        self.inv.cancel("o")
        self.inv.place("o", {"a": 2})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})
        self.assertEqual(self.inv.get_order("o")["state"], "cancelled")

    def test_place_failure_does_not_consume(self):
        self.inv.restock("a", 1, "r1")
        self.assertRaises(ValueError, self.inv.place, "o1", {"a": 2})
        self.inv.restock("a", 1, "r2")
        self.inv.place("o1", {"a": 2})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 0})


class StateMachineTests(Base):
    def setUp(self):
        super().setUp()
        self.inv = self.make()
        self.inv.restock("a", 5, "r1")

    def test_cancel_returns_all_stock(self):
        self.inv.place("o", {"a": 3})
        self.inv.cancel("o")
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"], {"a": 5})
        self.assertEqual(snap["orders"]["o"]["state"], "cancelled")

    def test_repeated_cancel_is_idempotent(self):
        self.inv.place("o", {"a": 3})
        self.inv.cancel("o")
        self.inv.cancel("o")
        self.inv.cancel("o")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_cancel_after_fulfill_raises(self):
        self.inv.place("o", {"a": 3})
        self.inv.fulfill("o")
        self.assertRaises(ValueError, self.inv.cancel, "o")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 2})
        self.assertEqual(self.inv.get_order("o")["state"], "fulfilled")

    def test_fulfill_after_cancel_raises(self):
        self.inv.place("o", {"a": 3})
        self.inv.cancel("o")
        self.assertRaises(ValueError, self.inv.fulfill, "o")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})
        self.assertEqual(self.inv.get_order("o")["state"], "cancelled")

    def test_repeated_fulfill_is_idempotent(self):
        self.inv.place("o", {"a": 3})
        self.inv.fulfill("o")
        self.inv.fulfill("o")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 2})
        self.assertEqual(self.inv.get_order("o")["state"], "fulfilled")

    def test_unknown_order_raises_keyerror(self):
        for method in ("get_order", "cancel", "fulfill"):
            with self.subTest(method=method):
                self.assertRaises(KeyError, getattr(self.inv, method), "ghost")

    def test_get_order_shape(self):
        self.inv.place("o", {"a": 3})
        result = self.inv.get_order("o")
        self.assertEqual(set(result), {"state", "items"})
        self.assertEqual(result["state"], "open")
        self.assertEqual(result["items"], {"a": 3})


class SnapshotTests(Base):
    def setUp(self):
        super().setUp()
        self.inv = self.make()

    def test_empty_snapshot_shape(self):
        snap = self.inv.snapshot()
        self.assertEqual(set(snap), {"stock", "orders"})
        self.assertEqual(snap, {"stock": {}, "orders": {}})

    def test_snapshot_reflects_all_history(self):
        self.inv.restock("a", 5, "r1")
        self.inv.restock("b", 2, "r2")
        self.inv.place("o1", {"a": 2})
        self.inv.place("o2", {"b": 1})
        self.inv.cancel("o1")
        self.inv.fulfill("o2")
        snap = self.inv.snapshot()
        self.assertEqual(set(snap), {"stock", "orders"})
        self.assertEqual(snap["stock"], {"a": 5, "b": 1})
        self.assertEqual(
            snap["orders"],
            {
                "o1": {"state": "cancelled", "items": {"a": 2}},
                "o2": {"state": "fulfilled", "items": {"b": 1}},
            },
        )

    def test_snapshot_mutation_does_not_affect_storage(self):
        self.inv.restock("a", 5, "r1")
        self.inv.place("o", {"a": 2})
        before = self.inv.snapshot()
        mutated = self.inv.snapshot()
        mutated["stock"]["a"] = 999
        mutated["stock"]["zzz"] = 1
        del mutated["orders"]["o"]
        mutated["orders"]["new"] = {"state": "open", "items": {}}
        self.assertEqual(self.inv.snapshot(), before)

    def test_get_order_mutation_does_not_affect_storage(self):
        self.inv.restock("a", 5, "r1")
        self.inv.place("o", {"a": 2})
        result = self.inv.get_order("o")
        result["state"] = "cancelled"
        result["items"]["a"] = 999
        result["items"]["bogus"] = 1
        self.assertEqual(
            self.inv.get_order("o"), {"state": "open", "items": {"a": 2}}
        )


class PersistenceTests(Base):
    def test_history_survives_rebuild(self):
        self.inv = self.make()
        self.inv.restock("中文", 5, "r1")
        self.inv.place("o1", {"中文": 2})
        self.inv.cancel("o1")
        rebuilt = Inventory(self.db_path)
        self.assertEqual(
            rebuilt.snapshot(),
            {"stock": {"中文": 5}, "orders": {"o1": {"state": "cancelled", "items": {"中文": 2}}}},
        )
        self.assertEqual(rebuilt.get_order("o1")["state"], "cancelled")

    def test_multiple_instances_share_one_db(self):
        first = self.make()
        second = Inventory(self.db_path)
        first.restock("a", 4, "r1")
        second.place("o", {"a": 3})
        self.assertEqual(first.snapshot()["stock"], {"a": 1})
        first.cancel("o")
        self.assertEqual(second.snapshot()["stock"], {"a": 4})


class ConcurrencyTests(Base):
    def test_concurrent_place_never_oversells(self):
        inv = self.make()
        inv.restock("s", 15, "seed")
        workers = 10
        barrier = threading.Barrier(workers, timeout=30)

        def worker(i):
            local = Inventory(self.db_path)
            barrier.wait()
            try:
                local.place("o%d" % i, {"s": 3})
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(worker, range(workers)))

        self.assertEqual(results.count(True), 5)
        self.assertEqual(results.count(False), 5)
        snap = Inventory(self.db_path).snapshot()
        self.assertEqual(snap["stock"]["s"], 0)
        self.assertEqual(len(snap["orders"]), 5)
        for order in snap["orders"].values():
            self.assertEqual(order, {"state": "open", "items": {"s": 3}})

    def test_concurrent_mixed_operations_keep_stock_consistent(self):
        inv = self.make()
        inv.restock("a", 40, "seed")
        workers = 8
        barrier = threading.Barrier(workers, timeout=30)

        def worker(i):
            local = Inventory(self.db_path)
            barrier.wait()
            if i % 2 == 0:
                local.place("p%d" % i, {"a": 4})
            else:
                local.restock("a", 1, "add%d" % i)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(worker, range(workers)))

        snap = Inventory(self.db_path).snapshot()
        placed = [oid for oid, o in snap["orders"].items() if o["state"] == "open"]
        self.assertEqual(len(placed), 4)
        self.assertEqual(snap["stock"]["a"], 40 - 16 + 4)


class CliTests(Base):
    def test_snapshot_prints_single_line_json_exit_zero(self):
        inv = self.make()
        inv.restock("中文", 5, "r1")
        inv.place("o1", {"中文": 2})
        expected = inv.snapshot()
        proc = run_cli(self.db_path, "snapshot")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.count("\n"), 1)
        self.assertTrue(proc.stdout.endswith("\n"))
        self.assertEqual(json.loads(proc.stdout), expected)

    def test_snapshot_on_fresh_db(self):
        proc = run_cli(self.db_path, "snapshot")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"stock": {}, "orders": {}})

    def test_usage_errors_exit_two(self):
        cases = [
            (),
            (self.db_path,),
            (self.db_path, "bogus"),
            (self.db_path, "snapshot", "extra"),
        ]
        for args in cases:
            with self.subTest(args=args):
                proc = run_cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")
                self.assertTrue(proc.stderr.strip())

    def test_bad_db_path_exits_one_with_stderr(self):
        bad = str(Path(self.tmpdir) / "missing-dir" / "db.sqlite")
        proc = run_cli(bad, "snapshot")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(proc.stderr.strip())


if __name__ == "__main__":
    unittest.main()
