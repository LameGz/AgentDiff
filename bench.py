# -*- coding: utf-8 -*-
"""判决实验 v2: 单 Agent 一把梭 vs agentdiff 编排 —— 同一任务, 量化对比。

修正 v1 的两个坑:
  1) 单调用也采集 usage(接事件流)
  2) 编排组的技能库补上可派遣的技能(空库时主脑没法派, planned=[] 是诚实结果)
  3) Jev 用真端点(OpenRouter systemone / TypeSafe)
"""
import json
import os
import sys
import time

sys.path.insert(0, ".")
from app import events, skills  # noqa: E402
from app.orchestrator import Runner  # noqa: E402
from app.router import Router, load_providers  # noqa: E402

DATA = os.path.abspath("./data/bench2-" + time.strftime("%Y%m%dT%H%M%S"))
os.makedirs(DATA, exist_ok=True)

REQUIREMENT = "给街角花店做一份 8 页的发布会 PPT 文案(产品: 春日新品系列花束)。"
ANCHORS = {
    "春日/春天氛围": ["春日", "春天", "春季"],
    "新品花束": ["新品", "花束"],
    "价格/定价": ["价格", "定价", "¥", "元"],
    "花店定位/品牌": ["花店", "街角", "品牌", "定位"],
    "活动/发布会节奏": ["发布会", "活动", "节奏", "环节"],
    "团队/分工": ["团队", "分工", "负责人"],
    "问答/Q&A": ["问答", "Q&A", "答疑", "提问"],
    "结尾/收尾": ["结尾", "收尾", "总结", "结束"],
}

# 判决实验给编排组一个能派的技能库(现实里这些是攒出来的)
SKILLS_FOR_BENCH = [
    {"id": "visual-gen", "name": "视觉出图", "cat": "交付", "role": "worker",
     "provider": "image-gen", "mode": "call",
     "task": "把视觉需求转成出图 prompt 并生成封面/示意图。",
     "system": "你是视觉设计师。把视觉需求转成一句高质量出图 prompt, 交给出图模型。"},
    {"id": "copywrite", "name": "文案撰写", "cat": "交付", "role": "worker", "mode": "call",
     "task": "撰写 PPT 每页的标题与要点文案。",
     "system": "你是文案撰稿人。写 PPT 每页的标题+要点, 简洁有钩子。"},
    {"id": "assemble", "name": "汇总编排", "cat": "交付", "role": "worker", "mode": "call",
     "task": "把各部分汇总成完整 PPT 大纲。",
     "system": "你是发布会 PPT 总编。汇总视觉与文案, 输出完整大纲。"},
]


def grade(text: str) -> dict:
    hits = {k: any(m in text for m in marks) for k, marks in ANCHORS.items()}
    n = sum(1 for v in hits.values() if v)
    return {"hits": n, "total": len(ANCHORS), "rate": round(n / len(ANCHORS), 2),
            "detail": hits}


def usage_from_events(rd: str) -> dict:
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0}
    ev_path = os.path.join(rd, "events.jsonl")
    if not os.path.exists(ev_path):
        return usage
    with open(ev_path, encoding="utf-8") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get("type") == "model.call":
                u = e.get("usage") or {}
                usage["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
                usage["completion_tokens"] += int(u.get("completion_tokens") or 0)
                usage["reasoning_tokens"] += int(u.get("reasoning_tokens") or 0)
    return usage


def run_case(tag: str, runner_fn) -> dict:
    rd = events.runs_dir(DATA, tag)
    t0 = time.time()
    result_text = runner_fn(rd)
    elapsed = round(time.time() - t0, 1)
    usage = usage_from_events(rd)
    g = grade(result_text)
    return {"tag": tag, "elapsed_s": elapsed, "usage": usage,
            "result_chars": len(result_text), "grade": g,
            "result_preview": result_text[:600]}


def main():
    router = Router(load_providers())
    skills.save_skills(DATA, {s["id"]: s for s in SKILLS_FOR_BENCH})

    # ── A: 单 Agent 一把梭(重档) ──
    def one_shot(rd):
        prov = router.providers["glm-deep"]  # 显式钉主脑档(pick 的角色红线是给编排用的安全边界)
        return router.call(
            prov,
            system="你是发布会 PPT 总编。",
            user=f"[需求]\n{REQUIREMENT}\n\n直接输出 8 页 PPT 大纲, 每页: 标题+3 个要点。",
            on_event=lambda e: events.emit(DATA, rd, e.pop("type"), **e),
        )
    out_a = run_case("a-one-shot", one_shot)

    # ── B: agentdiff 编排(auto-plan, 技能库已就位) ──
    runner = Runner(DATA, router, "./templates")
    rid = runner.start_auto(REQUIREMENT)
    state_path = os.path.join(DATA, "runs", rid, "state.json")
    for _ in range(600):
        try:
            st = json.load(open(state_path, encoding="utf-8"))
            if st.get("status") in ("completed", "failed"):
                break
        except Exception:
            pass
        time.sleep(0.5)
    rd_b = os.path.join(DATA, "runs", rid)
    result_b = ""
    p = os.path.join(rd_b, "result.md")
    if os.path.exists(p):
        result_b = open(p, encoding="utf-8").read()
    out_b = {"tag": "b-agentdiff", "run_id": rid,
             "elapsed_s": None, "usage": usage_from_events(rd_b),
             "result_chars": len(result_b), "grade": grade(result_b),
             "result_preview": result_b[:600]}

    # ── C: 控制组(编排骨架但不打回不注入, 纯 tier 路由) ──
    def control(rd):
        prov = router.providers["glm-deep"]
        return router.call(prov,
                           system="你是发布会 PPT 总编。",
                           user=f"[需求]\n{REQUIREMENT}\n\n直接输出 8 页大纲。",
                           on_event=lambda e: events.emit(DATA, rd, e.pop("type"), **e))
    out_c = run_case("c-control", control)

    results = {"requirement": REQUIREMENT, "data_dir": DATA,
               "skills_library": [s["id"] for s in SKILLS_FOR_BENCH],
               "cases": [out_a, out_b, out_c]}
    out_path = os.path.join(DATA, "bench-results.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=1)

    print()
    print("=" * 78)
    print("判决实验 v2: " + REQUIREMENT)
    print("(编排组技能库: " + ", ".join(s["id"] for s in SKILLS_FOR_BENCH) + ")")
    print("=" * 78)
    for c in results["cases"]:
        u = c.get("usage") or {}
        print(f"\n[{c['tag']}]")
        print(f"  耗时 {c['elapsed_s']}s · 产物 {c['result_chars']} 字")
        print(f"  token: prompt {u.get('prompt_tokens',0)} · completion "
              f"{u.get('completion_tokens',0)} · reasoning {u.get('reasoning_tokens',0)}")
        g = c["grade"]
        print(f"  正确率: {g['hits']}/{g['total']} ({g['rate']*100:.0f}%)")
        print(f"  命中: {','.join(k for k,v in g['detail'].items() if v) or '无'}")
        print(f"  未命中: {','.join(k for k,v in g['detail'].items() if not v) or '无'}")
        if c["tag"] == "b-agentdiff":
            print(f"  run: {c['run_id']}")
    print("\n完整数据: " + out_path)


if __name__ == "__main__":
    main()
