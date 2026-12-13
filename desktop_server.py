#!/usr/bin/env python3
"""agentdiff 桌面版服务入口(PyInstaller sidecar)。

与 run.py 的差异——桌面应用的一切状态放用户目录:
  数据/配置/密钥  %APPDATA%/agentdiff/{data,config.yaml,secrets.env}
  网页资源        打包内嵌(--add-data web/out → _MEIPASS/web/out, server.py
                  的 ../web/out 相对路径在 PyInstaller 下恰好解析到这里)
密钥供给顺序: 真环境变量 > %APPDATA%/agentdiff/secrets.env > 打包时随包的
secrets.env(个人项目自用, key 本就在本机)。
"""
from __future__ import annotations

import os
import sys

from app.env import set_default, setting


def main() -> None:
    from app.paths import user_home
    user_dir = user_home()
    os.makedirs(user_dir, exist_ok=True)
    os.makedirs(os.path.join(user_dir, "data"), exist_ok=True)

    port = setting("PORT", "18096")
    set_default("DATA", os.path.join(user_dir, "data"))
    config = set_default("CONFIG", os.path.join(user_dir, "config.yaml"))
    if not os.path.exists(config):
        # 首启: 拷贝打包内 config.yaml 作为用户配置底版
        bundled_cfg = os.path.join(_base(), "config.yaml")
        if os.path.exists(bundled_cfg):
            import shutil
            shutil.copyfile(bundled_cfg, config)

    # 密钥: 用户目录 secrets.env 优先, 打包内 secrets.env 兜底
    from app.secrets import resolve
    for base in (user_dir, _base()):
        for k, v in resolve(base).items():
            os.environ.setdefault(k, v)

    import uvicorn
    from app.server import app

    uvicorn.run(app, host="127.0.0.1", port=int(port), log_level="warning")


def _base() -> str:
    """PyInstaller onedir: exe 所在目录; onefile/开发: 本文件所在目录。"""
    if getattr(sys, "frozen", False):
        return sys._MEIPASS  # noqa: SLF001 — PyInstaller 解包根
    return os.path.dirname(os.path.abspath(__file__))


if __name__ == "__main__":
    main()
