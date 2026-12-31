#!/usr/bin/env python3
"""AgentDiff Core CLI: local check/verify/continue loop, cognitive-diff comparison, Git team, handoff, and stdio MCP.

  agentdiff check [--base REF] [--format text|json|html]
  agentdiff verify [--name LABEL] [--spec PATH:LINE] -- <command...>
  agentdiff continue save|show [--task default]
  agentdiff team init|brief|compare|decide|share|update|refresh
  agentdiff handoff discover|save|resume --task ID
  agentdiff mcp
  agentdiff --version
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from . import __version__
from .env import set_default


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="agentdiff",
        description="AgentDiff · 面向一人多 AI 与小团队的本地改动体检、验证保鲜、脏现场交接与认知分歧对照。",
    )
    p.add_argument("--version", action="version", version=f"agentdiff {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("mcp", help="本地只读/受限 stdio MCP 服务（不启 HTTP 服务）")

    chk = sub.add_parser("check", help="零配置检查当前工作区改动影响面、失效验证、测试削弱与多 worktree 碰撞")
    chk.add_argument("--workspace", default=".", help="目标 Git 工作区，默认当前目录")
    chk.add_argument("--base", help="额外对比从指定基线提交到 HEAD 的累计改动，如 main 或 HEAD~1")
    chk.add_argument("--format", choices=["text", "json", "html"], default="text")
    chk.add_argument("--output", help="另存 UTF-8 报告，仅新建文件")

    ver = sub.add_parser("verify", help="运行本地验证命令并记录覆盖文件指纹，改动后自动标为过期")
    ver.add_argument("--workspace", default=".", help="目标 Git 工作区，默认当前目录")
    ver.add_argument("--name", help="可选验证标签，默认自动取命令或 Spec 引用")
    ver.add_argument("--spec", help="可选绑定 Spec 条目（如 SPEC.md:18），源码或条目变化即提示过期")
    ver.add_argument("--list", dest="list_records", action="store_true", help="查看当前所有验证记录的新鲜度")
    ver.add_argument("--clear", nargs="?", const="*", help="清理指定 ID 的验证记录，或不传 ID 清空全部")
    ver.add_argument("--timeout", type=int, default=300, help="命令超时秒数，默认 300")
    ver.add_argument("--json", dest="as_json", action="store_true", help="以 JSON 输出结果")
    ver.add_argument("command", nargs=argparse.REMAINDER, help="待执行的本地验证命令，写在 -- 之后")

    cont = sub.add_parser("continue", help="支持脏工作区的同机一键换窗口 / 换 AI 交接")
    cont_actions = cont.add_subparsers(dest="action", required=True)
    csave = cont_actions.add_parser("save", help="保存当前硬事实与软上下文")
    cshow = cont_actions.add_parser("show", help="读取交接并核对当前工作区是否漂移")
    for command in (csave, cshow):
        command.add_argument("--workspace", default=".", help="目标 Git 工作区，默认当前目录")
        command.add_argument("--task", default="default", help="任务标识，默认 default")
        command.add_argument("--json", dest="as_json", action="store_true", help="以 JSON 输出结果")
    csave.add_argument("--done", required=True, help="已经完成的工作")
    csave.add_argument("--next", required=True, help="下一步")
    csave.add_argument("--goal", help="当前目标")
    csave.add_argument("--decision", help="已确认的选择")
    csave.add_argument("--blocker", help="阻塞或风险")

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
    elif a.cmd == "check":
        from . import check_continue
        try:
            if a.output and Path(a.output).exists():
                raise ValueError("目标文件已存在，请另选新文件名")
            report = check_continue.check(a.workspace, base=a.base)
            if a.format == "json":
                content = json.dumps(report, ensure_ascii=False, indent=2)
            elif a.format == "html":
                content = check_continue.format_check_html(report)
            else:
                content = check_continue.format_check_text(report)
            if a.output:
                with Path(a.output).open("x", encoding="utf-8", newline="\n") as fh:
                    fh.write(content)
                print("已保存检查报告")
            else:
                print(content, end="" if content.endswith("\n") else "\n")
        except (ValueError, OSError) as exc:
            print(f"check: {exc}", file=sys.stderr)
            sys.exit(1)
    elif a.cmd == "verify":
        from . import verify_store
        try:
            if a.clear is not None:
                res = verify_store.clear(a.workspace, record_id=None if a.clear == "*" else a.clear)
                print(json.dumps(res, ensure_ascii=False, indent=2))
                return
            if a.list_records:
                items = verify_store.evaluate(a.workspace)
                if a.as_json:
                    print(json.dumps(items, ensure_ascii=False, indent=2))
                elif not items:
                    print("当前仓库尚无验证记录。示例：agentdiff verify -- pytest tests/test_a.py")
                else:
                    for rec in items:
                        spec_tag = f" [Spec {rec['spec']['ref']}]" if rec.get("spec") else ""
                        extra = f"（变化: {', '.join(rec['changed_files'])}）" if rec["changed_files"] else ""
                        print(f"[{rec['status']}] {rec['id']} · {rec['label']}{spec_tag}{extra}")
                return
            cmd = list(a.command or [])
            if cmd and cmd[0] == "--":
                cmd = cmd[1:]
            res = verify_store.run_and_record(
                a.workspace, cmd, name=a.name, spec_ref=a.spec,
                timeout=a.timeout, capture_output=a.as_json,
            )
            if a.as_json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                spec_tag = f" · Spec {res['spec']['ref']}" if res.get("spec") else ""
                print(f"[agentdiff verify] {res['status']} (exit={res['exit_code']}) · "
                      f"{res['label']}{spec_tag} · 绑定 {len(res['covered_files'])} 个文件")
            if res["exit_code"] != 0:
                sys.exit(res["exit_code"])
        except (ValueError, OSError) as exc:
            print(f"verify: {exc}", file=sys.stderr)
            sys.exit(1)
    elif a.cmd == "continue":
        from . import check_continue
        try:
            if a.action == "save":
                res = check_continue.continue_save(
                    a.workspace, task=a.task, done=a.done, next=a.next,
                    goal=a.goal, decision=a.decision, blocker=a.blocker,
                )
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                res = check_continue.continue_show(a.workspace, task=a.task)
                if a.as_json:
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                else:
                    print(check_continue.format_continue_text(res), end="")
        except (ValueError, OSError) as exc:
            print(f"continue: {exc}", file=sys.stderr)
            sys.exit(1)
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
