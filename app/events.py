"""事件流：编排器唯一的事实记录。UI（网页树/终端树）都只是这份 jsonl 的渲染器。

事件契约 v1.3：
  {"ts": float, "run_id": str, "seq": int, "type": str, ...}
type 枚举：
  run.started(带 tier) / run.completed(带 usage+cost_usd) / run.failed / run.revised
  step.started / step.completed / step.skipped / step.revised(工作层修订)
  step.retry(瞬时故障同档重试) / step.escalated(升档,带 error_class)
  step.error_repeat(同类错误第2次,视同 quality 升档,带 count/signature)
  step.risk_gate(执行器风险闸 verdict=warn/blocked; warn 时可带模型侧
    blast/needs_human, 单向升级 blocked 时带 blocked_by="model")
  step.needs_review(派发时批量研判认为需独立审查, p>=0.6, 只留痕)
  step.rework(review 打回)
  step.routed(Jev 步骤级派活, by=jev·p·margin)
  skill.injected(装备包注入,带 p/routed_by) / flow.derived(PRD 路径衍生)
  flow.picked(Jev 挑选工作流,带 p)
  jev.note(Jev 定档,带 confidence/margin) / model.call / review.note
  session.reply / skill.activated / skill.result / session.error (SOL 会话侧)
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from typing import Callable

_LOCK = threading.Lock()
_SEQ: dict[str, int] = {}
_RECENT: deque[dict] = deque(maxlen=2000)  # 供 SSE 热启动回放
_SUBS: list[tuple[Callable[[dict], None], str | None]] = []


def runs_dir(base: str, run_id: str) -> str:
    path = os.path.join(base, "runs", run_id)
    os.makedirs(path, exist_ok=True)
    return path


def _last_seq(path: str) -> int:
    """从事件文件尾恢复序号: 容器/进程重启后续跑不再重号。"""
    last = 0
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    last = max(last, int(json.loads(line).get("seq", 0)))
                except (ValueError, TypeError, AttributeError):
                    continue
    except OSError:
        pass
    return last


def emit(base: str, run_id: str, event_type: str, **fields) -> dict:
    path = os.path.join(runs_dir(base, run_id), "events.jsonl")
    key = os.path.normcase(os.path.abspath(path))
    with _LOCK:
        if key not in _SEQ:
            _SEQ[key] = _last_seq(path)
        seq = _SEQ[key] + 1
        evt = {**fields, "ts": round(time.time(), 3), "run_id": run_id,
               "seq": seq, "type": event_type}
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(evt, ensure_ascii=False) + "\n")
        _SEQ[key] = seq
        _RECENT.append(evt)
        subs = list(_SUBS)
    store = os.path.normcase(os.path.realpath(base))
    for cb, selected_store in subs:
        if selected_store is not None and selected_store != store:
            continue
        try:
            cb(evt)
        except Exception:  # noqa: BLE001 — 订阅者故障不拖垮编排器
            pass
    return evt


def replay(base: str, run_id: str) -> list[dict]:
    path = os.path.join(runs_dir(base, run_id), "events.jsonl")
    if not os.path.exists(path):
        return []
    events = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                events.append(json.loads(line))
            except Exception:  # noqa: BLE001
                continue
    return events


def subscribe(cb: Callable[[dict], None], base: str | None = None) -> Callable[[], None]:
    """Subscribe to all events or one normalized data store; return unsubscribe."""
    selected_store = os.path.normcase(os.path.realpath(base)) if base is not None else None
    entry = (cb, selected_store)
    with _LOCK:
        _SUBS.append(entry)
    def unsubscribe() -> None:
        with _LOCK:
            try:
                _SUBS.remove(entry)
            except ValueError:
                pass
    return unsubscribe
