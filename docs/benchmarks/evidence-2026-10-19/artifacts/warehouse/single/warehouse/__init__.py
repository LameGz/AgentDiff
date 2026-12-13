"""Cross-module SQLite warehouse: stock + order management.

Public entry point::

    from warehouse import Inventory

Importing this package performs no I/O and creates no files; the database
file is only created when :class:`warehouse.service.Inventory` is
instantiated with an explicit path.
"""

from .service import Inventory

__all__ = ["Inventory"]
