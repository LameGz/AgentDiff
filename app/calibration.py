"""校准聚合器: 从事件流统计"Jev 决策 → 真实结果"的成功率,为阈值定标提供数据。

这是 orchestrator 里两个常数的**数据依据来源**(本文件的 docstring 就是它们
的出处说明,改常数前先来这里跑一遍):

    JEV_CONF_FLOOR  = 0.7   # fork 层 sharp/split 分界线(研判置信度低于此→判断本身升档重判)
    JEV_SKILL_FLOOR = 0.8   # 技能路由 sharp 线(p≥此值 Jev 直派,split 才轮到主模型自选)

这两个数目前是拍的常数,没有任何"决策后成功率"的统计回路。方法论要求:
用带结果的真实样本画 p-成功率曲线,从数据定阈值。本模块就是那条回路的
离线侧——扫 {data_base}/runs/*/events.jsonl,把每条"Jev 做出的决策"与同
run 内的下游结果配对,按 p 分桶统计成功率,给出建议阈值。样本攒够之后,
常数该不该动、往哪动,以这里跑出的曲线为准;在那之前,0.7/0.8 只是占位。

什么算"Jev 做出的决策"(三类,判定标准全部白盒、逐事件可查):
  1. step.routed     且 by=="jev"              → Jev 步骤级派活,   p 取事件的 p
  2. skill.activated 且 routed_by=="jev"       → Jev 技能直派,     p 取事件的 p
  3. jev.note        且 provider 以 "jev" 开头 → Jev 决策模型定档, p 取 confidence
     定档是 run 级决策,step 记 None;provider 带 "jev" 前缀说明是决策模型本尊
     判的(split 后兜底重判的记 demo-planner-* 之类,不算 Jev 决策)。
  事件里没有数值 p 的一律跳过(旧版本事件/主模型派遣)——没有 p 就进不了曲线。

结果怎么配对(在同一 run 的事件序列里,决策事件之后找该 step 的结果):
  失败: 存在 step.escalated / step.rework(指向该 step) / step.failed / run.failed
  成功: 否则存在该 step 的 step.completed
  都没有: 未定,不计入统计(复盘不能靠猜)。
  失败优先的说明: 编排器的真实事件序是 step.completed 先落、step.tests/
  step.rework 后落(自测不过/审查打回都发生在 completed 之后)。若按
  "先到先得"配对,打回会被 completed 掩盖,低置信决策常被打回这件事
  曲线就看不出来了——所以只要决策后出现失败信号即记失败,宁可保守:
  成功率被低估只会把建议阈值往高处推,方向安全。定档(jev.note)是 run 级
  决策,结果只看 run.completed(成功) / run.failed(失败)。

用法:
    python -m app.calibration            # 扫默认数据根 data/
    python -m app.calibration --data xx  # 扫指定数据根

纯 stdlib,零第三方依赖;scan() 返回纯 JSON 兼容结构,可直接喂图表脚本。
"""
from __future__ import annotations

import argparse
import json
import os

# ── 与现常数对照的分组线(要对比"假如阈值是 X",改这里即可) ──
SHARP_LINE = 0.8    # 对照 orchestrator.JEV_SKILL_FLOOR: p≥0.8 记 sharp
SPLIT_FLOOR = 0.5   # split 带下界: 0.5≤p<0.8 记 split(低于 0.5 的样本计入 decisions 但不入组)

# ── p 分桶边界(左闭右开;末桶上界取 1.01 是为了把 p=1.0 收进来) ──
BUCKET_EDGES = (0.5, 0.6, 0.7, 0.8, 0.9, 1.01)

GOAL_RATE = 0.9     # 建议阈值规则: 从低到高第一个成功率≥0.9 的桶,取其下界
MIN_SAMPLE = 10     # CLI 人读报告的"样本充足线",低于此只提示继续积累,不建议动阈值


def _read_events(path: str) -> list[dict]:
    """读一个 events.jsonl,坏行跳过(与 app.events.replay 同款容错)。"""
    events = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
            except ValueError:
                continue
            if isinstance(evt, dict):
                events.append(evt)
    return events


