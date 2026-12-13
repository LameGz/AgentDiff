"""Project turns — durable idempotent turn submissions (Package A).

职责边界(编排插件层, 窄腰): request_id + payload 摘要的持久幂等去重、
change(追加修订并起一次真实 run)与 question(API-only 只读问答)两种 turn
的事实记录与投影。事件流是唯一事实记录: turn 状态全部落
`data/runs/project-<id>/events.jsonl`, 进程重启后重放即恢复, 不养内存态。

锁纪律: turn 幂等元数据用短跨进程锁(turns-<pid>), 锁内只做 journal 重放与
事件落盘, 绝不做模型 RPC。

事件契约(经 ProjectStore.record 落盘, run_id= 字段落盘改名为 run):
  project.turn.recorded  {turn_id,request_id,kind,text,revision,payload,status}
  project.turn.run.linked{turn_id,run}          # change 起 run 后回填
  project.turn.answered  {turn_id,answer}       # question 成功
  project.turn.failed    {turn_id,reason}       # question 模型失败

投影字段: id,request_id,kind,text,revision,run_id,status,answer,error,ts。
"""
from __future__ import annotations

import hashlib
import json

_ID_OK = __import__("re").compile(r"[A-Za-z0-9_-]{1,120}")

QUESTION_SYSTEM = (
    "你是项目只读问答助手。只依据给定的项目事实回答用户问题, "
    "不得虚构、不得执行任何操作、不得输出命令。回答简洁、基于事实。")


class ConflictError(RuntimeError):
    """request_id 已存在但 payload 不同(或 expected_revision 过期)→ HTTP 409。"""


def validate_request_id(request_id) -> str:
    if not isinstance(request_id, str) or not _ID_OK.fullmatch(request_id):
        raise ValueError("request_id must match [A-Za-z0-9_-]{1,120}")
    return request_id


def payload_digest(**fields) -> str:
    blob = json.dumps(fields, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def find_turn(journal: list[dict], request_id: str) -> dict | None:
    """按 request_id 找已落盘的 turn(含 payload 摘要); 幂等检查的依据。"""
    for e in journal:
        if e["type"] == "project.turn.recorded" and e.get("request_id") == request_id:
            return e
    return None


_RUN_FAILURE_EVENTS = ("project.run.failed", "project.run.cancelled",
                       "project.run.interrupted")


def run_terminal_facts(journal: list[dict]) -> dict[str, tuple[str, str | None]]:
    """run_id → (turn 终态, 错误原因)。只用项目 journal 里已有的事件事实:
    验收记录(accepted/no_change/needs_acceptance=completed, failed=failed)与
    run 失败/取消/中断事件(failed)。不读进程态、不做推断。"""
    out: dict[str, tuple[str, str | None]] = {}
    for e in journal:
        run = e.get("run") or e.get("run_id")
        if not isinstance(run, str):
            continue
        if e["type"] == "project.acceptance.recorded":
            status = e.get("status")
            if status in ("accepted", "no_change", "needs_acceptance"):
                out.setdefault(run, ("completed", None))
            elif status == "failed":
                out.setdefault(run, ("failed", e.get("reason")))
        elif e["type"] in _RUN_FAILURE_EVENTS:
            out.setdefault(run, ("failed", e.get("error") or e.get("reason")))
    return out


def project_turns(journal: list[dict]) -> list[dict]:
    """事件流 → turn 投影列表(恢复事实, 不读进程缓存)。"""
    terminal = run_terminal_facts(journal)
    turns: dict[str, dict] = {}
    for e in journal:
        t = e["type"]
        if t == "project.turn.recorded":
            turns[e["turn_id"]] = {
                "id": e["turn_id"],
                "request_id": e.get("request_id"),
                "kind": e.get("kind"),
                "text": e.get("text"),
                "revision": e.get("revision"),
                "run_id": None,
                "status": e.get("status") or "pending",
                "answer": None,
                "error": None,
                "evidence_refs": [],
                "ts": e["ts"],
            }
        elif t in ("project.turn.run.linked", "project.turn.answered",
                   "project.turn.failed"):
            turn = turns.get(e.get("turn_id"))
            if turn is None:
                continue
            if t == "project.turn.run.linked":
                turn["run_id"] = e.get("run") or e.get("run_id")
                if turn["status"] in (None, "pending"):
                    turn["status"] = "running"
            elif t == "project.turn.answered":
                turn["answer"] = e.get("answer")
                turn["status"] = "answered"
            else:
                turn["error"] = e.get("reason")
                turn["status"] = "failed"
    for turn in turns.values():
        # linked change turn 跟随其 run 的真实终局事实, 不永久停在 running
        if turn["status"] == "running" and turn["run_id"] in terminal:
            status, error = terminal[turn["run_id"]]
            turn["status"] = status
            if error:
                turn["error"] = turn["error"] or error
    return list(turns.values())


def question_context(project: dict, question: str) -> str:
    """只读问答上下文: 项目实际事实(需求/状态/运行/验收摘要)+ 用户问题。"""
    lines = [f"[项目] {project.get('title') or project['id']}",
             f"[修订] r{project['revision']}", f"[状态] {project['status']}"]
    for i, req in enumerate(project.get("requirements") or []):
        lines.append(f"[需求 {i + 1}] {req}")
    runs = project.get("runs") or []
    if runs:
        lines.append("[运行] " + "; ".join(
            f"{r['run_id']}@r{r['revision']}={r['status']}" for r in runs[-5:]))
    acc = project.get("acceptance") or {}
    if acc.get("status"):
        checks = acc.get("checks") or []
        ok = sum(1 for c in checks if isinstance(c, dict) and c.get("ok"))
        summary = (f"[验收] status={acc.get('status')}; "
                   f"配置检查 {ok}/{len(checks)} 通过")
        if acc.get("reason"):
            summary += f"; reason={str(acc['reason'])[:200]}"
        lines.append(summary)
    lines.append(f"[用户问题] {question}")
    return "\n".join(lines)
