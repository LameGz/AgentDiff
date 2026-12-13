#!/usr/bin/env python3
"""agentdiff 统一 CLI(uvx/pipx 安装后的 `agentdiff` 命令; 源码态 `python -m app.main`)。

  agentdiff serve [--no-browser] [--port N]   起编排服务(源码态等价 python run.py)
  agentdiff mcp                                stdio MCP 壳(注册进 agent/MCP 客户端)
  agentdiff open                               浏览器打开工作台
  agentdiff status                             服务状态 + 配置完成度
  agentdiff team init|brief|compare|share|update|refresh   审计对照、项目分工与变更复核
  agentdiff handoff discover|save|resume --task ID   扫描依赖或交接 Git 任务

数据目录(paths.default_home):
  源码模式  = 仓库根(data/ config.yaml secrets.env 全在 repo, 行为与 run.py 一致)
  安装模式  = 用户目录(Windows %APPDATA%/agentdiff, 其他 ~/.agentdiff;
              AGENTDIFF_HOME 可覆盖)。首启从包内 config.default.yaml 拷贝底版。
"""
from __future__ import annotations

import argparse
import os
import sys
import webbrowser

from .env import set_default, setting

from . import __version__
from . import paths
from .paths import default_home, repo_root, user_home

DEFAULT_PORT = 18096


def base_url(port: int = DEFAULT_PORT) -> str:
    return f"http://127.0.0.1:{port}"


def _prepare_home() -> str:
    """数据/配置/工作流目录就位 + 环境变量注入(import app.server 之前必须完成)。"""
    home = default_home()
    os.makedirs(os.path.join(home, "data"), exist_ok=True)
    os.makedirs(paths.DEFAULT_WORKFLOWS, exist_ok=True)
    cfg = os.path.join(home, "config.yaml")
    if not os.path.exists(cfg):
        import shutil
        shutil.copyfile(paths.DEFAULT_CONFIG, cfg)  # 首启: 包内/仓库默认配置作底版
    set_default("DATA", os.path.join(home, "data"))
    set_default("CONFIG", cfg)
    # 密钥: 真环境变量 > {home}/secrets.env > 包内(安装态一般没有, resolve 容忍不存在)
    from app.secrets import resolve
    for base in (home, os.path.dirname(os.path.abspath(__file__))):
        for k, v in resolve(base).items():
            os.environ.setdefault(k, v)
    root = repo_root()
    if root:
        os.chdir(root)  # 源码态: 保持 run.py 的 cwd 语义(bench/相对路径兼容)
    return home


def cmd_serve(no_browser: bool = False, port: int = DEFAULT_PORT) -> None:
    import json
    import threading
    import time
    import urllib.request

    home = _prepare_home()

    import uvicorn
    from app.server import app

    base = base_url(port)
    print(flush=True)
    print(f"  AgentDiff · 项目协作工作台 · v{__version__}", flush=True)
    print("  " + "─" * 46, flush=True)
    print(f"  服务      {base}", flush=True)
    print(f"  界面      {base}/   (未构建新前端时为内置单文件版)", flush=True)
    print(f"  接口文档  {base}/docs        ← FastAPI/OpenAPI, 全部端点可试", flush=True)
    print(f"  部署引导  {base}/api/setup    ← 缺哪些 key, 一目了然", flush=True)
    print(f"  数据目录  {setting('DATA')}", flush=True)
    print("  " + "─" * 46, flush=True)

    t = threading.Thread(target=lambda: uvicorn.run(
        app, host="127.0.0.1", port=port, log_level="warning"), daemon=True)
    t.start()
    st = None
    for _ in range(40):
        try:
            with urllib.request.urlopen(f"{base}/api/setup", timeout=2) as r:
                st = json.loads(r.read().decode())
            break
        except Exception:
            time.sleep(0.25)
    if not no_browser:
        try:
            webbrowser.open(base + "/")
        except Exception:
            pass
    if st:
        if st["ready"]:
            print(f"  ✓ 连接成功 · 配置就绪 · 技能 {st['skills']} · "
                  f"Jev 决策模型 {'✓' if st['jev'] else '未配(可选)'}", flush=True)
            print("  ▶ 现在就可以: 网页一句话需求, 或 POST /api/run", flush=True)
        else:
            print(f"  ⚠ 服务已起, 但 {st['hint']}", flush=True)
            print("    填好后无需重启——保存即生效, 重试 /api/setup 看 ready:true", flush=True)
    print(flush=True)
    try:
        while t.is_alive():
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\nbye")


