"""ProjectStore — 项目持久层: 项目历史/修订/验收留痕/项目租约(本 MVP 范围)。

为什么存在: 一句话需求 → 编排 → 交付的同时, 需要一个跨轮次稳定的"项目"事实
来源——原始需求、每轮追加的修订、项目-运行关联、验收结论。事件流是唯一事实
记录(项目计数器), 本模块只是把 `data/runs/project-<id>/events.jsonl` 投影成
项目字典; 不养内存态、不上数据库, 断电后重放即恢复。

APIS(给下一位 ProjekService/router 实现者的契约):
  ProjectStore(base)
    .create(requirement, title='', workspace=None, test_commands=None) -> dict
        requirement 必须非空; workspace 给定时必须已存在的目录, 否则用
        base/projects/<id>/workspace(自动建); test_commands=None 或
        非空 str argv 列表的列表。返回投影字典。
    .get(project_id) -> dict          # 未知 → KeyError; 非法 ID → ValueError
    .list() -> list[dict]             # 轻投影(每个项目一次重放)
    .append_message(project_id, text) -> dict   # 需求新版本; 持租约; 验收失效
    .record(project_id, event_type, **fields) -> dict  # event_type 必须
        以 'project.' 开头(验收/关联等下游留痕统一走这里); 拒绝疑似密钥
        的键/值; 字段有界(字符串 ≤4000 字符)
    .acquire_lease(project_id) -> run_control.ExecutionLease
        项目级互斥: 跨进程/跨实例复用 run_control 的 execution.lock。
        覆盖"编辑 + 运行全程"; append_message 内部也先取租约。
        释放: close() 或进程退出(进程崩溃时 OS 释放文件锁, 不死锁)。

事件契约(run_id = 'project-' + project_id; 引用真实运行时字段名落盘为 run,
因为 events.emit 的流级 run_id/ts/type/seq 是保留字):
  project.created{id,title,workspace,requirement,test_commands}
  project.message.appended{text,revision}
  project.acceptance.recorded{run,status,...}    # 由 service 写, record(run_id=…) 即可
  project.acceptance.invalidated{revision}
  project.run.associated{run,revision}           # 由 service 在起线程前写, record(run_id=…) 即可

投影字段: id,title,workspace,revision,requirements(全量保留),messages,
runs[{run_id,revision,status}],test_commands,status,acceptance。
status 规则(与 acceptance 分离): 无运行→draft; 末次运行非 completed→运行侧
状态原样; completed→按验收(accepted/failed/needs_acceptance)。
revision = 需求版本计数, 单调不减; 历史永不压缩。

身份红线自检: 这是被调用方(store)持有的数据, 不是智能体的"记忆"。
"""
from __future__ import annotations

import os
import re
import uuid

from . import events, project_projection, project_turns, run_control

_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,160}")
_SECRET_KEY_RE = re.compile(r"token|secret|password|api[_-]?key|passwd|credential", re.I)
_SECRET_VALUE_RES = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{15,}\b"),  # JWT 片段
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}"),
)
_EVENT_RESERVED = ("type", "ts", "seq")
_MAX_TEXT = 20_000
_MAX_FIELD = 4_000
_MAX_ARGV = 64


def _clean_text(value, what: str, limit: int = _MAX_TEXT) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a nonempty string")
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f"{what} too long (>{limit} chars)")
    return value


def _check_secret_values(blob: str, where: str) -> None:
    """只拦"长得像真凭据的值"(sk-/ghp_/AKIA/JWT/...)。

    普通需求文本里出现 password/token 等词是合法的(实现登录/统计 token
    消耗都是正常需求); 凭据"字段名"只在 record 的键上单独拦(见 _check_key)。
    """
    for pat in _SECRET_VALUE_RES:
        if pat.search(blob):
            raise ValueError(f"{where}: metadata must not carry API tokens")


def _check_key(name: str) -> None:
    """字段名不得是凭据键名(record 的 kwargs 键专用检查)。"""
    if _SECRET_KEY_RE.search(name):
        raise ValueError(f"field {name}: metadata must not carry credential keys")


