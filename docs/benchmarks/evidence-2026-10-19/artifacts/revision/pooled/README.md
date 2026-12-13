# warehouse — SQLite Inventory & Order System

Pure Python 3.12 standard library (uses `sqlite3` only). No third-party
dependencies, no network access. Entry point:

```python
from warehouse import Inventory
```

## Package layout

| Module | Responsibility |
| --- | --- |
| `warehouse/__init__.py` | Business API: `Inventory`. Validation, idempotency rules, atomic operations. |
| `warehouse/store.py` | Persistence layer: per-transaction connections, schema (`stocks`, `restock_ops`, `orders`, `reservations`), `BEGIN IMMEDIATE` transactions with lock-error retry. |
| `warehouse/cli.py` | CLI: `python -m warehouse DB_PATH snapshot` — prints one line of JSON (exit 0); errors go to stderr with non-zero exit. |
| `warehouse/__main__.py` | Module entry point for the CLI. |

The database file is only created when `Inventory(db_path)` is instantiated
with an explicit path. Importing the package never touches the filesystem.

## Quick start

```python
w = Inventory("db.sqlite")
w.restock("A", 10, "op-1")
w.place("o1", {"A": 3})          # atomic multi-SKU deduction -> open order
w.fulfill("o1")                  # or w.cancel("o1") to return stock
print(w.snapshot())              # {"stock": {...}, "orders": {...}}
```

## API semantics

- **Validation**: `sku` / `op_id` / `order_id` / `reservation_id` must be
  non-empty `str` (not trimmed); wrong type -> `TypeError`, empty ->
  `ValueError`. `qty` must be a positive `int` (`bool` rejected with
  `TypeError`). `items` must be a non-empty dict of `{sku: qty}`.
  Unknown orders/reservations raise `KeyError`.
- **Idempotency**: replaying the same `op_id` restock, or the same
  `order_id` + items `place`, never mutates state again (dict order does
  not matter). Same key with different content raises `ValueError`.
- **Atomicity**: every operation runs in a single `BEGIN IMMEDIATE`
  transaction; lock errors are retried, never surfaced, and failing
  operations change nothing (no oversell under concurrency).
- **snapshot()** returns exactly `{"stock": {...}, "orders": {...}}`.
  Returned objects are isolated copies that cannot affect the store.
  Once-restocked SKUs keep a `0` stock entry.

## Reservations (iteration 2)

```python
w.restock("A", 10, "op-1")
w.reserve("res1", {"A": 4}, 100)     # deducts stock, creates held reservation
w.get_reservation("res1")            # {"state": "held", "items": {...},
                                     #  "expires_at": 100, "order_id": None}
w.commit("res1", "o2", 50)           # held -> committed, creates open order,
                                     # stock is not deducted again
w.expire(1000)                       # expires held reservations with
                                     # expires_at <= now, returns stock,
                                     # sorted list of ids, [] on replay
```

- `expires_at` / `now` must be finite `int` or `float` (`bool` -> `TypeError`,
  `inf`/`nan` -> `ValueError`). The original numeric type is preserved.
- `reserve` is idempotent for the same id + items + numerically equal
  `expires_at`, even after the reservation was committed or expired.
- `commit` only converts *held*, unexpired (`now < expires_at`) reservations;
  committing to an order id already in use raises `ValueError` and the
  reservation stays `held`. Committed reservations with the same `order_id`
  are idempotent. Committed orders keep the full `cancel`/`fulfill`
  semantics; `expire` never touches committed reservations.
- `snapshot` stays two-field; reservations only reduce available stock.

## Database compatibility / migration

Databases created by the first iteration (no `reservations` table) are
migrated automatically on the next `Inventory(db_path)` construction via
`CREATE TABLE IF NOT EXISTS`; all orders, stock and `restock_ops`
idempotency records are preserved. Never commit the database file itself.

## Tests

```powershell
python smoke.py                        # smoke check from the caller
python -B -m unittest discover -v      # business + reservation tests
```

Test suites: `test_warehouse.py` (restock/place/orders/snapshot/
persistence/concurrency/CLI) and `test_reservations.py` (reserve/commit/
expire, migration, reservation concurrency). All tests create their
databases in temporary directories, never inside the workspace.
