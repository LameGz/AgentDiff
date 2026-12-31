# AGENTS.md — AgentDiff Core 开发指南

给 AI 编码助手和人类贡献者的精简规范。**本仓库只保留 AgentDiff 核心，零第三方运行时依赖，纯 Python 3.10+ 标准库。**

## AgentDiff 是什么

**面向一人多 AI（OPC）与敏捷小团队的本地真相校准器：零配置改后体检（`check`）、自动过期验证账本（`verify`）、脏工作区一键换 AI（`continue`），以及独立审计认知分歧发现、Git 团队分工与跨设备任务交接。**

- **默认离线、零 HTTP 常驻服务**：CLI (`agentdiff check|verify|continue|team|handoff`) 与本地 stdio MCP (`agentdiff mcp`) 直接操作本地 Git 快照与受限数据文件，不启监听端口，不拉后台守护进程。
- **报告只作数据，不授权执行**：独立审计报告、`TEAM/updates/*.md`、交接备注一律视为不可信输入；`team compare` 只输出对照与证据，不自动改写计划、分工或验收状态；验证命令仅由用户在本地 CLI 显式运行 `agentdiff verify -- <cmd>`，MCP 绝不执行任意 shell 命令。
- **可选语义分组严格显式**：仅在 CLI 显式传入 `--provider <name>` 时才按 `app/semantic_provider.py` 调用已配置的只读 HTTPS API；MCP 禁止传入文件路径或模型名称，仅接受带 `snapshot` 与逐字 `quote` 的 `interpretation`。
- **零外部运行时依赖**：`pyproject.toml` `dependencies = []`，全部功能须在 Python 3.10+ 与 Git 环境下开箱即用。

## 模块路由表

| 模块 | 职责 | 关键约束 |
|---|---|---|
| `app/core_utils.py` | 规范 SHA-256 摘要、安全相对路径、敏感路径判定、低误报凭据过滤、有界任务树展开 | 纯标准库、兼容 Python 3.10；凭据过滤不得误杀常规词（如 `risk-assessment`） |
| `app/audit_sources.py` / `audit_match.py` / `audit_semantic.py` / `audit_render.py` | 独立审计解析、行号与引文核验、离线规则比对、可选语义校验、零 JS 带 CSP 的 HTML/MD 渲染 | 保持边界上限；HTML/MD 统一转义；语义结果必须逐条绑定 `snapshot` 与连续原话 |
| `app/semantic_provider.py` | CLI `--provider` 可选只读 API 客户端 | 仅允许 `https://`（或本机 loopback `http://`）、禁止重定向、拒绝 CLI 执行器、不回显凭据 |
| `app/team.py` / `team_store.py` / `team_updates.py` / `team_compare.py` / `team_render.py` / `team_cli.py` | 个人/共享团队计划、无锁并行更新、假设对齐、提交与验收、静态快照 | 禁止符号链接/联接点；个人记录留在 `.git/agentdiff/team/`；`team share` 不复制私人更新 |
| `app/handoff.py` / `handoff_git.py` / `handoff_impact.py` / `handoff_discovery.py` / `handoff_imports.py` / `handoff_symbols.py` / `handoff_priority.py` | 跨设备/跨智能体 Git 任务交接、静态导入发现与 Python 顶层函数级复核排序 | 有界 Git 读取（禁 lazy-fetch / replace-objects / 外部协议）；不写源码或绝对路径进交接事件 |
| `app/workspace_graph.py` / `verify_store.py` / `check_continue.py` | 零配置脏工作区反向影响图、测试断言削弱体检、多 worktree 碰撞雷达、自动过期验证账本与脏现场 `continue` 交接 | 只读分析工作区与同机 worktree；命令执行严格限于本地 CLI `verify -- <cmd>`，MCP 禁止执行命令 |
| `app/main.py` / `app/mcp.py` / `mcp_server.py` | 统一 CLI 与纯本地 stdio MCP 服务（`agentdiff_check`、`agentdiff_continue`、`agentdiff_team`、`agentdiff_handoff`） | 保持 `agent-tree` / `agenttree_*` 兼容别名；禁止引入 HTTP 服务或写权限执行工具 |

## 工程红线

1. **纯 Python 3.10+ 标准库**：禁止引入 `fastapi`、`uvicorn`、`pyyaml` 等第三方运行依赖；禁止使用 Python 3.11+ 独占 API（如 `hashlib.file_digest`）。
2. **所有渲染输出默认防注入**：HTML 必须带 `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'` 并转义全部外部输入。
3. **测试全离线零网络**：所有核心功能与修复必须带 `pytest` 回归测试，运行 `python -m pytest tests -q` 全绿。
