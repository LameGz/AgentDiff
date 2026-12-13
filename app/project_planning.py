"""项目增量规划 — first-build vs incremental planning for ProjectService.

契约(行为基准: tests/test_journey_incremental_acceptance.py, 不可改):
  首轮(无已验收交付): 系统标记 项目任务拆解, planner 返回 JSON 任务数组(旧 fixture 兼容)。
  有已验收交付后: 系统标记 项目增量规划, planner 返回结构化计划对象
    {mode, base_revision, change_summary, affected_paths, reused_tasks, tasks,
     acceptance_targets}; mode ∈ {incremental, no_change}。
  每个 reused_task 声明 {task_id, source_run, reason} 加证据形态二选一:
    - 引用式(推荐): paths:[相对路径] — 模型只引用沿用文件, 不转写任何摘要;
      sha256 由 verify_reuse 从来源 run 的已验收交付证据解析, 再对照当前磁盘。
      模型复制密码学摘要不可靠(2026-10-19 先导实测 65 位错摘要拒计划), 摘要
      事实只能来自事件流, 所以推荐并默认提示引用式。
    - 逐字式(旧, 兼容): files:{相对路径:sha256} — 64 位小写 hex, 之后仍须与
      已验收证据逐一对照, 不因兼容放宽。
  两种形态都必须在任何 worker 写盘之前, 对照来源 run 的记录计划、该 run 的
  成功交付证据与当前文件哈希逐一验证; 来源不明/计划缺任务/未验收/哈希过期/
  路径逃逸/重复或冲突的复用 id → 硬停并给出持久失败原因(explain_rejection
  报具体字段, 不再泛化成拓扑问题)。复用任务是证据, 不产生额外 worker 步骤。
  no_change: tasks 必须为空且必须有可验证的复用证据; 不许为凑改动虚构工作。
  上下文有界: 只给最新请求、上一轮已验收交付、已验证任务台账与相关失败,
  不要求模型重建全部历史需求。

身份红线自检: 规划是被调用方(编排服务)的一个步骤, 事实全部落事件流。
"""
from __future__ import annotations

import hashlib
import json
import os
import re

MARKER_FIRST = "项目任务拆解"
MARKER_INCREMENTAL = "项目增量规划"

_MAX_REUSED = 24
_MAX_PATHS = 64
_MAX_CONTEXT_RUNS = 8
_MAX_CONTEXT_FAILURES = 5
_MAX_REQUEST_CHARS = 4000
_TASK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
_RUN_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")
_SHA_RE = re.compile(r"[0-9a-f]{64}")

INCREMENTAL_SYSTEM = (
    "你是项目主脑·增量规划设计师(项目增量规划, 即后续轮次的项目任务拆解)。\n"
    "上下文已给出最新请求、上一轮已验收交付、已验证任务台账与相关失败; "
    "不要重建或复述全部历史需求。\n"
    "先判断本轮是否真的需要改动: 无需改动时输出 mode=no_change 且 tasks=[]。\n"
    "输出纯 JSON 对象, 不要其他文字: "
    '{"mode":"incremental或no_change","base_revision":上一轮修订号(整数),'
    '"change_summary":"本轮变更摘要(200字内)","affected_paths":["相对路径"],'
    '"reused_tasks":[{"task_id":"已有任务id","source_run":"来源run id",'
    '"paths":["沿用文件的相对路径"],"reason":"复用理由"}],'
    '"tasks":[{"id":"短英文id","title":"20字内标题","task":"具体做什么",'
    '"needs":["前置任务id"],"output_paths":["相对路径"]}],'
    '"acceptance_targets":["本轮验收目标"]}。\n'
    "每个任务都是交给 CLI 执行器的实现工作包: 只输出真实写盘的实现任务; "
    "阅读/调研/测试验证一律并入相应实现任务的说明, 不得单独成包; "
    "平台会自动附加只读审查步骤, 任务 id 'plan' 与 'review' 是平台保留字"
    "禁止使用; 需求指明了期望的工作包数量时必须严格按该数量拆包。"
    "reused_tasks 只列经核对确实无需重做的已有任务: 给出 task_id/source_run"
    "并用 paths 列出沿用文件; 文件哈希由平台对照来源 run 的已验收证据与当前"
    "磁盘自动解析校验, 不要输出、复制或猜测任何 sha256/摘要; "
    "没有把握就作为新任务重做, 不许凭空声称复用。"
    "needs 只能引用 tasks 数组中更早出现的 id; 第一个任务 needs 用 []。"
    "不要输出任何命令。")


