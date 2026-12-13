"""Module entry point so ``python -m warehouse DB_PATH snapshot`` works."""

from __future__ import annotations

import sys

from warehouse.cli import main

if __name__ == "__main__":
    sys.exit(main())
