#!/usr/bin/env python3
"""agentdiff 服务控制器: 懒启用——需要编排时再拉起, 用完可停。

  python ctl.py start   # 没起就拉起(加载 secrets.env), 就绪后自动开直播页
  python ctl.py stop    # 停掉服务进程
  python ctl.py status  # 健康/配置/最近 runs
  python ctl.py open    # 浏览器打开界面(自动锁定最近一场 run)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = "http://127.0.0.1:18096"


def _get(path: str, timeout: float = 4):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return json.loads(r.read().decode())


def up() -> bool:
    try:
        _get("/api/health", timeout=2)
        return True
    except Exception:
        return False


def start() -> None:
    if up():
        print("✓ 服务已在运行:", BASE)
    else:
        logf = open(os.path.join(HERE, "data", "ctl-service.log"), "ab")
        subprocess.Popen([sys.executable, "run.py", "--no-browser"],
                         cwd=HERE, stdout=logf, stderr=subprocess.STDOUT)
        for _ in range(60):
            if up():
                break
            time.sleep(0.5)
        print("✓ 服务已拉起:" if up() else "✗ 拉起失败(看 data/ctl-service.log)", BASE)
    try:
        st = _get("/api/setup")
        print(f"  配置就绪: {st['ready']} · Jev: {st['jev']} · 技能 {st['skills']} · "
              f"缺 key: {', '.join(st['missing_keys']) or '无'}")
    except Exception:
        pass
    open_page()


def stop() -> None:
    if not up():
        print("服务本来就没在跑")
        return
    r = subprocess.run(
        ["powershell", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
         "Where-Object { $_.CommandLine -like '*run.py*' } | "
         "ForEach-Object { Stop-Process -Id $_.ProcessId -Force; 'killed ' + $_.ProcessId }"],
        capture_output=True, text=True)
    out = (r.stdout or "").strip()
    print(out or "未找到 run.py 进程")
    print("✓ 已停止")


def open_page() -> None:
    try:
        runs = _get("/api/runs")["runs"]
        watch = f"#watch={runs[0]['run_id']}" if runs else ""
    except Exception:
        watch = ""
    webbrowser.open(f"{BASE}/{watch}")
    print("✓ 浏览器已打开直播页")


def status() -> None:
    if not up():
        print("✗ 服务未运行(ctl.py start 拉起)")
        return
    st = _get("/api/setup")
    runs = _get("/api/runs")["runs"]
    print(f"✓ {BASE} | 就绪 {st['ready']} | Jev {st['jev']} | 技能 {st['skills']} | "
          f"缺 key: {', '.join(st['missing_keys']) or '无'}")
    for r in runs[:5]:
        print(f"  {r['run_id'][-12:]} {r['status']} {r.get('template') or 'auto'}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    {"start": start, "stop": stop, "status": status, "open": open_page}.get(
        cmd, lambda: print("用法: python ctl.py start|stop|status|open"))()
