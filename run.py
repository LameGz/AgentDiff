#!/usr/bin/env python3
"""agentdiff 一键启动器。

  python run.py                # 默认 127.0.0.1:18096
  python run.py --port 9000

克隆到本地后的完整流程:
  1) pip install -r requirements.txt
  2) python run.py                 ← 本脚本: 依赖检查 → 起服务 → 打印连接信息
  3) 打印的 /api/setup 会告诉你缺哪些 key(环境变量或设置页从目录添加)
  4) ready 后: 网页一句话需求, 或任何 agent 按 skills/agentdiff/SKILL.md 调接口
"""
from __future__ import annotations

import importlib.util
import os
import sys

from app.env import set_default

PORT = 18096
if "--port" in sys.argv:
    PORT = int(sys.argv[sys.argv.index("--port") + 1])

REQUIRED = ("fastapi", "uvicorn", "yaml", "sse_starlette")


def _missing() -> list[str]:
    mods = {"fastapi": "fastapi", "uvicorn": "uvicorn", "yaml": "pyyaml",
            "sse_starlette": "sse-starlette"}
    return [mods[m] for m in REQUIRED if importlib.util.find_spec(m) is None]


def _load_secrets(here: str) -> int:
    """加载密钥到进程环境; 真环境变量优先(走 app.secrets 供给层)。

    之前 key 只活在启动者的 shell 会话里——换个终端重启服务就全丢。
    现在落到本机文件(不进仓库), 重启/换人/换终端都不再裸奔。

    解析/来源分层/错误分类全在 app/secrets.py(hermes 供给契约: 只读、启动时、
    同步、永不 raise、永不交互); 这里只做灌入: resolve() 每把 key 逐个
    os.environ.setdefault——行为与旧版逐行解析等价。返回新灌入的把数(未用)。
    """
    from app.secrets import resolve  # app/__init__ 为空 + 纯 stdlib, 先于依赖检查也安全
    n = 0
    for k, v in resolve(here).items():
        if os.environ.setdefault(k, v) is None:
            n += 1
    return n


def main() -> None:
    here = os.path.dirname(os.path.abspath(__file__))
    set_default("DATA", os.path.join(here, "data"))
    set_default("CONFIG", os.path.join(here, "config.yaml"))
    os.chdir(here)
    _load_secrets(here)

    missing = _missing()
    if missing:
        print("✗ 缺依赖:", ", ".join(missing))
        print("  先执行: pip install -r requirements.txt")
        sys.exit(2)

    import urllib.request

    import uvicorn
    from app.server import app

    base = f"http://127.0.0.1:{PORT}"
    print(flush=True)
    print("  AgentDiff · 项目协作工作台", flush=True)
    print("  " + "─" * 46, flush=True)
    print(f"  服务      {base}", flush=True)
    print(f"  界面      {base}/", flush=True)
    print(f"  接口文档  {base}/docs        ← FastAPI/OpenAPI, 全部端点可试", flush=True)
    print(f"  部署引导  {base}/api/setup    ← 缺哪些 key, 一目了然", flush=True)
    print("  agent 接入  skills/agentdiff/SKILL.md (zcode/codex/claude 通用)", flush=True)
    from app.secrets import report as _secrets_report
    for _ln in _secrets_report(here).splitlines():  # 密钥供给摘要: 来源数/把数/缺哪些
        print("  " + _ln, flush=True)
    print("  " + "─" * 46, flush=True)

    # 起服务后探针一次 setup, 把缺 key 直接说在启动横幅里
    import threading
    t = threading.Thread(target=lambda: uvicorn.run(
        app, host="127.0.0.1", port=PORT, log_level="warning"), daemon=True)
    t.start()
    import json
    import time
    for _ in range(40):
        try:
            with urllib.request.urlopen(f"{base}/api/setup", timeout=2) as r:
                st = json.loads(r.read().decode())
            break
        except Exception:
            time.sleep(0.25)
    else:
        st = None
    # 客户端式启动: 直接唤醒 web 页面(--no-browser 关掉)
    if "--no-browser" not in sys.argv:
        import webbrowser
        try:
            webbrowser.open(base + "/")
        except Exception:
            pass
    if st:
        if st["ready"]:
            print(f"  ✓ 连接成功 · 配置就绪 · 技能 {st['skills']} · "
                  f"Jev 决策模型 {'✓' if st['jev'] else '未配(可选)'}")
            print("  ▶ 现在就可以: 网页一句话需求, 或 POST /api/run")
        else:
            print(f"  ⚠ 服务已起, 但 {st['hint']}")
            print("    填好后无需重启——保存即生效, 重试 /api/setup 看 ready:true")
    print(flush=True)
    try:
        while t.is_alive():
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
