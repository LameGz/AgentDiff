"""Command-line interface: ``python -m warehouse DB_PATH snapshot``.

Success writes exactly one line of JSON to stdout and exits 0; any error
goes to stderr with a non-zero exit code.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .store import Inventory

USAGE = "usage: python -m warehouse DB_PATH snapshot"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print(USAGE, file=sys.stderr)
        return 2
    db_path, command = args
    if command != "snapshot":
        print("unknown command: %r" % command, file=sys.stderr)
        return 2
    if not Path(db_path).is_file():
        print("database not found: %s" % db_path, file=sys.stderr)
        return 1
    inventory = None
    try:
        inventory = Inventory(db_path)
        result = inventory.snapshot()
    except Exception as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    finally:
        if inventory is not None:
            inventory.close()
    # ASCII-only JSON stays correct regardless of the console's encoding.
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