def _as_decision(evt: dict) -> dict | None:
    """判定一条事件是不是"Jev 做出的决策",是则拆出 (step, p, kind)。

    三类判定标准见模块 docstring;没有数值 p 的一律返回 None(进不了曲线)。
    kind: route=步骤级派活 / skill=技能直派 / tier=run 级定档。
    """
    etype = evt.get("type")
    p = None
    kind = None
    step = None
    if etype == "step.routed" and evt.get("by") == "jev":
        p, kind, step = evt.get("p"), "route", evt.get("step")
    elif etype == "skill.activated" and evt.get("routed_by") == "jev":
        p, kind, step = evt.get("p"), "skill", evt.get("step")
    elif etype == "jev.note" and str(evt.get("provider") or "").startswith("jev"):
        p, kind, step = evt.get("confidence"), "tier", None  # 定档是 run 级决策
    if kind is None or not isinstance(p, (int, float)) or isinstance(p, bool):
        return None
    return {"step": step, "p": float(p), "kind": kind}


def _outcome(events: list[dict], idx: int, dec: dict) -> bool | None:
    """在决策事件(idx)之后扫同 run 的剩余事件,找该决策的结果。

    失败优先: 决策后出现 step.escalated / step.rework(指向该 step) /
    step.failed / run.failed 任一 → False;否则出现该 step 的 step.completed
    → True;到流结束都没有 → None(未定,不计入)。
    step 为 None(run 级定档)时只看 run.completed / run.failed。
    """
    step = dec["step"]
    completed = False
    for evt in events[idx + 1:]:
        etype = evt.get("type")
        if step is None:
            # run 级定档: 整场 run 的成败就是这次定档的结果
            if etype == "run.failed":
                return False
            if etype == "run.completed":
                return True
            continue
        if etype in ("step.escalated", "step.failed") and evt.get("step") == step:
            return False
        if etype == "step.rework" and evt.get("step") == step:
            return False  # 打回(指向该 step)说明产出没过关,记失败
        if etype == "run.failed":
            return False   # run 级失败是所有未定局步骤的兜底结果
        if etype == "step.completed" and evt.get("step") == step:
            completed = True  # 不立即返回: 后面可能还有失败信号(失败优先)
    return True if completed else None


def _stat(samples: list[dict]) -> dict:
    """一组样本的成功率: {"total": n, "ok": y, "rate": z}。空组 rate 为 None。"""
    total = len(samples)
    ok = sum(1 for s in samples if s["ok"])
    return {"total": total, "ok": ok,
            "rate": round(ok / total, 3) if total else None}


def _suggested(buckets: list[dict]) -> dict:
    """从低到高找第一个成功率≥GOAL_RATE 的桶,取其下界作为建议阈值。

    没有达标桶 → threshold 为 None: 数据不支持动阈值,维持现值继续积累。
    """
    for b in buckets:
        if b["total"] > 0 and b["rate"] is not None and b["rate"] >= GOAL_RATE:
            lo = b["range"].strip("[").split(",")[0]
            return {"threshold": float(lo),
                    "reason": (f"自 {b['range']} 桶起成功率首次达标(≥{GOAL_RATE:g},"
                               f" 实测 {b['ok']}/{b['total']}={b['rate']:.0%}),"
                               f"建议 sharp 线定在 {lo}")}
    return {"threshold": None,
            "reason": f"没有任何桶成功率≥{GOAL_RATE:g},数据还不足以建议新阈值,"
                      "阈值维持现值(0.7/0.8),继续积累样本"}