def has_prior_delivery(journal: list[dict]) -> bool:
    """是否存在已验收交付(存在即进入增量规划; 首轮例外)。"""
    return any(e.get("type") == "project.acceptance.recorded"
               and e.get("status") == "accepted" for e in journal)


def _event_run(e: dict) -> str:
    return str(e.get("run") or e.get("run_id") or "")


def incremental_context_lines(requirements, journal: list[dict]) -> list[str]:
    """有界增量规划上下文: 当前请求 + 已接受基线 + 任务台账 + 相关失败。

    JSON prompt 需要的真实 task_id/source_run/沿用路径只能来自事件流, 这里从
    journal 提取并逐项设界, 不回放全量历史需求。不给模型任何 sha256 — 摘要
    由后端从已验收证据解析(引用式复用), 上下文出现摘要只会诱导转写错误。
    纯函数, 只读 journal, 不触碰工作区。
    """
    reqs = list(requirements or [])
    lines: list[str] = []
    if reqs:
        latest = str(reqs[-1])[:_MAX_REQUEST_CHARS]
        if len(reqs) > 1:
            lines.append(f"[当前请求] (此前 {len(reqs) - 1} 条需求已并入"
                         f"已验收基线, 无需重述) {latest}")
        else:
            lines.append(f"[当前请求] {latest}")
    baseline: tuple[int, str] | None = None
    accepted: tuple[int, dict] | None = None
    for e in journal:
        if e.get("type") != "project.acceptance.recorded":
            continue
        status = e.get("status")
        if status not in ("accepted", "no_change"):
            continue
        try:
            rev = int(e.get("revision"))
        except (TypeError, ValueError):
            continue
        run = _event_run(e)
        if baseline is None or rev >= baseline[0]:
            baseline = (rev, run)
        if status == "accepted" and (accepted is None or rev >= accepted[0]):
            accepted = (rev, e)
    if baseline is None:
        lines.append("[已接受基线] 无(增量规划前提是已有已验收交付)")
    else:
        rev, run = baseline
        lines.append(f"[已接受基线] revision={rev}; run={run}")
        files = accepted[1].get("files") if accepted else None
        if isinstance(files, dict) and files:
            bounded = [str(k) for k in list(files.keys())[:_MAX_PATHS]]
            lines.append("[基线交付文件] 以下相对路径已随已验收基线交付"
                         "(在 reused_tasks 的 paths 中引用即可; 平台自动对照"
                         "来源 run 的已验收证据与当前磁盘校验哈希, 不需要也不"
                         "要输出任何摘要): "
                         + json.dumps(bounded, ensure_ascii=False))
    ledger: list[tuple[str, list[str]]] = []
    for e in journal:
        if e.get("type") == "project.plan.recorded" and _event_run(e):
            ids = [str(t.get("id")) for t in (e.get("tasks") or [])
                   if isinstance(t, dict) and t.get("id")]
            ledger.append((_event_run(e), ids))
        elif e.get("type") == "project.task.reused" and _event_run(e):
            ledger.append((_event_run(e),
                           [f"{e.get('task_id')}<-复用自"
                            f"{e.get('source_run')}"]))
    if ledger:
        lines.append("[任务台账] run → 任务id(reused_tasks 可引用的 "
                     "task_id/source_run):")
        for run, ids in ledger[-_MAX_CONTEXT_RUNS:]:
            lines.append(f"- run={run}: {', '.join(ids) if ids else '(无)'}")
    failures: list[str] = []
    for e in journal:
        if e.get("type") == "project.plan.rejected":
            failures.append(f"失败 run={_event_run(e)}: 计划被拒: "
                            f"{str(e.get('reason'))[:200]}")
        elif (e.get("type") == "project.acceptance.recorded"
                and e.get("status") == "failed"):
            failures.append(f"失败 run={_event_run(e)}: 验收失败: "
                            f"{str(e.get('reason'))[:200]}")
    if failures:
        lines.append("[相关失败] (最近, 避免重复踩坑):")
        lines.extend(f"- {item}" for item in failures[-_MAX_CONTEXT_FAILURES:])
    return lines


def _safe_rel(rel) -> str | None:
    """相对路径白名单: 拒绝绝对路径/盘符/..片段/空片段(防逃逸)。"""
    if not isinstance(rel, str) or not rel or len(rel) > 256:
        return None
    rel = rel.replace("\\", "/")
    if rel.startswith("/") or (len(rel) > 1 and rel[1] == ":"):
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return "/".join(parts)


