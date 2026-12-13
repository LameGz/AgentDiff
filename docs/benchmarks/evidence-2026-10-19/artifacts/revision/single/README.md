# warehouse

SQLite-backed inventory and order system for Python 3.12 (standard library
only). Entry point:

```python
from warehouse import Inventory
inv = Inventory("path/to/db.sqlite")
```

## Modules

| Module | Role |
| --- | --- |
| `warehouse/__init__.py` | public entry point, re-exports `Inventory`; importing it performs no I/O |
| `warehouse/store.py` | persistence layer: connections, WAL + schema setup (incl. auto-migrating `reservations` table), explicit transactions, row-level SQL helpers |
| `warehouse/service.py` | business layer: argument validation, idempotency, state machines, atomic operations (`Inventory`) |
| `warehouse/__main__.py` | CLI: `python -m warehouse DB_PATH snapshot` |

## API

- `Inventory(db_path)` — opens/creates the SQLite file at `db_path` (its
  parent directory must exist). Every method call commits durably before
  returning. Multiple instances, threads and processes may share one file;
  each single instance expects serial method use.
- `restock(sku, qty, op_id)` — adds `qty` to available stock. Idempotent per
  `op_id` with identical `sku`/`qty` (a replay never adds stock again, no
  matter what happened in between); the same `op_id` with different content
  raises `ValueError`. Restocked SKUs stay in `snapshot()` even at 0 stock.
- `place(order_id, items)` — atomically decrements every SKU and creates an
  `open` order. If any SKU is short (unseen SKU counts as 0), nothing
  changes and `ValueError` is raised. Replaying the same `order_id` with
  equal items (dict order ignored) is idempotent and never deducts again —
  even after the order was cancelled/fulfilled; different items raise
  `ValueError`.
- `cancel(order_id)` — `open → cancelled`, returns all reserved stock.
  Repeat cancel is an idempotent no-op; cancelling a fulfilled order raises
  `ValueError`.
- `fulfill(order_id)` — `open → fulfilled` (stock stays consumed). Repeat
  fulfill is an idempotent no-op; fulfilling a cancelled order raises
  `ValueError`.
- `get_order(order_id)` — `{"state": "open|cancelled|fulfilled", "items": {sku: qty}}`.
- `snapshot()` — exactly `{"stock": {sku: int}, "orders": {order_id: <get_order value>}}`.

### Reservations (added iteration)

- `reserve(reservation_id, items, expires_at)` — atomically deducts every
  SKU from available stock and creates a `held` reservation. Replaying the
  same `reservation_id` with equal items (dict order ignored) and a
  numerically equal `expires_at` (`10 == 10.0`) is an idempotent no-op
  whatever the reservation's state — held, expired or committed — and never
  deducts again; different content under the same id raises `ValueError`.
  Insufficient stock (unseen SKU counts as 0) raises `ValueError` and
  changes nothing.
- `get_reservation(reservation_id)` — exactly
  `{"state": "held|committed|expired", "items": {sku: qty}, "expires_at": <original int/float>, "order_id": None|order_id}`;
  missing ids raise `KeyError`.
- `commit(reservation_id, order_id, now)` — turns an unexpired
  (`now < expires_at`) `held` reservation into a `committed` one and
  creates an `open` order for the reservation items without deducting
  stock again. Re-committing with the same `order_id` is idempotent (even
  once `now >= expires_at`); with a different `order_id` it raises
  `ValueError`, as does committing an expired reservation or at
  `now >= expires_at`. If the target `order_id` is already used by any
  order, `ValueError` is raised and the reservation stays `held` (an
  existing order is never overwritten, even with identical items).
  Committed orders support the normal `cancel` (stock returned) /
  `fulfill` semantics. Unknown reservations raise `KeyError`.
- `expire(now)` — atomically moves every `held` reservation with
  `expires_at <= now` to `expired`, returns its stock, leaves `committed`
  untouched, and returns this call's expired ids sorted
  lexicographically; a repeat run with nothing due returns `[]`.

Reservations appear in `snapshot()` only through available stock; the two
existing fields are unchanged. Databases from the previous version are
migrated automatically on the next `Inventory(db_path)` construction: the
`reservations` table is added while all existing orders, stock levels and
restock idempotency records are preserved.

Missing orders raise `KeyError` from `get_order`/`cancel`/`fulfill`.
Returned objects are freshly built per call; mutating them cannot affect
stored state.

## Validation

- `sku`, `op_id`, `order_id`: must be `str` (`TypeError` otherwise) and
  non-empty without trimming (`ValueError` for `""`).
- `qty`: positive `int`, `bool` rejected (`TypeError` for wrong type,
  `ValueError` for `<= 0`).
- `items`: non-empty `dict` of `{sku: qty}` (`TypeError` if not a dict,
  `ValueError` if empty).
- `reservation_id`: same rules as `order_id`.
- `expires_at` / `now`: finite `int` or `float`, `bool` rejected
  (`TypeError` for wrong type, `ValueError` for `inf`/`nan`).

## Concurrency and durability

- Every write runs as one `BEGIN IMMEDIATE` transaction, so check-then-
  reserve for `place` is serialized by SQLite itself: concurrent placements
  can never oversell, and stock shortfalls surface as business
  `ValueError` instead of SQLite lock errors.
- Reads run in `BEGIN DEFERRED` transactions for consistent snapshots.
- Connections are short-lived (one per operation), 60s busy timeout, WAL
  journal and `synchronous=FULL`: multiple instances/threads/processes can
  safely share one database file and every operation is durably persisted.
- Failed operations roll back atomically; rebuilding `Inventory` on the
  same file keeps all history.

## CLI

```
python -m warehouse DB_PATH snapshot
```

Prints one line of JSON identical to `snapshot()` and exits 0. Any error
(argument, unknown command, bad path) is printed to stderr with a non-zero
exit code (2 for usage errors, 1 otherwise).

## Tests

```
python test_warehouse.py       # or: python -m unittest -v test_warehouse
python smoke.py
```

Tests create their databases only inside temporary directories; the
workspace never contains a database, cache, binary or lock file.
