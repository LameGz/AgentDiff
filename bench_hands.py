# -*- coding: utf-8 -*-
"""动手判决实验: 编排(真写码+真自测) vs 一把梭(只能输出文本)。

任务: 写一个目录统计 CLI 工具并自测跑通。
  A 组一把梭: 强档模型产出代码文本——没有手, 不能落盘不能验证。
  B 组编排: spec(规划) → execute(opencode-exec 真写文件真跑自测) → review(验收)。
量化: 产物是否真实存在 / 自测是否真通过 / token / 耗时 / 成本。
"""
import json
import os
import sys
import time

sys.path.insert(0, ".")
from app import events  # noqa: E402
from app.orchestrator import Runner  # noqa: E402
from app.router import Router, load_providers  # noqa: E402

BASE = os.path.abspath(".")
DATA = os.path.abspath("./data/benchhands-" + time.strftime("%Y%m%dT%H%M%S"))
SANDBOX = os.path.join(DATA, "sandbox")
os.makedirs(SANDBOX, exist_ok=True)

REQ = ("在当前目录写一个 Python 命令行工具 stat.py: 统计指定目录下各扩展名文件的"
       "数量与总大小, 输出 Markdown 表格, 支持递归子目录、--no-recursive、"
       "--sort {size,count}、--top N、--no-total; 退出码: 0 成功/2 参数错误/3 目录不存在。"
       "再写 selftest.py 构造固定夹具自测统计口径, 运行它直到全部通过。"
       "最后只输出: 创建的文件清单 + 自测结果摘要。")

ANCHORS = {"argparse": ["argparse"], "递归": ["递归", "recursive", "os.walk"],
           "markdown表": ["|", "扩展名"], "退出码": ["exit", "退出码"],
           "排序": ["sort", "排序"]}

TPL = {"name": "bench-hands", "title": "动手判决", "max_rework": 2, "jev": False,
       "steps": [
           {"id": "spec", "title": "技术方案", "kind": "prompt", "role": "planner",
            "system": "你是系统架构师。把需求拆成最小实现方案: 文件清单/关键设计/验收口径。400字内。"},
           {"id": "execute", "title": "真实写码+自测", "kind": "prompt", "role": "worker",
            "provider": "opencode-exec",
            "system": "你是执行工程师(带工具能力)。按方案在当前目录实现并自测到通过。"},
           {"id": "review", "title": "验收审查", "kind": "review", "role": "reviewer",
            "needs": ["spec", "execute"],
            "system": "你是验收审查员。审查执行报告: 文件是否真的创建/自测是否真的通过/口径是否覆盖需求。有硬伤末尾单独一行输出 ⟦rework:execute⟧。"}]}


def grade_text(t: str) -> dict:
    return {k: any(m in t for m in v) for k, v in ANCHORS.items()}


def usage_of(rd: str) -> dict:
    u = {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0}
    p = os.path.join(rd, "events.jsonl")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get("type") == "model.call":
                uu = e.get("usage") or {}
                for k in u:
                    u[k] += int(uu.get(k) or 0)
    return u


def main():
    router = Router(load_providers())
    results = {}

    # ── A: 一把梭(强档)——只能输出文本, 没有手 ──
    rd = events.runs_dir(DATA, "a-one-shot")
    t0 = time.time()
    out_a = router.call(router.providers["deepseek-pro"],
                        system="你是资深工程师。",
                        user=f"[任务]\n{REQ}\n\n直接输出完整代码。",
                        on_event=lambda e: events.emit(DATA, rd, e.pop("type"), **e))
    el_a = round(time.time() - t0, 1)
    open(os.path.join(rd, "answer.md"), "w", encoding="utf-8").write(out_a)
    results["a"] = {"elapsed_s": el_a, "chars": len(out_a),
                    "usage": usage_of(rd), "anchors": grade_text(out_a),
                    "files_written": [], "tests_passed": None}

    # ── B: 编排(真写码真自测) ──
    os.chdir(SANDBOX)  # 执行器在当前目录干活 → 沙箱隔离
    runner = Runner(DATA, router, "./templates")
    rid = runner.start_flow(TPL["steps"], REQ, "动手判决")
    sp = os.path.join(DATA, "runs", rid, "state.json")
    for _ in range(1800):
        try:
            st = json.load(open(sp, encoding="utf-8"))
            if st.get("status") in ("completed", "failed"):
                break
        except Exception:
            pass
        time.sleep(0.5)
    os.chdir(BASE)
    rb = os.path.join(DATA, "runs", rid)
    evs = [json.loads(l) for l in open(rb + "/events.jsonl", encoding="utf-8")]
    files = sorted(os.listdir(SANDBOX))
    # 真·验收: 我们自己跑一遍自测
    tests_passed = None
    import subprocess
    if "selftest.py" in files:
        rp = subprocess.run([sys.executable, "selftest.py"], cwd=SANDBOX,
                            capture_output=True, timeout=120)
        tests_passed = rp.returncode == 0
    results["b"] = {"run_id": rid, "status": st.get("status"),
                    "usage": usage_of(rb),
                    "files_written": files, "tests_passed": tests_passed,
                    "reworks": sum(1 for e in evs if e.get("type") == "step.rework"),
                    "report_chars": sum(e.get("chars") or 0 for e in evs
                                        if e.get("type") == "step.completed")}

    # ── 输出 ──
    print()
    print("=" * 76)
    print("动手判决: 写目录统计工具并自测跑通")
    print("=" * 76)
    a, b = results["a"], results["b"]
    ua, ub = a["usage"], b["usage"]
    print(f"\n[A 一把梭 glm-5.3] {a['elapsed_s']}s · 文本 {a['chars']} 字 · "
          f"落盘文件: 无(没有手) · 自测: 无法验证")
    print(f"  token: in {ua['prompt_tokens']} out {ua['completion_tokens']} 思考 {ua['reasoning_tokens']}")
    print(f"  文本锚点: {[k for k, v in a['anchors'].items() if v]}")
    print(f"\n[B 编排 spec→opencode 执行→验收] 状态 {b['status']} · 打回 {b['reworks']} 次")
    print(f"  落盘文件: {b['files_written']}")
    print(f"  我们复跑自测: {'✓ 通过' if b['tests_passed'] else ('✗ 未过' if b['tests_passed'] is False else '无自测文件')}")
    print(f"  token: in {ub['prompt_tokens']} out {ub['completion_tokens']} 思考 {ub['reasoning_tokens']}")
    out_path = os.path.join(DATA, "bench-results.json")
    json.dump(results, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n完整数据: " + out_path)


if __name__ == "__main__":
    main()
