#!/usr/bin/env python3
"""兼容薄壳: 旧注册(`python <repo>/mcp_server.py`)的入口, 实现已搬进 app/mcp.py。

新接入推荐 uvx 一行(无需 clone 仓库), 见 app/mcp.py 模块 docstring 或 README。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 源码态: repo 根进 sys.path

from app.mcp import main  # noqa: E402

if __name__ == "__main__":
    main()