def cmd_open() -> int:
    webbrowser.open(base_url() + "/")
    print(f"已请求系统浏览器打开 {base_url()}/")
    return 0


def cmd_status() -> int:
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"{base_url()}/api/setup", timeout=3) as r:
            st = json.loads(r.read().decode())
    except Exception:
        print(f"✗ 服务未运行({base_url()})。启动: agentdiff serve")
        return 1
    print(f"✓ 服务运行中 · {base_url()} · v{__version__}")
    print(f"  配置就绪: {st['ready']} · Jev 决策模型: {'✓' if st['jev'] else '未配(可选)'} · "
          f"技能 {st['skills']} 个")
    if not st["ready"]:
        print(f"  ⚠ {st['hint']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="agentdiff",
        description="AgentDiff · 对比多份独立审计，发现智能体对同一项目的理解分歧，跟进分工与变更复核。")
    p.add_argument("--version", action="version", version=f"agentdiff {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    ps = sub.add_parser("serve", help="起编排服务(源码态等价 python run.py)")
    ps.add_argument("--no-browser", action="store_true", help="不自动打开浏览器(MCP 拉起场景)")
    ps.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口(默认 {DEFAULT_PORT})")
    sub.add_parser("mcp", help="stdio MCP 壳(注册进 MCP 客户端)")
    sub.add_parser("open", help="浏览器打开工作台")
    sub.add_parser("status", help="服务状态 + 配置完成度")
    from . import team_cli
    team_cli.register(sub)
    transfer = sub.add_parser("handoff", help="按仓库、分支、任务保存或读取交接")
    actions = transfer.add_subparsers(dest="action", required=True)
    save = actions.add_parser("save", help="保存明确选定的工作信息")
    resume = actions.add_parser("resume", help="核对本地代码并读取交接")
    discover = actions.add_parser("discover", help="只读检查已提交代码的导入关系，预览遗漏的任务依赖")
    for command in (save, resume, discover):
        command.add_argument("--workspace", default=".", help="目标 Git 工作区，默认当前目录")
        command.add_argument("--task", required=True, help="同项目分支内的稳定任务标识")
    save.add_argument("--done", required=True, help="已经完成的工作")
    save.add_argument("--next", required=True, help="下一步")
    save.add_argument("--decision", default=argparse.SUPPRESS, help="已确认的决定")
    save.add_argument("--blocker", default=argparse.SUPPRESS, help="待处理的问题")
    save.add_argument("--after", action="append", help="接续的版本 ID，合并时每个版本传一次")
    save.add_argument("--plan", help="绑定本地 plan.json 原始任务依赖和声明范围，用于换机复核")
    save.add_argument("--declared-only", action="store_true", help="与 --plan 配合，仅按声明范围复核，兼容旧版")
    discover.add_argument("--plan", required=True, help="要检查的本地 plan.json，不会改写文件")
    resume.add_argument("--inspect", action="store_true", help="人工查看同一范围内待核对的候选记录")
    return p


def main(argv: list[str] | None = None) -> None:
    a = build_parser().parse_args(argv)

    if a.cmd == "serve":
        cmd_serve(no_browser=a.no_browser, port=a.port)
    elif a.cmd == "mcp":
        # _prepare_home may change cwd. Bind local handoffs to the caller's project first.
        set_default("WORKSPACE", os.getcwd())
        for key in ("AGENTDIFF_WORKSPACE", "AGENTDIFF_HANDOFF_DIR",
                    "AGENT_TREE_WORKSPACE", "AGENT_TREE_HANDOFF_DIR"):
            if os.environ.get(key):
                os.environ[key] = os.path.abspath(os.path.expanduser(os.environ[key]))
        _prepare_home()
        from .mcp import main as mcp_main
        mcp_main()
    elif a.cmd == "open":
        cmd_open()
    elif a.cmd == "status":
        sys.exit(cmd_status())
    elif a.cmd == "team":
        from .team_cli import execute
        try:
            print(execute(vars(a)))
        except (ValueError, OSError) as exc:
            print(f"team: {exc}", file=sys.stderr)
            sys.exit(1)
    elif a.cmd == "handoff":
        import json
        from .handoff import handoff
        try:
            result = handoff(**{k: v for k, v in vars(a).items() if k != "cmd"})
        except (ValueError, OSError) as exc:
            print(f"handoff: {exc}", file=sys.stderr)
            sys.exit(1)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
