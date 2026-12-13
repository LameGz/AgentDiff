"""Offline unittest suite for the warehouse package (stdlib only).

Run with:  python -m unittest test_warehouse -v
All databases are created inside temporary directories; nothing is ever
written into the workspace.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from warehouse import Inventory

ROOT = Path(__file__).resolve().parent


class WarehouseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = str(Path(self._tmp.name) / "db.sqlite")
        self.inv = Inventory(self.db)
        self.addCleanup(self.inv.close)

    # -- validation ----------------------------------------------------------

    def test_id_validation(self):
        for bad in (None, 1, 1.5, True, ["a"], b"a"):
            with self.assertRaises(TypeError):
                self.inv.restock(bad, 1, "op")
            with self.assertRaises(TypeError):
                self.inv.restock("a", 1, bad)
            with self.assertRaises(TypeError):
                self.inv.place(bad, {"a": 1})
            with self.assertRaises(TypeError):
                self.inv.get_order(bad)
            with self.assertRaises(TypeError):
                self.inv.cancel(bad)
            with self.assertRaises(TypeError):
                self.inv.fulfill(bad)
        for empty in ("",):
            with self.assertRaises(ValueError):
                self.inv.restock(empty, 1, "op")
            with self.assertRaises(ValueError):
                self.inv.restock("a", 1, empty)
            with self.assertRaises(ValueError):
                self.inv.place(empty, {"a": 1})
            with self.assertRaises(ValueError):
                self.inv.get_order(empty)
            with self.assertRaises(ValueError):
                self.inv.cancel(empty)
            with self.assertRaises(ValueError):
                self.inv.fulfill(empty)
        self.assertEqual(self.inv.snapshot(), {"stock": {}, "orders": {}})

    def test_qty_validation(self):
        for bad in (True, False, 1.0, "1", None, [1]):
            with self.assertRaises(TypeError):
                self.inv.restock("a", bad, "op")
        for bad in (0, -1, -100):
            with self.assertRaises(ValueError):
                self.inv.restock("a", bad, "op")
        with self.assertRaises(ValueError):
            self.inv.restock("a", 0, "op")

    def test_items_validation(self):
        for bad in (None, [], "a", 5, ("a", 1)):
            with self.assertRaises(TypeError):
                self.inv.place("o", bad)
        with self.assertRaises(ValueError):
            self.inv.place("o", {})
        with self.assertRaises(TypeError):
            self.inv.place("o", {1: 1})
        with self.assertRaises(ValueError):
            self.inv.place("o", {"": 1})
        with self.assertRaises(TypeError):
            self.inv.place("o", {"a": True})
        with self.assertRaises(TypeError):
            self.inv.place("o", {"a": "1"})
        with self.assertRaises(ValueError):
            self.inv.place("o", {"a": 0})
        with self.assertRaises(ValueError):
            self.inv.place("o", {"a": -2})
        self.assertEqual(self.inv.snapshot(), {"stock": {}, "orders": {}})

    # -- restock ---------------------------------------------------------------

    def test_restock_accumulates(self):
        self.inv.restock("a", 5, "r1")
        self.inv.restock("a", 3, "r2")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 8})

    def test_restock_idempotent_forever(self):
        self.inv.restock("a", 5, "op")
        self.inv.place("o", {"a": 5})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 0})
        self.inv.restock("a", 5, "op")
        self.inv.cancel("o")
        self.inv.restock("a", 5, "op")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})
        self.inv.restock("a", 5, "op")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_restock_same_op_different_content(self):
        self.inv.restock("a", 5, "op")
        with self.assertRaises(ValueError):
            self.inv.restock("a", 6, "op")
        with self.assertRaises(ValueError):
            self.inv.restock("b", 5, "op")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    # -- place -----------------------------------------------------------------

    def test_place_deducts_and_creates_open_order(self):
        self.inv.restock("a", 5, "r")
        self.inv.restock("b", 2, "r2")
        self.inv.place("o", {"a": 2, "b": 1})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3, "b": 1})
        self.assertEqual(
            self.inv.get_order("o"), {"state": "open", "items": {"a": 2, "b": 1}}
        )

    def test_place_insufficient_is_atomic(self):
        self.inv.restock("a", 5, "r")
        self.inv.restock("b", 1, "r2")
        before = self.inv.snapshot()
        with self.assertRaises(ValueError):
            self.inv.place("o", {"a": 2, "b": 2})
        self.assertEqual(self.inv.snapshot(), before)
        with self.assertRaises(KeyError):
            self.inv.get_order("o")

    def test_place_unseen_sku_is_zero_stock(self):
        with self.assertRaises(ValueError):
            self.inv.place("o", {"ghost": 1})
        self.assertEqual(self.inv.snapshot(), {"stock": {}, "orders": {}})

    def test_place_exact_stock_allowed(self):
        self.inv.restock("a", 3, "r")
        self.inv.place("o", {"a": 3})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 0})

    def test_place_idempotent_ignores_dict_order(self):
        self.inv.restock("a", 10, "r")
        self.inv.restock("b", 10, "r2")
        self.inv.place("o", {"a": 1, "b": 2})
        self.inv.place("o", {"b": 2, "a": 1})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 9, "b": 8})
        self.inv.cancel("o")
        self.inv.place("o", {"a": 1, "b": 2})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 10, "b": 10})
        self.assertEqual(self.inv.get_order("o")["state"], "cancelled")

    def test_place_same_order_different_items(self):
        self.inv.restock("a", 10, "r")
        self.inv.place("o", {"a": 1})
        before = self.inv.snapshot()
        with self.assertRaises(ValueError):
            self.inv.place("o", {"a": 2})
        with self.assertRaises(ValueError):
            self.inv.place("o", {"a": 1, "b": 1})
        self.assertEqual(self.inv.snapshot(), before)

    # -- cancel / fulfill --------------------------------------------------------

    def test_cancel_returns_stock_and_is_idempotent(self):
        self.inv.restock("a", 5, "r")
        self.inv.place("o", {"a": 2})
        self.inv.cancel("o")
        self.inv.cancel("o")
        self.assertEqual(self.inv.get_order("o")["state"], "cancelled")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_cancel_after_fulfill_illegal(self):
        self.inv.restock("a", 5, "r")
        self.inv.place("o", {"a": 2})
        self.inv.fulfill("o")
        with self.assertRaises(ValueError):
            self.inv.cancel("o")
        self.assertEqual(self.inv.get_order("o")["state"], "fulfilled")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})

    def test_fulfill_no_stock_back_and_idempotent(self):
        self.inv.restock("a", 5, "r")
        self.inv.place("o", {"a": 2})
        self.inv.fulfill("o")
        self.inv.fulfill("o")
        self.assertEqual(self.inv.get_order("o")["state"], "fulfilled")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})

    def test_fulfill_after_cancel_illegal(self):
        self.inv.restock("a", 5, "r")
        self.inv.place("o", {"a": 2})
        self.inv.cancel("o")
        with self.assertRaises(ValueError):
            self.inv.fulfill("o")
        self.assertEqual(self.inv.get_order("o")["state"], "cancelled")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_missing_order_key_error(self):
        for call in (
            lambda: self.inv.get_order("nope"),
            lambda: self.inv.cancel("nope"),
            lambda: self.inv.fulfill("nope"),
        ):
            with self.assertRaises(KeyError):
                call()

    # -- snapshot / get_order shape ------------------------------------------------

    def test_get_order_shape(self):
        self.inv.restock("中文", 5, "r")
        self.inv.place("o1", {"中文": 2})
        got = self.inv.get_order("o1")
        self.assertEqual(set(got), {"state", "items"})
        self.assertEqual(got["state"], "open")
        self.assertEqual(got["items"], {"中文": 2})

    def test_snapshot_shape_and_zero_stock_kept(self):
        self.inv.restock("a", 2, "r")
        self.inv.restock("b", 9, "r2")
        self.inv.place("o", {"a": 2})
        self.inv.fulfill("o")
        snap = self.inv.snapshot()
        self.assertEqual(set(snap), {"stock", "orders"})
        self.assertEqual(snap["stock"], {"a": 0, "b": 9})
        self.assertEqual(snap["orders"], {"o": {"state": "fulfilled", "items": {"a": 2}}})
        self.assertEqual(snap["orders"]["o"], self.inv.get_order("o"))

    def test_returned_objects_are_copies(self):
        self.inv.restock("a", 2, "r")
        self.inv.place("o", {"a": 1})
        snap = self.inv.snapshot()
        snap["stock"]["a"] = 999
        snap["stock"]["zzz"] = 999
        snap["orders"]["o"]["state"] = "hacked"
        snap["orders"]["o"]["items"]["a"] = 999
        snap["orders"]["new"] = {}
        got = self.inv.get_order("o")
        got["state"] = "hacked"
        got["items"]["a"] = 999
        fresh = self.inv.snapshot()
        self.assertEqual(fresh["stock"], {"a": 1})
        self.assertEqual(
            fresh["orders"], {"o": {"state": "open", "items": {"a": 1}}}
        )

    # -- persistence / multi-instance ----------------------------------------------

    def test_history_survives_new_instance(self):
        self.inv.restock("a", 5, "r")
        self.inv.place("o", {"a": 2})
        self.inv.fulfill("o")
        other = Inventory(self.db)
        self.addCleanup(other.close)
        self.assertEqual(other.snapshot(), self.inv.snapshot())
        self.assertEqual(other.get_order("o")["state"], "fulfilled")
        other.restock("c", 1, "rc")
        self.assertEqual(self.inv.snapshot()["stock"]["c"], 1)

    def test_two_instances_interleave(self):
        a = Inventory(self.db)
        b = Inventory(self.db)
        for inv in (a, b):
            self.addCleanup(inv.close)
        a.restock("s", 4, "r")
        b.place("o1", {"s": 3})
        with self.assertRaises(ValueError):
            a.place("o2", {"s": 2})
        b.cancel("o1")
        a.place("o2", {"s": 2})
        self.assertEqual(a.snapshot(), b.snapshot())
        self.assertEqual(a.snapshot()["stock"], {"s": 2})

    # -- import must not create files ------------------------------------------------

    def test_module_import_creates_no_files(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.run(
                [sys.executable, "-c", "import warehouse"],
                cwd=td,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(os.listdir(td), [])

    # -- concurrency -------------------------------------------------------------------

    def test_concurrent_place_never_oversells(self):
        total, per_order, threads_n = 100, 10, 20
        self.inv.restock("s", total, "r")
        successes: list[int] = []
        failures: list[BaseException] = []

        def worker(i: int):
            try:
                inv = Inventory(self.db)
                try:
                    inv.place("o%d" % i, {"s": per_order})
                    successes.append(i)
                finally:
                    inv.close()
            except ValueError:
                pass
            except BaseException as exc:
                failures.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(threads_n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        self.assertEqual(failures, [])
        self.assertEqual(len(successes), total // per_order)
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"]["s"], 0)
        self.assertEqual(len(snap["orders"]), total // per_order)
        for order in snap["orders"].values():
            self.assertEqual(order["state"], "open")
            self.assertEqual(order["items"], {"s": per_order})

    def test_concurrent_place_and_cancel(self):
        self.inv.restock("s", 50, "r")
        errors: list[BaseException] = []

        def placer(i: int):
            try:
                inv = Inventory(self.db)
                try:
                    inv.place("o%d" % i, {"s": 1})
                finally:
                    inv.close()
            except ValueError:
                pass
            except BaseException as exc:
                errors.append(exc)

        def canceller(i: int):
            try:
                inv = Inventory(self.db)
                try:
                    inv.cancel("o%d" % i)
                except KeyError:
                    pass
                finally:
                    inv.close()
            except BaseException as exc:
                errors.append(exc)

        threads = []
        for i in range(30):
            threads.append(threading.Thread(target=placer, args=(i,)))
            threads.append(threading.Thread(target=canceller, args=(i,)))
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        self.assertEqual(errors, [])
        snap = self.inv.snapshot()
        placed = len(snap["orders"])
        open_count = sum(1 for o in snap["orders"].values() if o["state"] == "open")
        cancelled = sum(
            1 for o in snap["orders"].values() if o["state"] == "cancelled"
        )
        self.assertLessEqual(placed, 50)
        self.assertEqual(snap["stock"]["s"] + open_count, 50)
        self.assertLessEqual(cancelled, placed)

    # -- CLI ---------------------------------------------------------------------------

    def _run_cli(self, *args):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run(
            [sys.executable, "-m", "warehouse", *args],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            timeout=60,
        )

    def test_cli_snapshot(self):
        self.inv.restock("中文", 5, "r")
        self.inv.place("o", {"中文": 2})
        proc = self._run_cli(self.db, "snapshot")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertTrue(proc.stdout.endswith("\n"))
        lines = proc.stdout[:-1].split("\n")
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0]), self.inv.snapshot())

    def test_cli_errors(self):
        missing = str(Path(self._tmp.name) / "missing.sqlite")
        proc = self._run_cli(missing, "snapshot")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertNotEqual(proc.stderr, "")

        proc = self._run_cli(self.db, "bogus")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertNotEqual(proc.stderr, "")

        proc = self._run_cli(self.db)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertNotEqual(proc.stderr, "")


class ReservationTest(unittest.TestCase):
    """Tests for reserve / get_reservation / commit / expire."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = str(Path(self._tmp.name) / "db.sqlite")
        self.inv = Inventory(self.db)
        self.addCleanup(self.inv.close)

    # -- validation ----------------------------------------------------------

    def test_reserve_id_validation(self):
        for bad in (None, 1, 1.5, True, ["a"], b"a"):
            with self.assertRaises(TypeError):
                self.inv.reserve(bad, {"a": 1}, 10)
        with self.assertRaises(ValueError):
            self.inv.reserve("", {"a": 1}, 10)
        with self.assertRaises(TypeError):
            self.inv.get_reservation(1)
        with self.assertRaises(ValueError):
            self.inv.get_reservation("")
        self.assertEqual(self.inv.snapshot(), {"stock": {}, "orders": {}})

    def test_reserve_items_validation_matches_place(self):
        for bad in (None, [], "a", 5, ("a", 1)):
            with self.assertRaises(TypeError):
                self.inv.reserve("r", bad, 10)
        with self.assertRaises(ValueError):
            self.inv.reserve("r", {}, 10)
        with self.assertRaises(TypeError):
            self.inv.reserve("r", {"a": True}, 10)
        with self.assertRaises(ValueError):
            self.inv.reserve("r", {"a": 0}, 10)
        self.assertEqual(self.inv.snapshot(), {"stock": {}, "orders": {}})

    def test_reserve_time_validation(self):
        self.inv.restock("a", 5, "r0")
        for bad in (True, False, "10", None, [10]):
            with self.assertRaises(TypeError):
                self.inv.reserve("r", {"a": 1}, bad)
        for bad in (float("inf"), float("-inf"), float("nan")):
            with self.assertRaises(ValueError):
                self.inv.reserve("r", {"a": 1}, bad)
        with self.assertRaises(TypeError):
            self.inv.expire(True)
        with self.assertRaises(TypeError):
            self.inv.expire("now")
        with self.assertRaises(ValueError):
            self.inv.expire(float("nan"))
        with self.assertRaises(TypeError):
            self.inv.commit("r", "o", True)
        with self.assertRaises(TypeError):
            self.inv.commit("r", "o", "10")
        with self.assertRaises(ValueError):
            self.inv.commit("r", "o", float("inf"))
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    # -- reserve -----------------------------------------------------------------

    def test_reserve_deducts_and_creates_held(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("res1", {"a": 2}, 100)
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})
        got = self.inv.get_reservation("res1")
        self.assertEqual(
            got,
            {"state": "held", "items": {"a": 2}, "expires_at": 100, "order_id": None},
        )
        self.assertEqual(set(got), {"state", "items", "expires_at", "order_id"})
        self.assertEqual(self.inv.snapshot()["orders"], {})

    def test_reserve_preserves_expires_at_type(self):
        self.inv.restock("a", 2, "r0")
        self.inv.reserve("ri", {"a": 1}, 100)
        self.inv.reserve("rf", {"a": 1}, 100.5)
        self.assertIsInstance(self.inv.get_reservation("ri")["expires_at"], int)
        self.assertIsInstance(self.inv.get_reservation("rf")["expires_at"], float)
        self.assertEqual(self.inv.get_reservation("ri")["expires_at"], 100)
        self.assertEqual(self.inv.get_reservation("rf")["expires_at"], 100.5)

    def test_reserve_insufficient_is_atomic(self):
        self.inv.restock("a", 5, "r0")
        self.inv.restock("b", 1, "r1")
        before = self.inv.snapshot()
        with self.assertRaises(ValueError):
            self.inv.reserve("res", {"a": 2, "b": 2}, 10)
        self.assertEqual(self.inv.snapshot(), before)
        with self.assertRaises(KeyError):
            self.inv.get_reservation("res")

    def test_reserve_unseen_sku_is_zero_stock(self):
        with self.assertRaises(ValueError):
            self.inv.reserve("res", {"ghost": 1}, 10)
        self.assertEqual(self.inv.snapshot(), {"stock": {}, "orders": {}})

    def test_reserve_idempotent_forever(self):
        self.inv.restock("a", 3, "r0")
        self.inv.reserve("res", {"a": 3}, 10)
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 0})
        self.inv.reserve("res", {"a": 3}, 10)  # replay at zero stock: no-op
        self.inv.reserve("res", {"a": 3}, 10.0)  # numerically equal expires_at
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 0})
        self.inv.expire(10)
        self.inv.reserve("res", {"a": 3}, 10)  # replay after expiry: no-op
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})
        self.inv.reserve("res", {"a": 3}, 10)  # still no re-deduction
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})

    def test_reserve_idempotent_after_commit(self):
        self.inv.restock("a", 3, "r0")
        self.inv.reserve("res", {"a": 2}, 10)
        self.inv.commit("res", "o1", 5)
        self.inv.reserve("res", {"a": 2}, 10)
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 1})

    def test_reserve_same_id_different_content(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("res", {"a": 1}, 10)
        before = self.inv.snapshot()
        with self.assertRaises(ValueError):
            self.inv.reserve("res", {"a": 2}, 10)
        with self.assertRaises(ValueError):
            self.inv.reserve("res", {"a": 1}, 11)
        with self.assertRaises(ValueError):
            self.inv.reserve("res", {"a": 1}, 10.5)
        self.assertEqual(self.inv.snapshot(), before)

    # -- get_reservation -----------------------------------------------------------

    def test_get_reservation_missing_key_error(self):
        with self.assertRaises(KeyError):
            self.inv.get_reservation("nope")

    def test_get_reservation_returns_copies(self):
        self.inv.restock("a", 3, "r0")
        self.inv.reserve("res", {"a": 1}, 10)
        got = self.inv.get_reservation("res")
        got["state"] = "hacked"
        got["items"]["a"] = 999
        got["order_id"] = "zzz"
        fresh = self.inv.get_reservation("res")
        self.assertEqual(
            fresh,
            {"state": "held", "items": {"a": 1}, "expires_at": 10, "order_id": None},
        )

    # -- commit ---------------------------------------------------------------------

    def test_commit_creates_open_order_without_deduction(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("res", {"a": 2}, 100)
        self.inv.commit("res", "o1", 99)
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})
        self.assertEqual(
            self.inv.get_order("o1"), {"state": "open", "items": {"a": 2}}
        )
        self.assertEqual(
            self.inv.get_reservation("res"),
            {
                "state": "committed",
                "items": {"a": 2},
                "expires_at": 100,
                "order_id": "o1",
            },
        )

    def test_commit_idempotent_same_order(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("res", {"a": 2}, 100)
        self.inv.commit("res", "o1", 50)
        self.inv.commit("res", "o1", 99)
        self.inv.fulfill("o1")
        self.inv.commit("res", "o1", 99)  # still idempotent
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})
        self.assertEqual(len(self.inv.snapshot()["orders"]), 1)

    def test_commit_committed_different_order(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("res", {"a": 2}, 100)
        self.inv.commit("res", "o1", 50)
        with self.assertRaises(ValueError):
            self.inv.commit("res", "o2", 50)
        with self.assertRaises(KeyError):
            self.inv.get_order("o2")

    def test_commit_missing_reservation_key_error(self):
        with self.assertRaises(KeyError):
            self.inv.commit("nope", "o1", 5)

    def test_commit_at_or_past_expiry_rejected_keeps_held(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("res", {"a": 2}, 100)
        for now in (100, 100.0, 101):
            with self.assertRaises(ValueError):
                self.inv.commit("res", "o1", now)
        self.assertEqual(self.inv.get_reservation("res")["state"], "held")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})
        self.assertEqual(self.inv.snapshot()["orders"], {})

    def test_commit_after_expire_rejected(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("res", {"a": 2}, 10)
        self.inv.expire(10)
        with self.assertRaises(ValueError):
            self.inv.commit("res", "o1", 5)
        self.assertEqual(self.inv.get_reservation("res")["state"], "expired")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_commit_order_id_taken_leaves_held(self):
        self.inv.restock("a", 5, "r0")
        self.inv.place("o1", {"a": 1})
        self.inv.reserve("res", {"a": 2}, 100)
        with self.assertRaises(ValueError):
            self.inv.commit("res", "o1", 50)  # same items, still refused
        self.assertEqual(self.inv.get_reservation("res")["state"], "held")
        self.assertEqual(self.inv.get_order("o1"), {"state": "open", "items": {"a": 1}})
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 2})
        self.inv.commit("res", "o2", 50)  # other order_id works afterwards
        self.assertEqual(self.inv.get_reservation("res")["order_id"], "o2")

    def test_committed_order_supports_cancel_and_fulfill(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("r1", {"a": 2}, 100)
        self.inv.commit("r1", "o1", 50)
        self.inv.cancel("o1")
        self.assertEqual(self.inv.get_order("o1")["state"], "cancelled")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

        self.inv.reserve("r2", {"a": 3}, 100)
        self.inv.commit("r2", "o2", 50)
        self.inv.fulfill("o2")
        self.assertEqual(self.inv.get_order("o2")["state"], "fulfilled")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 2})
        self.assertEqual(self.inv.get_reservation("r2")["state"], "committed")

    # -- expire ------------------------------------------------------------------------

    def test_expire_returns_stock_and_sorted_ids(self):
        self.inv.restock("a", 10, "r0")
        self.inv.reserve("b", {"a": 2}, 10)
        self.inv.reserve("a", {"a": 3}, 10)
        self.inv.reserve("c", {"a": 1}, 20)
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 4})
        self.assertEqual(self.inv.expire(10), ["a", "b"])
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 9})  # c still held
        self.assertEqual(self.inv.expire(10), [])  # repeated: nothing left
        self.assertEqual(self.inv.expire(20), ["c"])
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 10})
        for rid, state in (("a", "expired"), ("b", "expired"), ("c", "expired")):
            self.assertEqual(self.inv.get_reservation(rid)["state"], state)

    def test_expire_boundary_is_inclusive(self):
        self.inv.restock("a", 2, "r0")
        self.inv.reserve("r1", {"a": 1}, 10)
        self.assertEqual(self.inv.expire(9), [])
        self.assertEqual(self.inv.get_reservation("r1")["state"], "held")
        self.assertEqual(self.inv.expire(10), ["r1"])
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 2})

    def test_expire_does_not_touch_committed(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("r1", {"a": 2}, 10)
        self.inv.commit("r1", "o1", 5)
        self.inv.reserve("r2", {"a": 1}, 10)
        self.assertEqual(self.inv.expire(10), ["r2"])
        self.assertEqual(self.inv.get_reservation("r1")["state"], "committed")
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 3})  # o1 still holds 2
        self.assertEqual(
            self.inv.get_order("o1"), {"state": "open", "items": {"a": 2}}
        )

    def test_expire_mixed_int_float_times(self):
        self.inv.restock("a", 3, "r0")
        self.inv.reserve("ri", {"a": 1}, 10)
        self.inv.reserve("rf", {"a": 1}, 10.5)
        self.assertEqual(self.inv.expire(10), ["ri"])
        self.assertEqual(self.inv.get_reservation("rf")["state"], "held")
        self.assertEqual(self.inv.expire(10.5), ["rf"])

    def test_failed_operations_change_nothing(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("r1", {"a": 2}, 10)
        before = self.inv.snapshot()
        before_res = self.inv.get_reservation("r1")
        with self.assertRaises(ValueError):
            self.inv.reserve("r1", {"a": 1}, 10)  # conflicting replay
        with self.assertRaises(ValueError):
            self.inv.commit("r1", "o1", 10)  # now >= expires_at
        with self.assertRaises(KeyError):
            self.inv.commit("ghost", "o1", 5)
        self.assertEqual(self.inv.snapshot(), before)
        self.assertEqual(self.inv.get_reservation("r1"), before_res)

    # -- snapshot shape / persistence ------------------------------------------------------

    def test_snapshot_keeps_two_fields_with_reservations(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("r1", {"a": 2}, 10)
        snap = self.inv.snapshot()
        self.assertEqual(set(snap), {"stock", "orders"})
        self.assertEqual(snap, {"stock": {"a": 3}, "orders": {}})

    def test_reservations_survive_new_instance(self):
        self.inv.restock("a", 5, "r0")
        self.inv.reserve("r1", {"a": 2}, 10)
        other = Inventory(self.db)
        self.addCleanup(other.close)
        self.assertEqual(other.get_reservation("r1")["state"], "held")
        self.assertEqual(other.expire(10), ["r1"])
        self.assertEqual(self.inv.snapshot()["stock"], {"a": 5})

    def test_old_database_migrates_keeping_history(self):
        # Build a pre-reservation database using only the old schema.
        old_schema = """
        CREATE TABLE stock (sku TEXT PRIMARY KEY, qty INTEGER NOT NULL);
        CREATE TABLE orders (order_id TEXT PRIMARY KEY, state TEXT NOT NULL);
        CREATE TABLE order_items (
            order_id TEXT NOT NULL, sku TEXT NOT NULL, qty INTEGER NOT NULL,
            PRIMARY KEY (order_id, sku));
        CREATE TABLE restock_ops (
            op_id TEXT PRIMARY KEY, sku TEXT NOT NULL, qty INTEGER NOT NULL);
        """
        old_db = str(Path(self._tmp.name) / "old.sqlite")
        old = sqlite3.connect(old_db)
        old.executescript(old_schema)
        old.execute("INSERT INTO stock VALUES ('a', 5)")
        old.execute("INSERT INTO restock_ops VALUES ('op1', 'a', 5)")
        old.execute("INSERT INTO orders VALUES ('o0', 'fulfilled')")
        old.execute("INSERT INTO order_items VALUES ('o0', 'a', 2)")
        old.commit()
        old.close()

        inv = Inventory(old_db)
        self.addCleanup(inv.close)
        snap = inv.snapshot()
        self.assertEqual(
            snap,
            {
                "stock": {"a": 5},
                "orders": {"o0": {"state": "fulfilled", "items": {"a": 2}}},
            },
        )
        inv.restock("a", 5, "op1")  # old idempotency record still honoured
        self.assertEqual(inv.snapshot()["stock"], {"a": 5})
        inv.reserve("r1", {"a": 2}, 10)  # reservation tables auto-created
        inv.commit("r1", "o1", 5)
        self.assertEqual(
            inv.get_order("o1"), {"state": "open", "items": {"a": 2}}
        )
        self.assertEqual(inv.snapshot()["stock"], {"a": 3})

    def test_concurrent_reserve_never_oversells(self):
        total, per_res, threads_n = 60, 10, 12
        self.inv.restock("s", total, "r")
        successes: list[int] = []
        failures: list[BaseException] = []

        def worker(i: int):
            try:
                inv = Inventory(self.db)
                try:
                    inv.reserve("res%d" % i, {"s": per_res}, 100)
                    successes.append(i)
                finally:
                    inv.close()
            except ValueError:
                pass
            except BaseException as exc:
                failures.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(threads_n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        self.assertEqual(failures, [])
        self.assertEqual(len(successes), total // per_res)
        snap = self.inv.snapshot()
        self.assertEqual(snap["stock"]["s"], 0)
        # every held reservation together accounts for all stock
        self.assertEqual(self.inv.expire(100), sorted("res%d" % i for i in successes))
        self.assertEqual(self.inv.snapshot()["stock"]["s"], total)


if __name__ == "__main__":
    unittest.main()
