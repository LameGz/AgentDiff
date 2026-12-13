"""Tests for invoice_core.reconcile_events."""

import copy
import unittest

from invoice_core import reconcile_events


class InputValidationTests(unittest.TestCase):
    def test_not_a_list_raises_type_error(self):
        for bad in ("x", 5, {"id": "a"}, ("a",), 3.14, None):
            with self.assertRaises(TypeError):
                reconcile_events(bad)

    def test_element_not_a_dict_raises_type_error(self):
        for bad in ("a", 1.5, 7, None, 5, ["x"]):
            with self.assertRaises(TypeError):
                reconcile_events([bad])


class FieldValidationTests(unittest.TestCase):
    @staticmethod
    def base(**overrides):
        event = {"id": "a", "account": "acct", "amount": "1.00"}
        event.update(overrides)
        return [event]

    def test_missing_each_required_field_raises_value_error(self):
        for field in ("id", "account", "amount"):
            event = {"id": "a", "account": "acct", "amount": "1.00"}
            del event[field]
            with self.assertRaises(ValueError):
                reconcile_events([event])

    def test_extra_fields_allowed(self):
        result = reconcile_events(
            [{"id": "a", "account": "x", "amount": "1.00", "memo": "note"}]
        )
        self.assertEqual(result["balances"], {"x": "1.00"})
        self.assertEqual(result["applied"], 1)

    def test_non_str_fields_raise_type_error(self):
        cases = [
            {"id": 5},
            {"id": b"a"},
            {"id": None},
            {"id": ["a"]},
            {"account": 5},
            {"account": None},
            {"account": ["acct"]},
            {"amount": 1.00},
            {"amount": 1},
            {"amount": None},
            {"amount": ["1.00"]},
        ]
        for overrides in cases:
            with self.assertRaises(TypeError):
                reconcile_events(self.base(**overrides))

    def test_empty_id_or_account_raises_value_error(self):
        with self.assertRaises(ValueError):
            reconcile_events(self.base(id=""))
        with self.assertRaises(ValueError):
            reconcile_events(self.base(account=""))

    def test_whitespace_only_id_or_account_is_kept_as_is(self):
        result = reconcile_events(
            [{"id": " a", "account": " x ", "amount": "1.00"}]
        )
        self.assertEqual(result["balances"], {" x ": "1.00"})
        self.assertEqual(result["applied"], 1)

    def test_amount_regex_rejection(self):
        bad_amounts = [
            "",
            " ",
            "1 ",
            " 1",
            "+ 1",
            "- 1",
            "1.",
            "1.000",
            "1.0.0",
            "abc",
            "NaN",
            "Infinity",
            "-Infinity",
            "1e5",
            "1E5",
            ".5",
            "+.5",
            "1_000",
            "１.00",  # fullwidth digit
            "١.00",  # arabic-indic digit
            "1.2e",
            "０.10",
            "--1",
            "++1",
            "1+",
            "2,50",
        ]
        for amount in bad_amounts:
            with self.assertRaises(ValueError, msg=amount):
                reconcile_events(self.base(amount=amount))

    def test_amount_valid_forms_accepted(self):
        good = ["0", "1", "+0.10", "-0.10", "-1", "00", "0001.20", "999.99", "-00.10"]
        for amount in good:
            result = reconcile_events(self.base(amount=amount))
            self.assertEqual(result["applied"], 1)


class ReconciliationTests(unittest.TestCase):
    def test_empty_input(self):
        self.assertEqual(
            reconcile_events([]),
            {"balances": {}, "applied": 0, "duplicates": 0},
        )

    def test_smoke_case(self):
        self.assertEqual(
            reconcile_events(
                [
                    {"id": "a", "account": "客户", "amount": "0.10"},
                    {"id": "b", "account": "客户", "amount": "0.20"},
                ]
            ),
            {"balances": {"客户": "0.30"}, "applied": 2, "duplicates": 0},
        )

    def test_balances_sorted_lexicographic_code_point_order(self):
        result = reconcile_events(
            [
                {"id": "1", "account": "客户", "amount": "1.00"},
                {"id": "2", "account": "b", "amount": "2.00"},
                {"id": "3", "account": "a", "amount": "3.00"},
                {"id": "4", "account": "A", "amount": "4.00"},
            ]
        )
        self.assertEqual(list(result["balances"]), ["A", "a", "b", "客户"])

    def test_two_decimal_output_with_signs(self):
        result = reconcile_events(
            [
                {"id": "1", "account": "acct", "amount": "3"},
                {"id": "2", "account": "acct", "amount": "0.25"},
                {"id": "3", "account": "acct", "amount": "-1.5"},
            ]
        )
        self.assertEqual(result["balances"], {"acct": "1.75"})

    def test_zero_balance_is_positive_zero_string(self):
        result = reconcile_events(
            [
                {"id": "1", "account": "acct", "amount": "1.50"},
                {"id": "2", "account": "acct", "amount": "-1.50"},
            ]
        )
        self.assertEqual(result["balances"], {"acct": "0.00"})
        self.assertEqual(result["applied"], 2)

    def test_negative_zero_sum_normalised(self):
        result = reconcile_events(
            [
                {"id": "1", "account": "acct", "amount": "-0.10"},
                {"id": "2", "account": "acct", "amount": "+0.10"},
            ]
        )
        self.assertEqual(result["balances"], {"acct": "0.00"})

    def test_duplicates_by_id_account_and_numeric_amount(self):
        result = reconcile_events(
            [
                {"id": "1", "account": "acct", "amount": "1.00"},
                {"id": "1", "account": "acct", "amount": "1"},
                {"id": "1", "account": "acct", "amount": "+1.0"},
            ]
        )
        self.assertEqual(result["applied"], 1)
        self.assertEqual(result["duplicates"], 2)
        self.assertEqual(result["balances"], {"acct": "1.00"})

    def test_same_id_different_amount_raises_value_error(self):
        with self.assertRaises(ValueError):
            reconcile_events(
                [
                    {"id": "1", "account": "acct", "amount": "1.00"},
                    {"id": "1", "account": "acct", "amount": "2.00"},
                ]
            )

    def test_same_id_different_account_raises_value_error(self):
        with self.assertRaises(ValueError):
            reconcile_events(
                [
                    {"id": "1", "account": "acct1", "amount": "1.00"},
                    {"id": "1", "account": "acct2", "amount": "1.00"},
                ]
            )

    def test_input_not_mutated(self):
        events = [
            {"id": "a", "account": "x", "amount": "1.00", "extra": "keep"},
            {"id": "b", "account": "y", "amount": "-0.05"},
        ]
        snapshot = copy.deepcopy(events)
        reconcile_events(events)
        self.assertEqual(events, snapshot)

    def test_eighty_digit_integer_amounts_exact(self):
        big = "1" + "0" * 79  # 80 digits
        result = reconcile_events(
            [
                {"id": "x1", "account": "acct", "amount": big},
                {"id": "x2", "account": "acct", "amount": "0.01"},
                {"id": "x3", "account": "acct", "amount": "-" + big},
            ]
        )
        self.assertEqual(result["balances"], {"acct": "0.01"})
        self.assertEqual(result["applied"], 3)

    def test_eighty_digit_sum_not_rounded(self):
        n80 = "9" * 80
        result = reconcile_events(
            [
                {"id": "x1", "account": "acct", "amount": n80},
                {"id": "x2", "account": "acct", "amount": "999.99"},
            ]
        )
        self.assertEqual(result["balances"], {"acct": "1" + "0" * 77 + "998.99"})


if __name__ == "__main__":
    unittest.main()
