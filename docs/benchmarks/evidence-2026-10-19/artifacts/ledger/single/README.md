# ledger

Invoice event reconciliation, Python 3.12 standard library only. No third-party
dependencies, no network, no Git operations.

## API

`invoice_core.reconcile_events(events)` reconciles a list of invoice events and
returns:

```python
{
    "balances": {account: "12.34", ...},  # two-decimal strings, accounts in lexicographic order
    "applied": <int>,                     # number of first-time (unique-id) events applied
    "duplicates": <int>,                  # number of duplicate events skipped
}
```

### Input rules

- `events` must be a `list`, otherwise `TypeError`.
- Each element must be a `dict` with required fields `id`, `account`,
  `amount`; extra fields are allowed and ignored. A non-dict element raises
  `TypeError`; a missing field raises `ValueError`.
- `id` and `account` must be non-empty `str`. Whitespace is significant and
  preserved (no normalization, no trimming). Wrong type raises `TypeError`;
  empty string raises `ValueError`.
- `amount` must be a `str` matching the ASCII pattern
  `[+-]?[0-9]+(?:\.[0-9]{1,2})?` exactly (checked with `re.fullmatch`, so no
  leading/trailing whitespace, no exponent notation, no bare trailing dot, no
  `NaN`/`Infinity`, no Unicode digits). Wrong type raises `TypeError`;
  an invalid value raises `ValueError`.

### Semantics

- Amounts are accumulated with `decimal.Decimal` under a dynamically sized
  high-precision `localcontext`, so results are exact regardless of the default
  context precision (28); 80-digit (and larger) integer amounts are supported.
- Duplicate detection: the same `id` with the same `account` and a numerically
  equal `amount` (text format may differ, e.g. `1`, `01.00`, `+1.0`) counts as
  a duplicate and is applied once. The same `id` with a different `account`
  or a numerically different `amount` raises `ValueError`.
- `balances` keys are inserted in lexicographic (code point) order. Balances
  are formatted with exactly two decimals; a zero balance is `"0.00"`, never
  `"-0.00"`. Accounts whose sums cancel still appear with `"0.00"`.
- The input list and its event dicts are never modified.
- Empty input returns `{"balances": {}, "applied": 0, "duplicates": 0}`.

## Running

```
python smoke.py                 # caller's smoke check
python -B -m unittest test_invoice_core -v   # unit tests (-B avoids writing __pycache__)
```

## Files

- `invoice_core.py` — implementation (`reconcile_events`)
- `test_invoice_core.py` — unittest suite
- `smoke.py` — caller-provided smoke check (not modified)