def _safe_paths(raw, what: str) -> list[str] | None:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > _MAX_PATHS:
        return None
    out = []
    for item in raw:
        rel = _safe_rel(item)
        if rel is None:
            return None
        out.append(rel)
    return out


def _scan_reused(raw) -> tuple[list[dict] | None, str | None]:
    """reused_tasks 原始字段 → (归一化声明, None) 或 (None, 具体字段错误)。

    证据形态二选一(解析从严, 不因兼容放宽):
    - 引用式: paths:[相对路径] — 非空、有界、安全、去重; 不含任何摘要。
    - 逐字式(旧, 兼容): files:{相对路径:sha256} — 64 位小写 hex。
    两种形态同时出现即拒(不许混写); 都缺席按旧语义归为空 files 表
    (no_change 会在 verify 阶段以"空表非证据"硬停)。
    """
    if raw is None:
        return [], None
    if not isinstance(raw, list):
        return None, "reused_tasks must be a JSON array"
    if len(raw) > _MAX_REUSED:
        return None, f"reused_tasks has more than {_MAX_REUSED} entries"
    out: list[dict] = []
    for i, item in enumerate(raw):
        where = f"reused_tasks[{i}]"
        if not isinstance(item, dict):
            return None, f"{where} must be a JSON object"
        tid = str(item.get("task_id") or "")
        if not _TASK_ID_RE.fullmatch(tid):
            return None, f"{where}.task_id is missing or invalid"
        src = str(item.get("source_run") or "")
        if not _RUN_ID_RE.fullmatch(src):
            return None, f"{where}.source_run is missing or invalid"
        reason = str(item.get("reason") or "").strip()
        if not reason or len(reason) > 500:
            return None, f"{where}.reason is required (1-500 chars)"
        has_files = item.get("files") is not None
        has_paths = item.get("paths") is not None
        if has_files and has_paths:
            return None, (f"{where} declares both files and paths; declare reuse "
                          "via paths only (the platform resolves hashes from "
                          "accepted delivery evidence)")
        if has_paths:
            paths_raw = item.get("paths")
            if not isinstance(paths_raw, list) or not paths_raw:
                return None, (f"{where}.paths must be a non-empty array of "
                              "workspace-relative paths")
            if len(paths_raw) > _MAX_PATHS:
                return None, f"{where}.paths has more than {_MAX_PATHS} entries"
            paths: list[str] = []
            for p in paths_raw:
                safe = _safe_rel(p)
                if safe is None:
                    return None, (f"{where}.paths entry is not a safe "
                                  "workspace-relative path")
                paths.append(safe)
            if len(set(paths)) != len(paths):
                return None, f"{where}.paths contains duplicate paths"
            out.append({"task_id": tid, "source_run": src,
                        "paths": paths, "reason": reason})
            continue
        files_raw = item.get("files")
        if files_raw is None:
            files_raw = {}
        if not isinstance(files_raw, dict):
            return None, f"{where}.files must be an object of path -> sha256"
        if len(files_raw) > _MAX_PATHS:
            return None, f"{where}.files has more than {_MAX_PATHS} entries"
        files: dict[str, str] = {}
        for rel, digest in files_raw.items():
            safe = _safe_rel(rel)
            if safe is None:
                return None, (f"{where}.files key {rel!r} is not a safe "
                              "workspace-relative path")
            if not isinstance(digest, str) or not _SHA_RE.fullmatch(digest):
                got = (f"{len(digest)} chars" if isinstance(digest, str)
                       else type(digest).__name__)
                return None, (
                    f"{where}.files[{rel!r}] digest must be exactly 64 "
                    f"lowercase hex chars (got {got}); do not transcribe "
                    "digests — declare reuse via paths and the platform "
                    "resolves hashes from accepted evidence")
            files[safe] = digest
        out.append({"task_id": tid, "source_run": src,
                    "files": files, "reason": reason})
    return out, None


def _parse_reused(raw) -> list[dict] | None:
    items, _err = _scan_reused(raw)
    return items


