# warehouse

Cross-module SQLite inventory and order system, Python 3.12 standard library only.

```python
from warehouse import Inventory
```

## Layout

- `warehouse/__init__.py` — public entry point, exports `Inventory`
- `warehouse/core.py` — business layer: the `Inventory` API
- `warehouse/db.py` — persistence layer: connections, schema, transaction helpers
- `warehouse/__main__.py` — CLI (`python -m warehouse`)
- `tests/` — unittest suite

## Install / requirements

No dependencies. Python 3.12 (standard library only). No network, no Git.

## Quick start

```python
from warehouse import Inventory

inv = Inventory("some/existing/dir/db.sqlite")  # parent directory must exist
inv.restock("sku-1", 10, "op-1")                # stock sku-1 = 10
inv.place("order-1", {"sku-1": 2})              # atomically deducts 2
inv.get_order("order-1")                        # {"state": "open", "items": {"sku-1": 2}}
inv.cancel("order-1")                           # open -> cancelled, stock returned
inv.fulfill("order-1")                          # ValueError (cancelled cannot fulfill)
inv.snapshot()                                  # {"stock": {...}, "orders": {...}}
```

Importing the module creates no files; the database file is created only by
`Inventory(db_path)`. Keep database files outside this workspace (tests use
`tempfile.TemporaryDirectory()`).

## API

`Inventory(db_path)` — `db_path` is `str` or `os.PathLike` pointing to a file
whose parent directory already exists.

| Method | Effect |
|---|---|
| `restock(sku, qty, op_id)` | Adds `qty` to available stock of `sku`. Idempotent per `op_id` with identical `sku`/`qty` (never adds twice, no matter what happened in between); same `op_id` with different content is `ValueError`. |
| `place(order_id, items)` | Atomically deducts all SKUs and creates an `open` order. Unknown SKUs count as stock 0; any shortage leaves stock and orders untouched. Idempotent per `order_id` with equal `items` (dict order irrelevant, even after cancel/fulfill); different `items` is `ValueError`. |
| `cancel(order_id)` | `open -> cancelled`, returns all items to stock. Repeated cancel is idempotent; cancelling a fulfilled order is `ValueError`. |
| `fulfill(order_id)` | `open -> fulfilled` (stock was already deducted at `place`). Repeated fulfill is idempotent; fulfilling a cancelled order is `ValueError`. |
| `get_order(order_id)` | Returns `{"state": "open\|cancelled\|fulfilled", "items": {sku: qty}}`. |
| `snapshot()` | Returns `{"stock": {sku: available_int}, "orders": {order_id: get_order(order_id)}}`, including 0-stock SKUs that were ever restocked. |

Returned objects are freshly built; mutating them never affects storage.

## Exceptions

| Condition | Exception |
|---|---|
| `sku` / `op_id` / `order_id` not `str` | `TypeError` |
| `qty` not `int`, or `bool` | `TypeError` |
| `items` not `dict` | `TypeError` |
| empty id string | `ValueError` |
| `qty <= 0`, empty `items` | `ValueError` |
| duplicate `op_id` / `order_id` with different content | `ValueError` |
| illegal state transition (cancel⇄fulfill) | `ValueError` |
| insufficient stock for `place` | `ValueError` |
| `get_order` / `cancel` / `fulfill` on unknown order | `KeyError` |

## CLI

```
python -m warehouse DB_PATH snapshot
```

On success prints exactly one line of JSON (same structure as `snapshot()`)
to stdout and exits 0. Any error (bad arguments, missing parent directory,
unreadable database) is printed to stderr with a non-zero exit code
(2 for usage errors, 1 otherwise).

## Concurrency

Every operation runs in its own SQLite transaction (`BEGIN IMMEDIATE`),
with `busy_timeout` plus retry so lock contention never surfaces as a
database error in place of a business `ValueError`. Multiple `Inventory`
instances and threads may share one database file; concurrent `place`
calls for different orders never oversell.

## Tests

```
python -m unittest discover -s tests
```

All tests run against temporary directories; nothing is written into the
workspace. Also verified by `python smoke.py` (do not modify it).
