#!/usr/bin/env python3
"""agentdiff MCP server: 把编排服务包成 MCP 工具(stdio, 零密钥零状态薄壳)。

设计原则:
  - 编排与运行事件交给服务进程(127.0.0.1:18096, key 走 secrets.env)。
  - agentdiff_handoff 仅在启动绑定的工作区核对 Git 并读写独立的交接事件，与 CLI 共用实现。
  - agentdiff_team 只读启动工作区的共享计划、更新、独立审计与 Git 影响，不访问个人记录。
  - stdio JSON-RPC(MCP 2024-11-05 协议) ↔ HTTP 互译; SSE 事件轮询映射成 progress 通知,
    agent 端像看直播一样收到每步 派活/研判/打回/收口;
  - 服务没起就自动拉起 `app.main serve`(子进程输出重定向到日志文件, 不污染 stdio 协议通道)
    ——源码态/uvx 安装态同一命令(`-m app.main` 对两者都成立);
  - 诊断信息一律走 stderr, stdout 只说协议。

接入(uvx 一行, 无需 clone 仓库):
  {"mcpServers": {"agentdiff": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/LameGz/AgentDiff", "agentdiff", "mcp"]}}}
源码开发者仍可注册旧路径: {"command": "python", "args": ["<repo>/mcp_server.py"]}(薄壳转发本模块)。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from .env import setting

from . import __version__
from .paths import default_home, repo_root
from .extension_tools import TOOLS as EXTENSION_TOOLS, dispatch as extension_dispatch

BASE = "http://127.0.0.1:18096"
PROTOCOL = "2024-11-05"
RUN_TIMEOUT_S = 900


def _log(msg: str) -> None:
    print(f"[agentdiff-mcp] {msg}", file=sys.stderr, flush=True)


def _service_log_path() -> str:
    home = default_home()
    data = os.path.join(home, "data")
    os.makedirs(data, exist_ok=True)
    return os.path.join(data, "mcp-service.log")


def _http(method: str, path: str, body: dict | None = None, timeout: float = 30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _service_up() -> bool:
    try:
        _http("GET", "/api/health", timeout=3)
        return True
    except Exception:
        return False


def ensure_service() -> bool:
    """服务没起就拉起 `python -m app.main serve`(它自己会加载 secrets.env), 至多等 30s。

    cwd 定位: 源码态用仓库根(-m 需要 app/ 可导入), 安装态 venv 自带包、cwd 无所谓。
    """
    if _service_up():
        return True
    _log("服务未运行, 拉起 agentdiff serve …")
    logf = open(_service_log_path(), "ab")
    subprocess.Popen([sys.executable, "-m", "app.main", "serve", "--no-browser"],
                     cwd=repo_root() or default_home(), stdout=logf, stderr=subprocess.STDOUT)
    for _ in range(60):
        if _service_up():
            _log("服务已就绪")
            return True
        time.sleep(0.5)
    return False


# ── 宿主识别 + 连接心跳(前端 AGENTS 区的"已连接"数据源) ──────
def detect_client() -> str:
    """识别拉起本 MCP server 的宿主 agent: 环境变量指纹优先, 父进程命令行兜底。

    AGENTDIFF_CLIENT_NAME 可强制覆盖(诊断/自定义客户端)。
    """
    override = setting("CLIENT_NAME", "").strip()
    if override:
        return override
    env = os.environ
    if env.get("CLAUDECODE") or env.get("CLAUDE_CODE_ENTRYPOINT"):
        return "Claude Code"
    if env.get("CURSOR_TRACE_ID") or env.get("CURSOR_AGENT"):
        return "Cursor"
    if env.get("ZCODE_SESSION") or env.get("ZCODE"):
        return "ZCode"
    cmd = ""
    try:
        if os.path.exists("/proc"):
            with open(f"/proc/{os.getppid()}/cmdline", "rb") as fh:  # noqa: SIM115
                cmd = fh.read().decode(errors="ignore").lower()
        else:
            out = subprocess.run(
                ["wmic", "process", f"processid={os.getppid()}", "get", "commandline"],
                capture_output=True, text=True, timeout=5).stdout
            cmd = (out or "").lower()
        for key, name in (("zcode", "ZCode"), ("claude", "Claude Code"),
                          ("codex", "Codex"), ("cursor", "Cursor"),
                          ("gemini", "Gemini CLI"), ("hermes", "Hermes"),
                          ("opencode", "OpenCode"), ("windsurf", "Windsurf"),
                          ("opencaw", "OpenClaw"), ("trae", "Trae")):
            if key in cmd:
                return name
    except Exception:  # noqa: BLE001 — 识别失败不挡协议
        pass
    return "MCP Client"


def start_heartbeat() -> None:
    """daemon 线程: 每 30s 向服务报一次心跳(服务 90s TTL 判离线)。失败静默——
    心跳只是状态展示, 绝不影响工具调用。"""
    name = detect_client()

    def beat() -> None:
        while True:
            try:
                _http("POST", "/api/agents/heartbeat",
                      {"name": name, "via": "mcp"}, timeout=5)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(30)

    threading.Thread(target=beat, daemon=True, name="at-heartbeat").start()
    _log(f"宿主识别: {name} · 心跳已启动")


# ── 工具实现 ──────────────────────────────────────────────
def tool_start(_: dict) -> str:
    if not ensure_service():
        return f"✗ 服务拉起失败(看 {_service_log_path()})"
    st = _http("GET", "/api/setup")
    runs = _http("GET", "/api/runs")["runs"][:5]
    lines = [f"✓ agentdiff 服务就绪 · {BASE}",
             f"  配置就绪: {st['ready']} · Jev: {st['jev']} · 技能 {st['skills']} 个",
             f"  缺 key: {', '.join(st['missing_keys']) or '无'}",
             "  最近 runs: " + (", ".join(f"{r['run_id'][-12:]}({r['status']})" for r in runs) or "无")]
    return "\n".join(lines)


def tool_run(a: dict) -> str:
    if not ensure_service():
        return f"✗ 服务拉起失败(看 {_service_log_path()})"
    body = {"requirement": a["requirement"], "packs": a.get("packs") or []}
    if a.get("template"):
        body["template"] = a["template"]
    rid = _http("POST", "/api/run", body, timeout=60)["run_id"]
    watch = f"{BASE}/#watch={rid}"
    if not a.get("wait", True):
        return json.dumps({"run_id": rid, "watch_url": watch,
                           "hint": "wait=false: 编排已在后台跑, 用 agentdiff_events/agentdiff_result 取进展"},
                          ensure_ascii=False)
    # 轮询事件流 → progress 通知(每步派活/研判/收口实时上报)
    seen, n = 0, 0
    deadline = time.time() + RUN_TIMEOUT_S
    evts: list = []
    while time.time() < deadline:
        evts = _http("GET", f"/api/events/{rid}/all").get("events", [])
        fresh = evts[seen:]
        seen = len(evts)
        for e in fresh:
            n += 1
            t = e.get("type", "")
            if t == "step.started":
                _progress(a, n, f"▸ [{e.get('step')}] {e.get('title') or ''} 开始")
            elif t == "step.completed":
                _progress(a, n, f"✓ [{e.get('step')}] {e.get('provider') or ''} 产出 {e.get('chars')} 字符")
            elif t == "jev.note":
                _progress(a, n, f"◆ Jev 研判 {e.get('difficulty')} p={e.get('confidence')}")
            elif t == "flow.planned":
                _progress(a, n, f"主脑编排 {e.get('count')} 步")
            elif t == "step.escalated":
                _progress(a, n, f"▲ [{e.get('step')}] 升档 {e.get('from_tier')}→{e.get('to_tier')}")
            elif t == "step.risk_gate" and e.get("verdict") != "pass":
                _progress(a, n, f"风险闸 {e.get('verdict')}")
            elif t in ("run.completed", "run.failed", "run.cancelled"):
                _progress(a, n, "■ 收口" if t == "run.completed" else "■ 已取消" if t == "run.cancelled" else "✗ 失败")
        if any(e.get("type") in ("run.completed", "run.failed", "run.cancelled") for e in evts):
            break
        time.sleep(2)
    done = [e for e in evts if e.get("type") in ("run.completed", "run.failed", "run.cancelled")]
    status = done[-1]["type"].split(".", 1)[1] if done else "running"
    out = {"run_id": rid, "status": status, "watch_url": watch,
           "cost_usd": done[0].get("cost_usd") if done else None,
           "usage": done[0].get("usage") if done else None,
           "steps": sum(1 for e in evts if e.get("type") == "step.completed")}
    try:
        md = urllib.request.urlopen(f"{BASE}/api/runs/{rid}/result", timeout=10).read().decode()
        out["result_chars"] = len(md)
        out["result_preview"] = md[:500]
    except Exception:
        pass
    return json.dumps(out, ensure_ascii=False, indent=1)


def tool_status(_: dict) -> str:
    runs = _http("GET", "/api/runs")["runs"]
    mon = _http("GET", "/api/monitor")
    lines = [f"runs {len(runs)} 场 · 当前: {mon['current']['run_id'] if mon['current'] else '—'}",
             f"forks 总计 {mon['forks']['total']} · 技能 {mon['skills']['total']}(含包 {mon['skills']['packs']})"]
    lines += [f"  {r['run_id'][-12:]} {r['status']} {r.get('template') or 'auto'}" for r in runs[:10]]
    return "\n".join(lines)


def tool_result(a: dict) -> str:
    md = urllib.request.urlopen(f"{BASE}/api/runs/{a['run_id']}/result", timeout=15).read().decode()
    cap = int(a.get("max_chars", 4000))
    return md[:cap] + (f"\n…(共 {len(md)} 字符, 截断)" if len(md) > cap else "")


def tool_events(a: dict) -> str:
    evts = _http("GET", f"/api/events/{a['run_id']}/all").get("events", [])
    keep = ("run.", "step.started", "step.completed", "step.failed", "jev.note",
            "skill.injected", "skill.activated", "step.escalated", "step.risk_gate")
    lines = [f"{e.get('type')} | {e.get('step') or ''} | {e.get('provider') or ''} | "
             f"{str(e.get('chars') or e.get('confidence') or e.get('verdict') or '')[:12]}"
             for e in evts if e.get("type", "").startswith(tuple(keep[:1])) or e.get("type") in keep]
    return f"共 {len(evts)} 事件:\n" + "\n".join(lines)


def tool_revise(a: dict) -> str:
    r = _http("POST", f"/api/runs/{a['run_id']}/revise",
              {"step": a["step"], "instruction": a["instruction"],
               "propagate": bool(a.get("propagate"))}, timeout=60)
    return json.dumps(r, ensure_ascii=False)


def tool_skills(_: dict) -> str:
    cats = _http("GET", "/api/skills")["cats"]
    lines = []
    for c in cats:
        lines.append(f"▍{c['cat']}({len(c['items'])}): " +
                     ", ".join(f"{s['name']}{('(包)') if s.get('mode') == 'pack' else ''}"
                               for s in c["items"][:8]))
    return "\n".join(lines)


def tool_free(_: dict) -> str:
    """免费模型雷达: OpenRouter $0 目录 + opencode zen 免费档 + 本机已接入对照。"""
    return json.dumps(_http("GET", "/api/models/free", timeout=60), ensure_ascii=False, indent=1)


def tool_calibration(_: dict) -> str:
    data_dir = os.path.join(default_home(), "data")
    r = subprocess.run([sys.executable, "-m", "app.calibration", "--data", data_dir],
                       capture_output=True, text=True, timeout=120)
    return (r.stdout or r.stderr)[-2000:]


TOOLS = [
    {"name": "agentdiff_start", "description": "启动/检查 agentdiff 编排服务(没起自动拉起), 返回配置与最近 runs",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "agentdiff_run", "description": "发起一次多智能体编排: 主脑自动规划→Jev 研判→分档派活→审计→收口。默认等待并实时上报每步进展",
     "inputSchema": {"type": "object", "required": ["requirement"],
                     "properties": {"requirement": {"type": "string", "description": "一句话需求"},
                                    "template": {"type": "string", "description": "可选模板名, 缺省主脑自动编排"},
                                    "packs": {"type": "array", "items": {"type": "string"}, "description": "钉选注入的技能包 id"},
                                    "wait": {"type": "boolean", "description": "等待收口(默认 true); false 则只返回 run_id 与 watch_url"}}},
     },
    {"name": "agentdiff_status", "description": "监测后台: runs 列表/forks 计数/技能库概览",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "agentdiff_result", "description": "取一场编排的交付包(markdown)",
     "inputSchema": {"type": "object", "required": ["run_id"],
                     "properties": {"run_id": {"type": "string"}, "max_chars": {"type": "number"}}}},
    {"name": "agentdiff_events", "description": "取一场编排的完整事件流(谁在几点被派了什么/研判了什么)",
     "inputSchema": {"type": "object", "required": ["run_id"],
                     "properties": {"run_id": {"type": "string"}}}},
    {"name": "agentdiff_revise", "description": "对已完成编排的某个产物下修改意见(工作层修订, 可选传播下游)",
     "inputSchema": {"type": "object", "required": ["run_id", "step", "instruction"],
                     "properties": {"run_id": {"type": "string"}, "step": {"type": "string"},
                                    "instruction": {"type": "string"}, "propagate": {"type": "boolean"}}}},
    {"name": "agentdiff_skills", "description": "列出技能库(白盒: 派遣式技能与装备包)",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "agentdiff_calibration", "description": "Jev 阈值校准统计(决策-结果配对, p 分桶成功率与建议阈值)",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "agentdiff_free", "description": "扫描免费模型(OpenRouter $0 + opencode zen 免费档), 可一键接入为 light 档",
     "inputSchema": {"type": "object", "properties": {}}},
    *EXTENSION_TOOLS,
]


def _progress(args: dict, n: int, msg: str) -> None:
    """SSE 事件 → MCP progress 通知(客户端给了 progressToken 才发)。"""
    token = ((args.get("_meta") or {}).get("progressToken"))
    if token is None:
        return
    _write({"jsonrpc": "2.0", "method": "notifications/progress",
            "params": {"progressToken": token, "progress": n, "message": msg}})


def _write(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _dispatch(name: str, args: dict) -> str:
    if name.startswith('agenttree_'):
        name = 'agentdiff_' + name.removeprefix('agenttree_')
    if name in {tool['name'] for tool in EXTENSION_TOOLS}:
        return extension_dispatch(name, args or {}, _http, ensure_service)
    table = {
        "agentdiff_start": tool_start,
        "agentdiff_run": tool_run,
        "agentdiff_status": tool_status,
        "agentdiff_result": tool_result,
        "agentdiff_events": tool_events,
        "agentdiff_revise": tool_revise,
        "agentdiff_skills": tool_skills,
        "agentdiff_calibration": tool_calibration,
        "agentdiff_free": tool_free,
    }
    fn = table.get(name)
    if fn is None:
        raise KeyError(name)
    return fn(args or {})


def _registration():
    """Advertise a single tool family for each launcher. Both names dispatch identically."""
    launcher = os.path.splitext(os.path.basename(sys.argv[0]))[0].lower()
    if launcher in {'agent-tree', 'mcp_server'}:
        return 'agent-tree', [
            {**tool, 'name': tool['name'].replace('agentdiff_', 'agenttree_', 1),
             'description': tool['description'].replace('agentdiff_', 'agenttree_')}
            for tool in TOOLS
        ]
    return 'agentdiff', TOOLS


def main() -> None:
    server_name, tools = _registration()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    _log(f"MCP server 启动 · 服务端 {BASE} · 工具 {len(TOOLS)} 个")
    start_heartbeat()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        method = msg.get("method", "")
        if method.startswith("notifications/"):  # initialized/cancelled 等, 无需应答
            continue
        mid = msg.get("id")
        try:
            if method == "initialize":
                pver = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
                result = {"protocolVersion": pver, "capabilities": {"tools": {}},
                          "serverInfo": {"name": server_name, "version": __version__}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": tools}
            elif method == "tools/call":
                p = msg.get("params") or {}
                # MCP 规范: progressToken 在 params._meta——透传给工具, progress 通知才找得到收件人
                args = {**(p.get("arguments") or {}), "_meta": p.get("_meta") or {}}
                text = _dispatch(p.get("name", ""), args)
                result = {"content": [{"type": "text", "text": text}], "isError": False}
            else:
                _write({"jsonrpc": "2.0", "id": mid,
                        "error": {"code": -32601, "message": f"unknown method {method}"}})
                continue
            _write({"jsonrpc": "2.0", "id": mid, "result": result})
        except Exception as exc:  # noqa: BLE001 — 工具故障按 isError 回给客户端, 不崩协议
            _write({"jsonrpc": "2.0", "id": mid,
                    "result": {"content": [{"type": "text", "text": f"✗ {exc}"}], "isError": True}})


if __name__ == "__main__":
    main()
