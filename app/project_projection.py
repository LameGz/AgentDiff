"""Project projection helpers — turn/history views rebuilt from the event journal.

事实来源: `data/runs/project-<id>/events.jsonl` 是唯一事实记录。本模块只做
投影(replay → dict), 不养内存态、不写事件; 服务重建后重放即恢复:
  - 历史 V1 accepted 在 V2 failed 之后、跨进程重建仍然可见(每次 attempt
    的验收取自它自己 run 的事件, 不被"当前验收"覆盖);
  - 顶层当前验收语义不变(仍是"最新 run + 当前修订", 由 ProjectStore.get 维护)。

history 契约: [{revision, requirement_refs, attempts, delivery}]
  attempts: [{run_id, status, acceptance}]   # acceptance 为该 run 自己的验收事件
  delivery: 该修订最新一次 accepted 交付摘要(无则 None)
turns 合成契约: 初始需求是合成的第一条 change turn(兼容旧客户端单轮语义),
  关联它自己修订的首次 run。
"""
from __future__ import annotations

from . import project_delivery


def evidence_summary(index: dict, project_id: str) -> dict:
    rows = [r for bucket in index.get('buckets', {}).values()
            for r in bucket['observations'].values() if r.get('project') == project_id]
    return {'project_id': project_id, 'observations': len(rows),
            'independently_labelled': sum(r['quality'] is not None for r in rows),
            'cutoff_ts': index['cutoff_ts'], 'source_complete': index.get('source_complete') is True,
            'evidence_ids': sorted({ident for r in rows for ident in r.get('evidence_ids', [r['evidence_id']])})}


def acceptance_by_run(journal: list[dict]) -> dict:
    """run_id → 该 run 自己的验收事件(最后一次为准); 不受当前验收失效影响。"""
    out: dict[str, dict] = {}
    for e in journal:
        if e["type"] == "project.acceptance.recorded":
            run_id = e.get("run") or e.get("run_id")
            if isinstance(run_id, str):
                out[run_id] = e
    return out


def _acceptance_view(event: dict | None) -> dict | None:
    if not event:
        return None
    view = {"status": event.get("status"), "revision": event.get("revision"),
            "ts": event["ts"]}
    for extra in ("checks", "changed", "removed", "reason", "baseline_digest",
                  "coverage", "files"):
        if event.get(extra) is not None:
            view[extra] = event[extra]
    return view


def planning_by_run(journal: list[dict]) -> tuple[dict, dict]:
    """run_id → (change.analyzed 视图, 复用任务列表); 事件流是唯一事实来源。"""
    analyzed: dict[str, dict] = {}
    reused: dict[str, list[dict]] = {}
    for e in journal:
        run = e.get("run")
        if not isinstance(run, str):
            continue
        if e["type"] == "project.change.analyzed":
            analyzed[run] = {k: e[k] for k in ("mode", "base_revision",
                                               "change_summary",
                                               "affected_paths")
                             if e.get(k) is not None}
        elif e["type"] == "project.task.reused":
            reused.setdefault(run, []).append(
                {k: e[k] for k in ("task_id", "source_run", "files", "reason")
                 if k in e})
    return analyzed, reused


def latest_planning(journal: list[dict]) -> dict | None:
    """最新一次增量/首轮规划的 UI 可读摘要(含该 run 的复用证据)。"""
    analyzed, reused = planning_by_run(journal)
    latest_run = None
    for e in journal:
        if e["type"] == "project.change.analyzed" and isinstance(e.get("run"), str):
            latest_run = e["run"]
    if latest_run is None:
        return None
    view = dict(analyzed.get(latest_run) or {})
    view["run"] = latest_run
    view["reused_tasks"] = reused.get(latest_run, [])
    return view


def project_history(journal: list[dict], runs: list[dict],
                    requirements: list[str]) -> list[dict]:
    """事件流 + 运行投影 → 按修订分组的历史(每 attempt 带自己的验收)。"""
    acc = acceptance_by_run(journal)
    deliveries = project_delivery.delivery_by_run(journal)
    analyzed, reused = planning_by_run(journal)
    by_revision: dict[int, dict] = {}
    for run in runs:
        try:
            revision = int(run["revision"])
        except (KeyError, TypeError, ValueError):
            continue
        group = by_revision.setdefault(revision, {"revision": revision,
                                                  "attempts": []})
        event = acc.get(run["run_id"])
        group["attempts"].append({
            "run_id": run["run_id"],
            "status": run.get("status"),
            "acceptance": _acceptance_view(event),
            "planning": analyzed.get(run["run_id"]),
            "reused_tasks": reused.get(run["run_id"], []),
        })
    history = []
    for revision in sorted(by_revision):
        group = by_revision[revision]
        if 1 <= revision <= len(requirements):
            group["requirement_refs"] = [f"req-{revision}"]
            group["requirement"] = requirements[revision - 1]
        else:
            group["requirement_refs"] = []
        # delivery 指向该修订自己最新一次成功交付的实际 run:
        # 优先用落盘的交付事实; 旧 journal 无该事件时从该 run 自己的
        # 验收事件兜底(仍是本修订证据, 不拿最新工作区改标旧内容)。
        delivered = [a for a in group["attempts"]
                     if (a.get("acceptance") or {}).get("status")
                     in ("accepted", "no_change")]
        group["delivery"] = None
        if delivered:
            a = delivered[-1]
            delivery = deliveries.get(a["run_id"])
            if delivery is None:
                view = a["acceptance"]
                delivery = {"run_id": a["run_id"], "revision": revision,
                            "checks": view.get("checks"),
                            "files": view.get("files"),
                            "changed": view.get("changed"),
                            "removed": view.get("removed"),
                            "reason": view.get("reason"),
                            "summary": (f"revision {revision} delivered via "
                                        f"{a['run_id']}")}
            group["delivery"] = delivery
        history.append(group)
    return history


def synthetic_initial_turn(requirement: str, first_run_id: str | None,
                           ts: str | None,
                           terminal_facts: dict | None = None) -> dict:
    """初始需求 → 合成第一条 change turn(兼容性; 不落盘, 投影时合成)。

    状态使用关联 run 的真实终局事实(事件流投影), 不因 run 存在就声称 completed;
    无终局事实时 run 视为仍在进行(running), 完全没有 run 则保持 recorded。
    """
    status, error = ("recorded", None)
    if first_run_id:
        fact = (terminal_facts or {}).get(first_run_id)
        status, error = fact if fact is not None else ("running", None)
    return {"id": "turn-req-1", "request_id": None, "kind": "change",
            "text": requirement, "revision": 1, "run_id": first_run_id,
            "status": status,
            "answer": None, "error": error, "evidence_refs": [],
            "ts": ts or ""}