def _validate_test_commands(test_commands) -> list[list[str]] | None:
    if test_commands is None:
        return None
    if not isinstance(test_commands, (list, tuple)) or not test_commands:
        raise ValueError("test_commands must be a nonempty list of argv lists")
    out: list[list[str]] = []
    for argv in test_commands:
        if not isinstance(argv, (list, tuple)) or not argv:
            raise ValueError("each test command must be a nonempty argv list")
        if len(argv) > _MAX_ARGV:
            raise ValueError("argv too long")
        parts = []
        for part in argv:
            if not isinstance(part, str) or not part.strip():
                raise ValueError("argv parts must be nonempty strings")
            parts.append(part)
        blob = " ".join(parts)
        if len(blob) > _MAX_FIELD:
            raise ValueError("test command too long")
        _check_secret_values(blob, "test_commands")
        out.append(parts)
    return out


class ProjectStore:
    """持久化项目门面 — base 是数据根目录(与 runs/events 同一棵)。"""

    def __init__(self, base: str):
        self.base = base

    # ── 命名/校验 ─────────────────────────────────────────
    def run_key(self, project_id: str) -> str:
        return "project-" + self._validate_id(project_id)

    @staticmethod
    def _validate_id(project_id: str) -> str:
        if not isinstance(project_id, str) or not _ID_RE.fullmatch(project_id):
            raise ValueError("Invalid project id")
        return project_id

    def project_dir(self, project_id: str) -> str:
        pid = self._validate_id(project_id)
        root = os.path.realpath(self.base)
        target = os.path.realpath(os.path.join(root, "projects", pid))
        if not target.startswith(root + os.sep) and target != root:
            raise ValueError("Project path escapes data root")
        return target

    # ── 生命周期 ─────────────────────────────────────────
    def create(self, requirement, title="", workspace=None,
               test_commands=None, project_id=None) -> dict:
        requirement = _clean_text(requirement, "requirement")
        title = (title or "").strip()
        if len(title) > 200:
            raise ValueError("title too long")
        _check_secret_values(f"{title}\n{requirement}", "create")
        argv = _validate_test_commands(test_commands)
        if project_id is None:
            project_id = uuid.uuid4().hex
        else:
            self._validate_id(project_id)  # 中断恢复: 重试复用同一持久身份
            try:
                self.get(project_id)
                raise ValueError(f"Project already exists: {project_id}")
            except KeyError:
                pass

        if workspace is not None:
            if not isinstance(workspace, str) or not workspace.strip():
                raise ValueError("workspace must be a nonempty path string")
            ws = os.path.realpath(workspace)
            if not os.path.isdir(ws):
                raise ValueError("workspace must be an existing directory")
        else:
            ws = os.path.join(self.project_dir(project_id), "workspace")
        os.makedirs(ws, exist_ok=True)

        run_control.run_path(self.base, f"project-{project_id}")  # 事件流即项目日志, 先验可落盘
        self._record_raw(project_id, "project.created", id=project_id,
                         title=title, workspace=ws, requirement=requirement,
                         test_commands=argv)
        return self.get(project_id)

    # ── 读 ───────────────────────────────────────────────
    def get(self, project_id: str) -> dict:
        pid = self._validate_id(project_id)
        journal = events.replay(self.base, self.run_key(pid))
        if not any(e["type"] == "project.created" for e in journal):
            raise KeyError(f"Project not found: {pid}")

        created = next(e for e in journal if e["type"] == "project.created")
        requirements = [created["requirement"]]
        messages: list[dict] = []
        runs: list[dict] = []
        acceptance: dict | None = None
        test_commands = created.get("test_commands")
        acceptance_registry = {'version': 0, 'checks': {}, 'context_refs': {}, 'limits': {}}
        latest_run: str | None = None  # 最新关联的 run; 验收只能对齐它
        revision_now = len(requirements)

        for e in journal:
            t = e["type"]
            if t == 'project.acceptance_registry.updated':
                acceptance_registry = e['registry']
            elif t == "project.message.appended":
                text = _clean_text(e.get("text", ""), "journal text")
                requirements.append(text)
                messages.append({"text": text, "revision": int(e["revision"]),
                                 "ts": e["ts"]})
                revision_now = len(requirements)
            elif t == "project.run.associated":
                run_id = self._run_id(e.get("run") or e.get("run_id"))
                latest_run = run_id
                runs.append({"run_id": run_id, "revision": int(e["revision"]),
                             "status": "pending"})
                # 验收只属于"最新 run + 当前修订": 新一轮 run 启动即宣告旧
                # 验收过期(同修订的新 run 不得继承上一轮的 accepted)。
                if acceptance and acceptance.get("status") not in (None, "invalidated"):
                    acceptance = {**acceptance, "status": "invalidated",
                                  "stale_reason": "superseded-by-new-run"}
            elif t == "project.acceptance.recorded":
                # 迟到的旧 run 验收(出现在更新的关联之后)不得覆盖最新现场;
                # 只认"当时最新 run + 当时当前修订"的验收。原始证据留在 journal。
                a_run = e.get("run") or e.get("run_id")
                a_revision = e.get("revision")
                try:
                    a_revision = int(a_revision)
                except (TypeError, ValueError):
                    a_revision = None
                if (latest_run is not None and a_run != latest_run) or (
                        a_revision is not None and a_revision != revision_now):
                    continue
                # 完整保留验收证据(checks/files/changed/revision/...), 不只留 status
                acceptance = {"status": e.get("status"),
                              "run_id": e.get("run"),
                              "revision": e.get("revision"),
                              "ts": e["ts"]}
                for extra in ("checks", "files", "changed", "removed",
                              "baseline_digest", "reason", "coverage"):
                    if e.get(extra) is not None:
                        acceptance[extra] = e[extra]
            elif t == "project.acceptance.invalidated":
                acceptance = {**(acceptance or {}),
                              "previous_status": (acceptance or {}).get('status'),
                              "status": "invalidated",
                              "revision": int(e.get("revision", 0)),
                              "ts": e["ts"]}

        # 终态刷新: 不养内存态, 现读 run 的 state.json
        for r in runs:
            state = run_control.read_state(self.base, r["run_id"])
            if state.get("status"):
                r["status"] = state["status"]

        revision = len(requirements)
        if (acceptance and acceptance.get("status") not in (None, "invalidated")
                and acceptance.get("revision") is not None
                and acceptance["revision"] != revision):
            # 验收属于当时的修订版; 需求已前进 → 旧验收作废(证据保留)
            acceptance = {**acceptance, "status": "invalidated",
                          "stale_reason": "revision-changed"}
        acceptance = self._project_acceptance(acceptance)
        status = self._project_status(runs, acceptance)
        turns = project_turns.project_turns(journal)
        planning = project_projection.latest_planning(journal)
        if requirements:  # 初始需求 = 合成的第一条 change turn(兼容性)
            first_run = (runs[0]["run_id"]
                         if runs and runs[0]["revision"] == 1 else None)
            turns.insert(0, project_projection.synthetic_initial_turn(
                requirements[0], first_run, created["ts"],
                project_turns.run_terminal_facts(journal)))
        return {
            "id": pid,
            "title": created.get("title", ""),
            "workspace": created["workspace"],
            "revision": revision,
            "requirements": requirements,
            "messages": messages,
            "test_commands": test_commands,
            "acceptance_registry": acceptance_registry,
            "runs": runs,
            "turns": turns,
            "history": project_projection.project_history(journal, runs,
                                                          requirements),
            "planning": planning,
            "status": status,
            "acceptance": acceptance,
        }

    @staticmethod
    def _run_id(value) -> str:
        if not isinstance(value, str) or not _ID_RE.fullmatch(value):
            raise ValueError("Invalid run id in journal")
        return value

    @staticmethod
    def _project_acceptance(acceptance: dict | None) -> dict | None:
        if not acceptance:
            return None
        status = acceptance.get("status")
        if status in ("accepted", "failed", "invalidated"):
            return {**acceptance, "status": status}
        return {**acceptance, "status": str(status or "unknown")}

    @staticmethod
    def _project_status(runs: list[dict], acceptance: dict | None) -> str:
        if not runs:
            return "draft"
        last = runs[-1]["status"]
        if last != "completed":
            return str(last)
        if acceptance:
            if acceptance["status"] == "accepted":
                return "accepted"
            if acceptance["status"] == "no_change":
                # no_change 是独立终局成功: 复用证据复核通过 + 调用方检查通过
                return "accepted"
            if acceptance["status"] == "failed":
                return "failed"
        return "needs_acceptance"

    def list(self) -> list[dict]:
        projects_root = os.path.join(self.base, "runs")
        if not os.path.isdir(projects_root):
            return []
        out = []
        try:
            names = sorted(os.listdir(projects_root))
        except OSError:
            return []
        for name in names:
            if name.startswith("project-"):
                try:
                    out.append(self.get(name[len("project-"):]))
                except (KeyError, ValueError):
                    continue
        return out

    # ── 写 ───────────────────────────────────────────────
    def update_acceptance_registry(self, project_id: str, raw: dict) -> dict:
        from .project_check_registry import validate_registry
        registry = validate_registry(raw)
        lease = self.acquire_lease(project_id)
        try:
            project = self.get(project_id)
            registry['version'] = project['acceptance_registry']['version'] + 1
            self.record(project_id, 'project.acceptance_registry.updated', registry=registry)
            if project.get('acceptance'):
                self.record(project_id, 'project.acceptance.invalidated', revision=project['revision'])
            return self.get(project_id)
        finally:
            lease.close()

    def append_message(self, project_id: str, text) -> dict:
        pid = self._validate_id(project_id)
        _clean_text(text, "message")
        lease = self.acquire_lease(pid)  # ExecutionLease 无 __enter__; 显式 close
        try:
            return self._append_message_locked(pid, text)
        finally:
            lease.close()

    def _append_message_locked(self, pid: str, text: str) -> dict:
        """append 的无租约本体 — 调用方必须已持有项目租约(service 复用)。"""
        _clean_text(text, "message")
        current = self.get(pid)
        revision = current["revision"] + 1
        if (current["acceptance"]
                and current["acceptance"].get("status") not in (None, "invalidated")):
            self._record_raw(pid, "project.acceptance.invalidated",
                             revision=current["revision"])
        self._record_raw(pid, "project.message.appended",
                         text=text.strip(), revision=revision)
        return {"text": text.strip(), "revision": revision,
                "project_id": pid}

    def record(self, project_id: str, event_type: str, **fields) -> dict:
        pid = self._validate_id(project_id)
        if not isinstance(event_type, str) or not event_type.startswith("project."):
            raise ValueError("event_type must start with 'project.'")
        if "\n" in event_type or len(event_type) > 120:
            raise ValueError("Invalid event_type")
        for key, value in fields.items():
            if not isinstance(key, str) or not (0 < len(key) <= 60):
                raise ValueError("Invalid field name")
            _check_key(key)
            if isinstance(value, str):
                _check_secret_values(value, "record")
                if len(value) > _MAX_FIELD:
                    raise ValueError(
                        f"field {key} too long (>{_MAX_FIELD} chars)")
        return self._record_raw(pid, event_type, **fields)

    def _record_raw(self, project_id: str, event_type: str, **fields) -> dict:
        """内部直写(含 create 前的无租约首发事件); 校验过的调用方专用。

        events.emit 的签名自带 run_id/ts/type/seq, 这些名字不能作为字段;
        调用方传 run_id= 引用真实运行时, 落盘改名为 run(events.emit 会用
        流自己的 run_id 覆盖 payload, 传同名字段会 TypeError)。
        """
        kwargs = dict(fields)
        if "run_id" in kwargs:
            kwargs["run"] = kwargs.pop("run_id")
        for reserved in _EVENT_RESERVED:
            if reserved in kwargs:
                raise ValueError(f"field {reserved} is reserved")
        return events.emit(self.base, self.run_key(project_id), event_type, **kwargs)

    # ── 项目租约 ─────────────────────────────────────────
    def acquire_lease(self, project_id: str) -> run_control.ExecutionLease:
        """跨进程互斥(文件锁)。被占 → run_control.RunBusy。"""
        return run_control.acquire_execution(self.base, self.run_key(project_id))
