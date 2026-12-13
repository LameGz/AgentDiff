#!/usr/bin/env python3
"""agentdiff CLI：
  python cli.py run  <template> "<需求一句话>"   → 触发(打印 run_id, 默认服务地址)
  python cli.py watch <run_id>                  → 终端实时树(复刻 agentdiff 截图体验)
  python cli.py result <run_id>                 → 拉取交付包
  python cli.py revise <run_id> <step> "<意见>" → 工作层二次修改(低档模型修订, 不重跑全链)
环境变量: AGENTDIFF_URL(默认 http://127.0.0.1:18096)
"""
from __future__ import annotations

import json
import sys
import urllib.request

from app.env import setting

BASE = setting("URL", "http://127.0.0.1:18096").rstrip("/")


def _post(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get(path: str) -> str:
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return resp.read().decode("utf-8")


def cmd_run(template: str, requirement: str) -> None:
    out = _post("/api/run", {"template": template, "requirement": requirement})
    print(f"run_id: {out['run_id']}")
    print(f"watch:  python cli.py watch {out['run_id']}")


def cmd_result(run_id: str) -> None:
    print(_get(f"/api/runs/{run_id}/result"))


def cmd_revise(run_id: str, step: str, instruction: str, propagate: bool = False) -> None:
    out = _post(f"/api/runs/{run_id}/revise",
                {"step": step, "instruction": instruction, "propagate": propagate})
    print(f"修订中: {out['revising']} (档位 {out['tier']})")
    print(f"watch:  python cli.py watch {run_id}")


def cmd_watch(run_id: str) -> None:
    import sseclient  # pip install sseclient-py; 无则回退轮询

    class _Ev:  # sseclient 只需要 .data
        def __init__(self, data: str):
            self.data = data

    with urllib.request.urlopen(f"{BASE}/api/events/{run_id}", timeout=None) as resp:
        client = sseclient.SSEClient(resp)
        steps: list[str] = []
        done: set[str] = set()
        running: str | None = None
        calls = 0
        secs = 0.0
        for event in client.events():
            d = json.loads(event.data)
            t = d.get("type", "")
            if t == "run.started":
                steps = d.get("steps", [])
                print(f"▶ {d.get('template')}  ({run_id})")
            elif t == "step.started":
                running = d["step"]
                _render(steps, done, running, calls, secs)
            elif t == "step.completed":
                done.add(d["step"])
                calls += 1
                secs += float(d.get("latency_s", 0) or 0)
                running = None
                _render(steps, done, running, calls, secs)
            elif t == "model.call":
                calls += 1
                secs += float(d.get("latency_s", 0) or 0)
            elif t == "run.completed":
                print(f"\n✅ 完成 · 交付包 {d.get('chars')} 字 → GET /api/runs/{run_id}/result")
                break
            elif t == "run.failed":
                print(f"\n❌ {d.get('error')}")
                break


def _render(steps: list[str], done: set[str], running: str | None, calls: int, secs: float) -> None:
    bar = "─" * 40
    lines = []
    for sid in steps:
        if sid in done:
            lines.append(f"  ├─ ✓ {sid}")
        elif sid == running:
            lines.append(f"  ├─ … {sid}  运行中")
        else:
            lines.append(f"  ├─   {sid}")
    lines.append(f"  └─ 模型调用 {calls} 次 · {secs:.0f}s")
    sys.stdout.write("\r\033[K\033[A" * 60 + "\n".join([bar] + lines) + "\n")
    sys.stdout.flush()


def main() -> None:
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    cmd, arg = sys.argv[1], sys.argv[2]
    if cmd == "run":
        cmd_run(arg, sys.argv[3] if len(sys.argv) > 3 else "")
    elif cmd == "watch":
        cmd_watch(arg)
    elif cmd == "result":
        cmd_result(arg)
    elif cmd == "revise":
        if len(sys.argv) < 5:
            print(__doc__)
            sys.exit(2)
        cmd_revise(arg, sys.argv[3], sys.argv[4],
                   propagate="--propagate" in sys.argv[5:])
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