def parse_plan(raw: str, incremental: bool, validate_tasks, registry=None) -> dict | None:
    """planner 原始输出 → 归一化计划; 任何违规返回 None(调用方硬停留证)。

    validate_tasks: callable(raw_list, allow_empty=bool) -> list[dict] | None
    (projects._validate_task_list)。旧 JSON 数组在增量请求上保守适配为普通
    incremental 计划(legacy=True, 复用为空, 绝不虚称证据复用)。
    """
    match = re.search(r"\[.*\]|\{.*\}", raw or "", re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except Exception:  # noqa: BLE001 — 解析失败即无效计划
        return None

    if isinstance(data, dict) and 'schema_version' in data:
        from .project_contracts import parse_plan_v2
        return parse_plan_v2(json.dumps(data), incremental, registry or {})

    def legacy(mode: str) -> dict:
        # New contracts must never disappear through legacy normalization.
        candidates = data if isinstance(data, list) else (data or {}).get('tasks', [])
        if isinstance(candidates, list) and any(isinstance(t, dict) and 'contract' in t for t in candidates):
            raise ValueError('schema_version: task contracts require explicit plan version 2')
        tasks = validate_tasks(data if isinstance(data, list)
                               else (data or {}).get("tasks"), False)
        if tasks is None:
            return None
        if any('contract' in task for task in tasks):
            raise ValueError('schema_version: task contracts require explicit plan version 2')
        return {"mode": mode, "base_revision": None, "change_summary": "",
                "affected_paths": [], "reused_tasks": [], "tasks": tasks,
                "acceptance_targets": [], "legacy": True}

    if isinstance(data, (list, dict)) and not incremental:
        return legacy("first_build")
    if isinstance(data, list):  # 增量请求上的旧式数组: 保守适配
        return legacy("incremental")
    if not isinstance(data, dict):
        return None
    mode = data.get("mode")
    if mode not in ("incremental", "no_change"):
        return None
    try:
        base_revision = int(data.get("base_revision"))
    except (TypeError, ValueError):
        return None
    if base_revision < 0:
        return None
    change_summary = str(data.get("change_summary") or "")[:2000]
    affected = _safe_paths(data.get("affected_paths"), "affected_paths")
    if affected is None:
        return None
    targets = data.get("acceptance_targets")
    if targets is None:
        targets = []
    if (not isinstance(targets, list) or len(targets) > _MAX_PATHS
            or not all(isinstance(t, str) and t.strip() for t in targets)):
        return None
    reused = _parse_reused(data.get("reused_tasks"))
    if reused is None:
        return None
    tasks_raw = data.get("tasks")
    if tasks_raw is None:
        tasks_raw = []
    if mode == "no_change":
        if tasks_raw:
            return None  # no_change 不许夹带新工作
        tasks = []
        if not reused:
            return None  # 无证据支撑的 no_change 不接受
    else:
        tasks = validate_tasks(tasks_raw, False)
        if tasks is None:
            return None
    reused_ids = [r["task_id"] for r in reused]
    if len(set(reused_ids)) != len(reused_ids):
        return None  # 重复复用项
    if set(reused_ids) & {t["id"] for t in tasks}:
        return None  # 同一 id 既复用又新建 = 身份冲突(环/覆盖)
    return {"mode": mode, "base_revision": base_revision,
            "change_summary": change_summary, "affected_paths": affected,
            "reused_tasks": reused, "tasks": tasks,
            "acceptance_targets": [str(t) for t in targets], "legacy": False}


def _plan_field_error(data: dict) -> str | None:
    """结构化计划的首个具体字段错误; 评估顺序与 parse_plan 一致, 不报泛化原因。"""
    suffix = " (raw output preserved in plan.rejected.txt)"
    mode = data.get("mode")
    if mode not in ("incremental", "no_change"):
        return ("invalid plan: mode must be 'incremental' or 'no_change', "
                f"got {mode!r}{suffix}")
    try:
        base_revision = int(data.get("base_revision"))
    except (TypeError, ValueError):
        return ("invalid plan: base_revision must be the integer revision of "
                f"the accepted baseline{suffix}")
    if base_revision < 0:
        return f"invalid plan: base_revision must not be negative{suffix}"
    if _safe_paths(data.get("affected_paths"), "affected_paths") is None:
        return ("invalid plan: affected_paths must be an array of "
                f"workspace-relative paths (max {_MAX_PATHS}){suffix}")
    targets = data.get("acceptance_targets")
    if targets is None:
        targets = []
    if (not isinstance(targets, list) or len(targets) > _MAX_PATHS
            or not all(isinstance(t, str) and t.strip() for t in targets)):
        return ("invalid plan: acceptance_targets must be an array of "
                f"non-empty strings (max {_MAX_PATHS}){suffix}")
    reused, reused_err = _scan_reused(data.get("reused_tasks"))
    if reused_err is not None:
        return f"invalid plan: {reused_err}{suffix}"
    tasks_raw = data.get("tasks")
    if tasks_raw is None:
        tasks_raw = []
    if mode == "no_change" and tasks_raw:
        return ("invalid plan: no_change plan must not carry new tasks; put "
                "the work in an incremental plan instead"
                + suffix)
    if not isinstance(tasks_raw, list):
        # 模型可能回 42/true/字符串: 诊断必须是全函数, 不许在拒因路径上抛异常
        return ("invalid plan: tasks must be a JSON array of task objects "
                f"(got {type(tasks_raw).__name__}){suffix}")
    if mode == "no_change" and not reused:
        return ("invalid plan: no_change plan requires verifiable reuse "
                f"evidence in reused_tasks{suffix}")
    reused_ids = [r["task_id"] for r in reused]
    if len(set(reused_ids)) != len(reused_ids):
        return ("invalid plan: duplicate task_id in reused_tasks"
                + suffix)
    clash = set(reused_ids) & {
        str(t.get("id")) for t in tasks_raw if isinstance(t, dict)}
    if clash:
        return (f"invalid plan: task id {sorted(clash)[0]!r} is both reused "
                f"and newly defined{suffix}")
    return None


def explain_rejection(raw: str, validate_tasks) -> str:
    """无效计划的持久失败原因(确定性代码, 供 plan.rejected 事件与验收终局引用;
    原始 planner 输出由调用方另存 plan.rejected.txt, 事件里只放有界原因)。

    先按 parse_plan 的字段顺序找具体错误(reused_tasks 摘要转写错误等不再被
    泛化成拓扑问题), 找不到再落到任务拓扑检查与既有泛化兜底。
    对任意非法模型输出必须是全函数: 诊断自身出错时返回带异常类名的
    兜底拒因, 绝不向上抛(证据保存与诊断在调用方解耦, 双保险)。
    """
    match = re.search(r"\[.*\]|\{.*\}", raw or "", re.S)
    if not match:
        return ("invalid plan: no JSON array/object in planner output "
                "(raw output preserved in plan.rejected.txt)")
    try:
        data = json.loads(match.group(0))
    except Exception:  # noqa: BLE001
        return ("invalid plan: planner output is not valid JSON "
                "(raw output preserved in plan.rejected.txt)")
    if isinstance(data, dict):
        try:
            field = _plan_field_error(data)
        except Exception as exc:  # noqa: BLE001 — 拒因生成不许崩
            return ("invalid plan: reason generation failed "
                    f"({type(exc).__name__}); raw output preserved in "
                    "plan.rejected.txt")
        if field is not None:
            return field
    items = data if isinstance(data, list) else (data or {}).get("tasks")
    if not isinstance(items, list):
        return ("invalid plan: missing tasks array "
                "(raw output preserved in plan.rejected.txt)")
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            return ("invalid plan: task entry is not an object "
                    "(raw output preserved in plan.rejected.txt)")
        tid = str(item.get("id") or "")
        if tid in ("plan", "review"):
            return (f"invalid plan: task id '{tid}' is reserved (the platform "
                    f"adds the read-only review automatically; raw output "
                    f"preserved in plan.rejected.txt)")
        if not _TASK_ID_RE.fullmatch(tid):
            return (f"invalid plan: bad task id '{tid}' "
                    "(raw output preserved in plan.rejected.txt)")
        if tid in seen:
            return (f"invalid plan: duplicate task id '{tid}' "
                    "(raw output preserved in plan.rejected.txt)")
        seen.add(tid)
        for n in (item.get("needs") or []):
            n = str(n)
            if n == tid or n not in seen:
                return (f"invalid plan: task '{tid}' has cyclic or dangling "
                        f"need '{n}' (raw output preserved in plan.rejected.txt)")
    return ("invalid plan: unparseable/cyclic/duplicate/dangling "
            "(raw output preserved in plan.rejected.txt)")


def _file_hash(path: str) -> str | None:
    hasher = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                hasher.update(chunk)
    except OSError:
        return None
    return hasher.hexdigest()


def _check_file(files: dict, workspace: str) -> str | None:
    root = os.path.realpath(workspace)
    for rel, digest in (files or {}).items():
        real = os.path.realpath(os.path.join(root, *rel.split("/")))
        if real != root and not real.startswith(root + os.sep):
            return f"path escapes workspace: {rel}"
        if not os.path.isfile(real):
            return f"reused file missing: {rel}"
        current = _file_hash(real)
        if current != digest:
            return f"stale file hash: {rel}"
    return None


def verify_reuse(plan: dict, journal: list[dict],
                  workspace: str, task_evidence=None) -> tuple[list[dict], str | None]:
    """逐条验证复用声明; 返回 (verified, error)。error 非 None 即硬停。

    证据必须非空且可回溯到事实: 引用式(paths)声明的摘要只从来源 run 的已接受
    交付快照解析(模型不转写摘要), 逐字式(files)声明还要与该快照逐一对照;
    两种形态的每条 path+digest 最后都要与当前工作区字节一致; base_revision
    必须对齐最新已接受基线修订号。空文件表/新哈希冒充/未交付路径/基线错位
    一律硬停, 不给 worker 写盘机会。verified 项统一携带 files(引用式为后端
    解析结果), 事件与 plan.json 的投影形状保持不变。

    归属边界: legacy 来源仅有 run 级归属。v2 来源必须额外对照来源任务
    最后一次独立验收的逐文件台账; 不给旧 run 凭空补造任务级归属。
    """
    plans = {e.get("run"): e for e in journal
             if e.get("type") == "project.plan.recorded" and e.get("run")}
    delivered: dict[str, dict] = {}
    task_files = {}
    for evidence in task_evidence or []:
        if evidence.get('type') != 'project.task.verified':
            continue
        key = (evidence.get('run_id') or evidence.get('run'), evidence.get('task_id'))
        task_files[key] = (evidence.get('files') or {}) if (
            evidence.get('outcome') in ('pass_first', 'pass_after_repair')
            and evidence.get('evidence_grade') == 'independent') else {}
    baseline_revision: int | None = None
    for e in journal:
        if e.get("type") != "project.acceptance.recorded":
            continue
        run = e.get("run") or e.get("run_id")
        if not run or e.get("status") not in ("accepted", "no_change"):
            continue  # 只有成功终局构成可复用基线
        if e.get("status") == "accepted":
            files = e.get("files")
            delivered[run] = files if isinstance(files, dict) else {}
        try:
            rev = int(e.get("revision"))
        except (TypeError, ValueError):
            continue
        if baseline_revision is None or rev > baseline_revision:
            baseline_revision = rev
    if baseline_revision is None:
        return [], "reuse rejected: no accepted baseline revision in journal"
    base = plan.get("base_revision")
    if base != baseline_revision:
        return [], (f"base_revision {base!r} does not match accepted "
                    f"baseline revision {baseline_revision}")
    verified: list[dict] = []
    for item in plan.get("reused_tasks") or []:
        tid, src = item["task_id"], item["source_run"]
        src_plan = plans.get(src)
        if src_plan is None:
            return [], f"reuse {tid}: source run {src} has no recorded plan"
        if tid not in {t.get("id") for t in (src_plan.get("tasks") or [])}:
            return [], f"reuse {tid}: task not in recorded plan of {src}"
        if src not in delivered:
            return [], f"reuse {tid}: source run {src} has no accepted delivery"
        source_files = delivered[src]
        refs = item.get("paths")
        if refs:
            # 引用式: 摘要事实只来自已验收交付快照, 不接受任何模型转写值
            claimed = {}
            for rel in refs:
                if rel not in source_files:
                    return [], (f"reuse {tid}: {rel} not in accepted delivery "
                                f"of {src}")
                claimed[rel] = source_files[rel]
        else:
            claimed = item.get("files") or {}
        if not claimed:
            return [], f"reuse {tid}: empty file map is not reuse evidence"
        if src_plan.get('schema_version') == 2:
            owned = task_files.get((src, tid), {})
            if any(owned.get(path) != value for path, value in claimed.items()):
                return [], f'reuse {tid}: missing independently verified file-to-task evidence in {src}'
        if not refs:
            for rel, digest in claimed.items():
                if rel not in source_files:
                    return [], (f"reuse {tid}: {rel} not in accepted delivery "
                                f"of {src}")
                if digest != source_files[rel]:
                    return [], (f"reuse {tid}: {rel} digest does not match "
                                f"accepted delivery of {src}")
        err = _check_file(claimed, workspace)
        if err is not None:
            return [], f"reuse {tid}: {err}"
        verified.append({"task_id": tid, "source_run": src,
                         "files": claimed, "reason": item.get("reason")})
    return verified, None


def recheck_files(files: dict, workspace: str) -> str | None:
    """结算时复核复用文件证据仍与当前工作区一致(只读)。"""
    return _check_file(files, workspace)
