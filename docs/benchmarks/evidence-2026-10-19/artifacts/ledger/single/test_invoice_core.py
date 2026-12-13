"""Unit tests for invoice_core.reconcile_events. Run: python -B -m unittest test_invoice_core"""

import copy
import unittest
from decimal import Decimal

from invoice_core import reconcile_events


def ev(eid, account, amount, **extra):
    event = {"id": eid, "account": account, "amount": amount}
    event.update(extra)
    return event


class TestInputType(unittest.TestCase):
    def test_not_list_raises_type_error(self):
        for bad in ("str", ("t",), {"id": 1}, None, 42, set()):
            with self.assertRaises(TypeError):
                reconcile_events(bad)

    def test_element_not_dict_raises_type_error(self):
        for bad in ("x", 1, None, [1], (1,)):
            with self.assertRaises(TypeError):
                reconcile_events([bad])


class TestFieldValidation(unittest.TestCase):
    def test_missing_field_raises_value_error(self):
        base = {"id": "a", "account": "acc", "amount": "1.00"}
        for field in ("id", "account", "amount"):
            event = {k: v for k, v in base.items() if k != field}
            with self.assertRaises(ValueError):
                reconcile_events([event])

    def test_id_account_not_str_raises_type_error(self):
        for bad in (1, None, True, 1.5, Decimal("1"), ["a"], {"a": 1}):
            with self.assertRaises(TypeError):
                reconcile_events([ev(bad, "acc", "1.00")])
            with self.assertRaises(TypeError):
                reconcile_events([ev("a", bad, "1.00")])

    def test_id_account_empty_raises_value_error(self):
        with self.assertRaises(ValueError):
            reconcile_events([ev("", "acc", "1.00")])
        with self.assertRaises(ValueError):
            reconcile_events([ev("a", "", "1.00")])

    def test_id_account_whitespace_is_kept_not_normalized(self):
        result = reconcile_events(
            [ev(" a ", " 客户 ", "1.00"), ev("a", "客户", "2.00")]
        )
        self.assertEqual(
            result["balances"], {" 客户 ": "1.00", "客户": "2.00"}
        )

    def test_amount_not_str_raises_type_error(self):
        for bad in (1, 1.0, None, True, Decimal("1.00"), [1]):
            with self.assertRaises(TypeError):
                reconcile_events([ev("a", "acc", bad)])

    def test_invalid_amount_raises_value_error(self):
        bad_amounts = [
            "",
            " ",
            " 1",
            "1 ",
            "1.",
            ".5",
            ".",
            "1.234",
            "1.2.3",
            "1e3",
            "1E3",
            "nan",
            "NaN",
            "Infinity",
            "-Infinity",
            "inf",
            "١٢٣",
            "１２３",
            "1,000",
            "--1",
            "+-1",
            "-",
            "+",
            "0x10",
            "1\t",
            "1\n",
            "- 1",
        ]
        for bad in bad_amounts:
            with self.assertRaises(ValueError, msg=repr(bad)):
                reconcile_events([ev("a", "acc", bad)])

    def test_valid_amount_formats_accepted(self):
        good = ["0", "+1", "-1", "1.2", "1.23", "007", "00.00", "-0.00", "+0"]
        events = [ev("e%d" % i, "acc", a) for i, a in enumerate(good)]
        result = reconcile_events(events)
        self.assertEqual(result["applied"], len(good))
        self.assertEqual(result["duplicates"], 0)


