"""Command line interface: python -m warehouse DB_PATH snapshot."""

import json
import sys

from .core import Inventory


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or argv[1] != "snapshot":
        print("usage: python -m warehouse DB_PATH snapshot", file=sys.stderr)
        return 2
    try:
        inventory = Inventory(argv[0])
        result = inventory.snapshot()
    except Exception as exc:
        print("%s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
