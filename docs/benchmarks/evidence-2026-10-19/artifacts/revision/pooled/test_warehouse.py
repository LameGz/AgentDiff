"""Unit tests for the cross-module SQLite inventory and order system.

Database files are always created inside an OS temporary directory, never
inside this workspace.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from warehouse import Inventory

WORKSPACE = Path(__file__).resolve().parent


class _TempDBCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.db = str(Path(self._td.name) / "db.sqlite")
        self._tracked = []

    def make(self):
        inv = Inventory(self.db)
        self._tracked.append(inv)
        self.addCleanup(inv.close)
        return inv


class RestockTests(_TempDBCase):
    def test_restock_increases_stock(self):
        w = self.make()
        w.restock("A", 5, "r1")
        self.assertEqual(w.snapshot()["stock"], {"A": 5})

    def test_restock_idempotent_same_op_id(self):
        w = self.make()
        w.restock("A", 5, "r1")
        w.restock("A", 5, "r1")
        w.restock("A", 5, "r1")
        self.assertEqual(w.snapshot()["stock"], {"A": 5})

    def test_restock_idempotent_even_after_other_operations(self):
        w = self.make()
        w.restock("A", 5, "r1")
        w.place("o1", {"A": 2})
        w.restock("A", 5, "r1")
        self.assertEqual(w.snapshot()["stock"], {"A": 3})

    def test_restock_same_op_id_different_content(self):
        w = self.make()
        w.restock("A", 5, "r1")
        with self.assertRaises(ValueError):
            w.restock("A", 6, "r1")
        with self.assertRaises(ValueError):
            w.restock("B", 5, "r1")
        self.assertEqual(w.snapshot()["stock"], {"A": 5})

    def test_restock_rejected_values(self):
        w = self.make()
        for bad_sku in (1, None, True):
            with self.assertRaises(TypeError):
                w.restock(bad_sku, 5, "r1")
        with self.assertRaises(ValueError):
            w.restock("", 5, "r1")
        for bad_qty in ("5", 5.0, True, False, None):
            with self.assertRaises(TypeError):
                w.restock("A", bad_qty, "r1")
        for bad_qty in (0, -1):
            with self.assertRaises(ValueError):
                w.restock("A", bad_qty, "r1")
        for bad_op in (1, None):
            with self.assertRaises(TypeError):
                w.restock("A", 5, bad_op)
        with self.assertRaises(ValueError):
            w.restock("A", 5, "")
        self.assertEqual(w.snapshot(), {"stock": {}, "orders": {}})


class PlaceTests(_TempDBCase):
    def setUp(self):
        super().setUp()
        self.w = self.make()
        self.w.restock("A", 5, "r1")
        self.w.restock("B", 5, "r2")

    def test_place_deducts_all_skus_atomically(self):
        self.w.place("o1", {"A": 2, "B": 3})
        self.assertEqual(self.w.snapshot()["stock"], {"A": 3, "B": 2})
        self.assertEqual(
            self.w.get_order("o1"), {"state": "open", "items": {"A": 2, "B": 3}},
        )

    def test_insufficient_stock_fails_atomically(self):
        before = self.w.snapshot()
        with self.assertRaises(ValueError):
            self.w.place("o1", {"A": 3, "C": 1})  # C unseen -> stock 0
        self.assertEqual(self.w.snapshot(), before)
        with self.assertRaises(ValueError):
            self.w.place("o1", {"A": 6})
        self.assertEqual(self.w.snapshot(), before)

    def test_place_idempotent_same_items_any_dict_order_any_state(self):
        self.w.place("o1", {"A": 2, "B": 1})
        self.w.cancel("o1")
        result = self.w.place("o1", {"B": 1, "A": 2})
        self.assertEqual(result, {"state": "cancelled", "items": {"A": 2, "B": 1}})
        self.assertEqual(self.w.snapshot()["stock"], {"A": 5, "B": 5})

    def test_place_same_id_different_items(self):
        self.w.place("o1", {"A": 2})
        with self.assertRaises(ValueError):
            self.w.place("o1", {"B": 2})
        with self.assertRaises(ValueError):
            self.w.place("o1", {"A": 1})
        self.assertEqual(self.w.snapshot()["stock"], {"A": 3, "B": 5})

    def test_place_validation(self):
        for bad_id in (1, None):
            with self.assertRaises(TypeError):
                self.w.place(bad_id, {"A": 1})
        with self.assertRaises(ValueError):
            self.w.place("", {"A": 1})
        for bad_items in ([("A", 1)], {}, None, "items"):
            with self.assertRaises((TypeError, ValueError)):
                self.w.place("o1", bad_items)
        for bad_qty in ("1", True, 1.0, None):
            with self.assertRaises(TypeError):
                self.w.place("o1", {"A": bad_qty})
        for bad_qty in (0, -2):
            with self.assertRaises(ValueError):
                self.w.place("o1", {"A": bad_qty})
        with self.assertRaises(TypeError):
            self.w.place("o1", {1: 1})
        with self.assertRaises(ValueError):
            self.w.place("o1", {"": 1})
        self.assertEqual(self.w.snapshot()["orders"], {})
        self.assertEqual(self.w.snapshot()["stock"], {"A": 5, "B": 5})


class OrderStateTests(_TempDBCase):
    def setUp(self):
        super().setUp()
        self.w = self.make()
        self.w.restock("A", 10, "r1")

    def test_get_order(self):
        self.w.place("o1", {"A": 2})
        self.assertEqual(self.w.get_order("o1"), {"state": "open", "items": {"A": 2}})

    def test_get_order_missing(self):
        with self.assertRaises(KeyError):
            self.w.get_order("missing")

    def test_cancel_returns_stock_and_is_idempotent(self):
        self.w.place("o1", {"A": 4})
        result = self.w.cancel("o1")
        self.assertEqual(result, {"state": "cancelled", "items": {"A": 4}})
        self.assertEqual(self.w.snapshot()["stock"], {"A": 10})
        self.assertEqual(self.w.cancel("o1"), result)
        self.assertEqual(self.w.snapshot()["stock"], {"A": 10})

    def test_cancel_missing(self):
        with self.assertRaises(KeyError):
            self.w.cancel("missing")

    def test_cancel_fulfilled_forbidden(self):
        self.w.place("o1", {"A": 2})
        self.w.fulfill("o1")
        with self.assertRaises(ValueError):
            self.w.cancel("o1")

    def test_fulfill_keeps_stock_and_is_idempotent(self):
        self.w.place("o1", {"A": 3})
        self.assertEqual(
            self.w.fulfill("o1"), {"state": "fulfilled", "items": {"A": 3}},
        )
        self.assertEqual(self.w.snapshot()["stock"], {"A": 7})
        self.assertEqual(
            self.w.fulfill("o1"), {"state": "fulfilled", "items": {"A": 3}},
        )
        self.assertEqual(self.w.snapshot()["stock"], {"A": 7})

    def test_fulfill_missing(self):
        with self.assertRaises(KeyError):
            self.w.fulfill("missing")

    def test_fulfill_cancelled_forbidden(self):
        self.w.place("o1", {"A": 2})
        self.w.cancel("o1")
        with self.assertRaises(ValueError):
            self.w.fulfill("o1")


class SnapshotTests(_TempDBCase):
    def test_snapshot_exact_shape_and_retains_zero_stock(self):
        w = self.make()
        w.restock("A", 2, "r1")
        w.place("o1", {"A": 2})
        w.fulfill("o1")
        self.assertEqual(
            w.snapshot(),
            {"stock": {"A": 0}, "orders": {"o1": {"state": "fulfilled",
                                                  "items": {"A": 2}}}},
        )

    def test_snapshot_returns_isolated_copies(self):
        w = self.make()
        w.restock("A", 5, "r1")
        w.place("o1", {"A": 1})
        snap = w.snapshot()
        snap["stock"]["A"] = 999
        snap["stock"]["B"] = 999
        snap["orders"]["o1"]["state"] = "cancelled"
        snap["orders"]["o1"]["items"]["A"] = 999
        snap["orders"]["new"] = {"state": "open", "items": {}}
        self.assertEqual(w.get_order("o1"), {"state": "open", "items": {"A": 1}})
        w.restock("B", 1, "r2")
        snap2 = w.snapshot()
        self.assertEqual(snap2["stock"], {"A": 4, "B": 1})
        self.assertEqual(snap2["orders"]["o1"], {"state": "open", "items": {"A": 1}})
        self.assertNotIn("new", snap2["orders"])

    def test_snapshot_exactly_two_keys(self):
        w = self.make()
        w.restock("A", 2, "r1")
        snap = w.snapshot()
        self.assertEqual(set(snap.keys()), {"stock", "orders"})
        self.assertEqual(snap["stock"], {"A": 2})
        self.assertEqual(snap["orders"], {})


class PersistenceTests(_TempDBCase):
    def test_history_survives_reopening(self):
        w = self.make()
        w.restock("A", 5, "r1")
        w.place("o1", {"A": 2})
        w2 = self.make()
        self.assertEqual(w2.get_order("o1"), {"state": "open", "items": {"A": 2}})
        self.assertEqual(w2.snapshot()["stock"], {"A": 3})
        w2.cancel("o1")
        w3 = self.make()
        self.assertEqual(w3.snapshot()["stock"], {"A": 5})

    def test_multi_instance_shared_db(self):
        w1 = self.make()
        w2 = self.make()
        w1.restock("A", 5, "r1")
        w2.restock("A", 5, "r2")
        self.assertEqual(w1.snapshot()["stock"], {"A": 10})
        w2.place("o1", {"A": 2})
        self.assertEqual(w1.get_order("o1"), {"state": "open", "items": {"A": 2}})


class ConcurrencyTests(_TempDBCase):
    def test_parallel_place_different_orders_no_oversell(self):
        w = self.make()
        w.restock("A", 100, "r1")
        results, errors = [], []

        def place(instance, name):
            try:
                instance.place(name, {"A": 10})
                results.append(name)
            except ValueError:
                errors.append(name)
            finally:
                instance.close()

        instances = [self.make() for _ in range(10)]
        threads = [
            threading.Thread(target=place, args=(instances[i], f"order-{i}"))
            for i in range(10)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(errors), 0)
        snap = w.snapshot()
        self.assertEqual(snap["stock"], {"A": 0})
        self.assertEqual(len(snap["orders"]), 10)

    def test_parallel_place_beyond_stock(self):
        w = self.make()
        w.restock("A", 50, "r1")
        results, errors = [], []

        def place(instance, name):
            try:
                instance.place(name, {"A": 10})
                results.append(name)
            except ValueError:
                errors.append(name)
            finally:
                instance.close()

        instances = [self.make() for _ in range(8)]
        threads = [
            threading.Thread(target=place, args=(instances[i], f"o{i}"))
            for i in range(8)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 5)
        self.assertEqual(len(errors), 3)
        self.assertEqual(w.snapshot()["stock"], {"A": 0})
        self.assertEqual(len(w.snapshot()["orders"]), 5)

    def test_parallel_replay_same_restock_op(self):
        w = self.make()
        invs = [self.make() for _ in range(8)]
        failures = []

        def restock(i):
            try:
                invs[i].restock("A", 5, "same-op")
            except (ValueError, TypeError):
                failures.append(i)
            finally:
                invs[i].close()

        threads = [threading.Thread(target=restock, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(failures, [])
        self.assertEqual(w.snapshot()["stock"], {"A": 5})


def _no_bytecode_env() -> dict:
    return dict(os.environ, PYTHONDONTWRITEBYTECODE="1")


class ImportAndCliTests(_TempDBCase):
    def test_import_does_not_create_files_in_cwd_or_workspace(self):
        code = "\n".join([
            "import os, sys, json",
            "import warehouse",
            "from warehouse import Inventory",
            "after_import = sorted(os.listdir('.'))",
            "from pathlib import Path",
            "db = Path('probe.db')",
            "Inventory(str(db.resolve()))",
            "after_inventory = sorted(os.listdir('.'))",
            "print(json.dumps({'after_import': after_import,"
            " 'after_inventory': after_inventory}))",
        ])
        env = dict(os.environ, PYTHONPATH=str(WORKSPACE),
                   PYTHONDONTWRITEBYTECODE="1")
        fresh = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, fresh, True)
        proc = subprocess.run(
            [sys.executable, "-c", code], cwd=fresh, env=env,
            capture_output=True, text=True, timeout=120, check=True,
        )
        info = json.loads(proc.stdout.strip())
        self.assertEqual(info["after_import"], [])
        self.assertEqual(info["after_inventory"], ["probe.db"])
        self.assertFalse(_has_pycache(WORKSPACE))
        self.assertFalse(_has_sqlite_files(WORKSPACE))

    def test_cli_snapshot_success(self):
        w = self.make()
        w.restock("S1", 3, "r1")
        w.place("O1", {"S1": 1})
        expected = w.snapshot()
        proc = subprocess.run(
            [sys.executable, "-m", "warehouse", self.db, "snapshot"],
            cwd=str(WORKSPACE), env=_no_bytecode_env(),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0]), expected)

    def test_cli_errors_go_to_stderr_nonzero(self):
        proc_bad = subprocess.run(
            [sys.executable, "-m", "warehouse", self.db, "nonsense"],
            cwd=str(WORKSPACE), env=_no_bytecode_env(),
            capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(proc_bad.returncode, 0)
        self.assertTrue(proc_bad.stderr.strip())
        self.assertFalse(proc_bad.stdout.strip())
        proc_none = subprocess.run(
            [sys.executable, "-m", "warehouse"],
            cwd=str(WORKSPACE), env=_no_bytecode_env(),
            capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(proc_none.returncode, 0)
        self.assertTrue(proc_none.stderr.strip())
        self.assertFalse(proc_none.stdout.strip())


def _has_pycache(root: Path) -> bool:
    return any(p.name == "__pycache__" for p in root.rglob("*"))


def _has_sqlite_files(root: Path) -> bool:
    return any(
        p.is_file() and p.suffix in {".sqlite", ".db", ".sqlite3"}
        or p.is_file()
        and (p.name.endswith("-wal") or p.name.endswith("-shm"))
        for p in root.rglob("*")
        if "__pycache__" not in p.parts
    )


if __name__ == "__main__":
    unittest.main()
