# ledger — invoice_core.reconcile_events

Pure Python 3.12 standard library. No dependencies, no network, no database.

## Usage

```python
from invoice_core import reconcile_events

result = reconcile_events([
    {"id": "a", "account": "客户", "amount": "0.10"},
    {"id": "b", "account": "客户", "amount": "0.20"},
])
# {"balances": {"客户": "0.30"}, "applied": 2, "duplicates": 0}
```

## Rules

- `events` must be a `list`, otherwise `TypeError`.
- Each element must be a `dict` with required fields `id`, `account`, `amount`
  (extra fields are allowed and ignored). A missing field raises `ValueError`.
- `id` and `account` must be non-empty `str`; leading/trailing whitespace is
  preserved verbatim (no normalization). A non-`str` value raises `TypeError`,
  an empty string raises `ValueError`.
- `amount` must be a `str` matching the ASCII regex
  `[+-]?[0-9]+(?:\.[0-9]{1,2})?`; whitespace, exponents, `.` alone, three or
  more decimals, NaN/Infinity, Unicode digits and any other form raise
  `ValueError`. A non-`str` amount raises `TypeError`.
- Amounts accumulate via `Decimal` under a high-precision context
  (prec = 1000), so 80-digit integer amounts sum exactly — the default
  precision of 28 would round and corrupt such results.
- Duplicate events share the same `id`, the same `account`, and numerically
  equal amounts (text formats may differ, e.g. `"1.00"` vs `"1"`); they count
  once in balances. The first occurrence increments `applied`, later ones
  increment `duplicates`. The same `id` with different account or a different
  numeric amount raises `ValueError`.
- Output keys: `balances` maps account to a two-decimal string, inserted in
  ascending code-point (lexicographic) order of accounts; a zero balance is
  always `"0.00"`, never `"-0.00"`. `applied` is the number of first events,
  `duplicates` the number of repeated events.
- Input objects are never modified. Empty input yields
  `{"balances": {}, "applied": 0, "duplicates": 0}`.

Error mapping: type problems raise `TypeError`, missing/invalid values raise
`ValueError`.

## Tests

```
python smoke.py
python test_invoice_core.py
```

Both run fully offline.
