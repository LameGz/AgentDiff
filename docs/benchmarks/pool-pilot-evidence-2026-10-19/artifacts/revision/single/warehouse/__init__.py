"""SQLite-backed inventory and order management.

Importing this package has no side effects and creates no files; databases
are created only when :class:`Inventory` is instantiated with a path.
"""
from .store import Inventory

__all__ = ["Inventory"]