class TestReconciliation(unittest.TestCase):
    def test_empty_input(self):
        self.assertEqual(
            reconcile_events([]),
            {"balances": {}, "applied": 0, "duplicates": 0},
        )

    def test_smoke_case(self):
        result = reconcile_events(
            [
                {"id": "a", "account": "客户", "amount": "0.10"},
                {"id": "b", "account": "客户", "amount": "0.20"},
            ]
        )
        self.assertEqual(
            result,
            {"balances": {"客户": "0.30"}, "applied": 2, "duplicates": 0},
        )

    def test_extra_fields_allowed(self):
        result = reconcile_events(
            [ev("a", "acc", "1.00", note="x", ts=123, nested={"k": 1})]
        )
        self.assertEqual(result["applied"], 1)

    def test_duplicate_same_id_same_account_equal_amount(self):
        result = reconcile_events(
            [
                ev("a", "acc", "1"),
                ev("a", "acc", "1.00"),
                ev("a", "acc", "+1.0"),
                ev("b", "acc", "2"),
            ]
        )
        self.assertEqual(
            result,
            {"balances": {"acc": "3.00"}, "applied": 2, "duplicates": 2},
        )

    def test_same_id_different_account_raises_value_error(self):
        with self.assertRaises(ValueError):
            reconcile_events([ev("a", "acc1", "1.00"), ev("a", "acc2", "1.00")])

    def test_same_id_different_amount_raises_value_error(self):
        with self.assertRaises(ValueError):
            reconcile_events([ev("a", "acc", "1.00"), ev("a", "acc", "2.00")])

    def test_same_id_amount_text_variant_is_not_conflict(self):
        result = reconcile_events(
            [ev("a", "acc", "1"), ev("a", "acc", "01.00"), ev("a", "acc", "+1")]
        )
        self.assertEqual(result["duplicates"], 2)
        self.assertEqual(result["balances"], {"acc": "1.00"})

    def test_balances_sorted_by_account(self):
        result = reconcile_events(
            [
                ev("1", "zeta", "1.00"),
                ev("2", "Alpha", "1.00"),
                ev("3", "beta", "1.00"),
                ev("4", "alpha", "1.00"),
                ev("5", "Beta", "1.00"),
            ]
        )
        self.assertEqual(
            list(result["balances"].keys()),
            ["Alpha", "Beta", "alpha", "beta", "zeta"],
        )

    def test_zero_balance_is_positive_zero(self):
        result = reconcile_events(
            [ev("a", "acc", "1.00"), ev("b", "acc", "-1.00")]
        )
        self.assertEqual(result["balances"], {"acc": "0.00"})

    def test_negative_zero_amount_yields_zero_balance(self):
        result = reconcile_events([ev("a", "acc", "-0.00")])
        self.assertEqual(result["balances"], {"acc": "0.00"})

    def test_negative_balance_format(self):
        result = reconcile_events(
            [ev("a", "acc", "1.10"), ev("b", "acc", "-2.05")]
        )
        self.assertEqual(result["balances"], {"acc": "-0.95"})

    def test_two_decimal_formatting(self):
        result = reconcile_events(
            [ev("a", "acc", "5"), ev("b", "acc", "0.5")]
        )
        self.assertEqual(result["balances"], {"acc": "5.50"})


class TestExactArithmetic(unittest.TestCase):
    def test_eighty_digit_integers_exact(self):
        a = "1" * 80
        b = "2" * 80
        result = reconcile_events(
            [ev("a", "big", a), ev("b", "big", b), ev("c", "big", "-1")]
        )
        expected = str(int(a) + int(b) - 1) + ".00"
        self.assertEqual(result["balances"], {"big": expected})

    def test_not_limited_by_default_precision_28(self):
        huge = "9" * 30
        result = reconcile_events(
            [ev("a", "acc", huge), ev("b", "acc", "0.01")]
        )
        expected = str(int(huge)) + ".01"
        self.assertEqual(result["balances"], {"acc": expected})

    def test_many_terms_accumulate_exactly(self):
        events = [ev("e%03d" % i, "acc", "99999999999999999999.99")
                  for i in range(50)]
        result = reconcile_events(events)
        total_cents = 9999999999999999999999 * 50
        expected = (
            str(total_cents // 100) + "." + str(total_cents % 100).zfill(2)
        )
        self.assertEqual(result["balances"], {"acc": expected})

    def test_fractional_sum_exact(self):
        events = [ev("d%02d" % i, "acc", "0.01") for i in range(3)]
        result = reconcile_events(events)
        self.assertEqual(result["balances"], {"acc": "0.03"})


class TestPurity(unittest.TestCase):
    def test_input_not_modified(self):
        events = [
            ev("a", "acc1", "1.00", note="keep"),
            ev("b", "acc2", "-2.5"),
        ]
        snapshot = copy.deepcopy(events)
        reconcile_events(events)
        self.assertEqual(events, snapshot)

    def test_result_shape_and_types(self):
        result = reconcile_events([ev("a", "acc", "1")])
        self.assertEqual(set(result), {"balances", "applied", "duplicates"})
        self.assertIsInstance(result["balances"], dict)
        self.assertIsInstance(result["applied"], int)
        self.assertIsInstance(result["duplicates"], int)
        self.assertIsInstance(result["balances"]["acc"], str)


if __name__ == "__main__":
    unittest.main()