def scan(data_base: str = "data") -> dict:
    """扫 {data_base}/runs/*/events.jsonl,统计 Jev 决策的 p-成功率曲线。

    返回(纯 JSON 兼容):
      decisions  计入统计的"决策-结果"配对样本数(未定局的不算)
      runs       扫过的 run 目录数(有 events.jsonl 的)
      undecided  有决策但直到流结束没有终局事件、未计入的数量
      sharp/split按现阈值的对照组: sharp=p≥0.8, split=0.5≤p<0.8,
                 各 {"total","ok","rate"}(对照 JEV_SKILL_FLOOR / JEV_CONF_FLOOR)
      buckets    p 分桶 [0.5,0.6)…[0.9,1.01),每桶 {"range","total","ok","rate"}
      by_kind    按 kind(route/skill/tier)细分的同款统计,供后续切片
      suggested  {"threshold": float|None, "reason": 一行中文理由}
    """
    runs_root = os.path.join(data_base, "runs")
    resolved: list[dict] = []   # 计入统计的样本: {"p","kind","ok"}
    undecided = 0               # 有决策但无终局事件的数量
    runs = 0                    # 扫过的 run 数

    if os.path.isdir(runs_root):
        for run_id in sorted(os.listdir(runs_root)):
            path = os.path.join(runs_root, run_id, "events.jsonl")
            if not os.path.isfile(path):
                continue
            runs += 1
            try:
                events = _read_events(path)
            except OSError:
                continue
            for idx, evt in enumerate(events):
                dec = _as_decision(evt)
                if dec is None:
                    continue
                ok = _outcome(events, idx, dec)
                if ok is None:
                    undecided += 1
                    continue
                resolved.append({"p": dec["p"], "kind": dec["kind"], "ok": ok})

    # 对照组: 按现阈值分组(sharp/split),低于 split 下界的样本不入组
    sharp = _stat([s for s in resolved if s["p"] >= SHARP_LINE])
    split = _stat([s for s in resolved if SPLIT_FLOOR <= s["p"] < SHARP_LINE])
    # p 分桶成功率曲线(方法论要求的"用带结果的真实样本画曲线")
    buckets = []
    for lo, hi in zip(BUCKET_EDGES, BUCKET_EDGES[1:]):
        st = _stat([s for s in resolved if lo <= s["p"] < hi])
        buckets.append({"range": f"[{lo:g},{hi:g})", **st})
    # 按决策种类切片(步骤派活/技能直派/定档),供定位"哪类决策不准"
    by_kind = {k: _stat([s for s in resolved if s["kind"] == k])
               for k in ("route", "skill", "tier")}

    return {
        "decisions": len(resolved),
        "runs": runs,
        "undecided": undecided,
        "sharp": sharp,
        "split": split,
        "buckets": buckets,
        "by_kind": by_kind,
        "suggested": _suggested(buckets),
    }


# ── 人读报告(CLI): 中文、数字对齐;样本不足时明说,不建议动阈值 ──

def _line(label: str, st: dict) -> str:
    rate = "--" if st["rate"] is None else f"{st['rate']:.1%}"
    return f"  {label}  样本={st['total']:>3}  成功={st['ok']:>3}  成功率={rate:>7}"


def report(result: dict, data_base: str) -> str:
    """把 scan() 的结果渲染成人读文本(与 CLI 共用,方便测试)。"""
    out = []
    out.append("Jev 决策阈值校准报告")
    out.append(f"数据根: {data_base} | 扫过 run: {result['runs']} | "
               f"计入样本: {result['decisions']} | 未定局不计入: {result['undecided']}")
    out.append("-" * 56)
    out.append("对照组(对照现阈值 sharp=p≥0.8 / split=0.5~0.8):")
    out.append(_line("sharp", result["sharp"]))
    out.append(_line("split", result["split"]))
    out.append("p-成功率曲线(从数据定阈值就看这张表):")
    for b in result["buckets"]:
        out.append(_line(f"p∈{b['range']:<10}", b))
    sg = result["suggested"]
    if sg["threshold"] is None:
        out.append(f"建议阈值: 暂无 —— {sg['reason']}")
    else:
        out.append(f"建议阈值: {sg['threshold']:g} —— {sg['reason']}")
    kinds = result["by_kind"]
    out.append("分角色: " + " | ".join(
        f"{k}({'步骤派活' if k == 'route' else '技能直派' if k == 'skill' else '定档'})"
        f" 样本={v['total']} 成功={v['ok']}" for k, v in kinds.items()))
    if result["decisions"] < MIN_SAMPLE:
        out.append(f"样本不足({result['decisions']} < {MIN_SAMPLE}), "
                   "阈值维持现值, 继续积累")
    else:
        out.append("样本已够建议线, 可对照上表调整 JEV_CONF_FLOOR / JEV_SKILL_FLOOR")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Jev 决策阈值校准: 扫事件流统计 p-成功率曲线(0.7/0.8 的数据依据)")
    ap.add_argument("--data", default="data", help="数据根目录(默认 data, 其下应有 runs/*/events.jsonl)")
    args = ap.parse_args(argv)
    print(report(scan(args.data), args.data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
