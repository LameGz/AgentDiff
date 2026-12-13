"""Command line interface: ``python -m warehouse DB_PATH snapshot``.

Prints the snapshot as a single-line JSON document on stdout (exit code 0).
Usage errors and business errors are reported on stderr with a non-zero
exit code.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence

from warehouse import Inventory

USAGE = "usage: python -m warehouse DB_PATH snapshot"


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print(USAGE, file=sys.stderr)
        return 2
    db_path, command = args
    if command != "snapshot":
        print(USAGE, file=sys.stderr)
        return 2
    try:
        snapshot = Inventory(db_path).snapshot()
    except KeyError as exc:
        print(f"error: unknown order key {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(snapshot))
    return 0
