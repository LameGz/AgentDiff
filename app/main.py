#!/usr/bin/env python3
"""AgentDiff Core CLI: offline cognitive-diff comparison, Git team coordination, handoff, and stdio MCP.

  agentdiff team init|brief|compare|share|update|refresh
  agentdiff handoff discover|save|resume --task ID
  agentdiff mcp
  agentdiff --version
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__
from .env import set_default


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="agentdiff",
        description="AgentDiff · 对比多份独立审计，发现智能体对同一项目的理解分歧，用 Git 协调分工、验收与交接。",
    )
    p.add_argument("--version", action="version", version=f"agentdiff {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("mcp", help="本地只读/受限 stdio MCP 服务（仅提供 team 与 handoff 工具，不启 HTTP 服务）")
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

    if a.cmd == "mcp":
        set_default("WORKSPACE", os.getcwd())
        for key in (
            "AGENTDIFF_WORKSPACE",
            "AGENTDIFF_HANDOFF_DIR",
            "AGENT_TREE_WORKSPACE",
            "AGENT_TREE_HANDOFF_DIR",
        ):
            if os.environ.get(key):
                os.environ[key] = os.path.abspath(os.path.expanduser(os.environ[key]))
        from .mcp import main as mcp_main
        mcp_main()
    elif a.cmd == "team":
        from .team_cli import execute
        try:
            print(execute(vars(a)))
        except (ValueError, OSError) as exc:
            print(f"team: {exc}", file=sys.stderr)
            sys.exit(1)
    elif a.cmd == "handoff":
        from .handoff import handoff
        try:
            result = handoff(**{k: v for k, v in vars(a).items() if k != "cmd"})
        except (ValueError, OSError) as exc:
            print(f"handoff: {exc}", file=sys.stderr)
            sys.exit(1)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
