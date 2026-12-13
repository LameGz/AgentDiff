"""Command line interface: ``python -m warehouse DB_PATH snapshot``."""

import json
import sys

from .service import Inventory

USAGE = "usage: python -m warehouse DB_PATH snapshot"


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or argv[1] != "snapshot":
        print(USAGE, file=sys.stderr)
        return 2
    db_path, command = argv
    try:
        result = Inventory(db_path).snapshot()
    except Exception as exc:  # CLI boundary: report, never traceback.
        print("error: %s" % exc, file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
