# expense

A tiny, dependency-free Python helper for normalizing expense rows and
totaling them by category. Standard library only.

## Install

No installation or dependencies are required. Place `expense.py` on your
`PYTHONPATH` (or in the current directory) and import it.

## Usage

```python
from expense import normalize, totals
```

### `normalize(rows)`

Takes a list of dicts with `id`, `category`, and `amount`, and returns a new
list of dicts with `id`, `category`, and integer `amount_cents`.

```python
rows = [
    {"id": "1", "category": "food", "amount": "1.10"},
    {"id": "2", "category": "food", "amount": "2.20"},
]
normalize(rows)
# [
#     {"id": "1", "category": "food", "amount_cents": 110},
#     {"id": "2", "category": "food", "amount_cents": 220},
# ]
```

`"0.01"` becomes `1` cent.

### `totals(rows)`

Normalizes the rows and returns a dict mapping each category to the total
integer cents.

```python
totals(rows)
# {"food": 330}
```

### `totals(rows, exclude_categories=())`

Pass `exclude_categories` (an iterable of category names) to omit those
categories from the result. All rows are still validated with `normalize`;
the excluded categories are simply skipped when summing.

```python
rows = [
    {"id": "1", "category": "food", "amount": "1.10"},
    {"id": "2", "category": "tax", "amount": "2.20"},
]
totals(rows, exclude_categories=("tax",))
# {"food": 110}
```

## Negative amounts

Negative amounts are rejected **before** rounding to cents, so even tiny
negative values fail validation. This means `-0.001` (which would round
to `0` cents) also raises `ValueError`, as does any value strictly less
than zero. Zero itself (including `-0.000`) is still accepted.

```python
normalize([{"id": "x", "category": "a", "amount": "-0.001"}])
# ValueError: negative amount: '-0.001'
```

## Assumptions

- Amounts are decimal strings (or values convertible with `Decimal(str(x))`);
  they are never parsed through binary floating point.
- Cents are computed exactly with `ROUND_HALF_UP` and returned as integers.
- Negative amounts raise `ValueError`.
- Missing `id`, missing `category`, missing `amount`, invalid amounts, and
  duplicate IDs raise `ValueError`.
- All monetary values are exposed as integer cents, not floats.
