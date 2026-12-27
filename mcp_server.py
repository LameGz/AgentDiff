#!/usr/bin/env python3
"""Compatibility shim for legacy `python <repo>/mcp_server.py` MCP registration."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.mcp import main  # noqa: E402

if __name__ == "__main__":
    main()
