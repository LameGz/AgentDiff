---
description: AgentDiff 核心命令速查：独立审计对比、团队分工看板与 Git 任务交接
argument-hint: '[compare|brief|resume] [参数]'
---

AgentDiff 为纯本地离线 CLI（不启动 HTTP 服务），常用入口：

1. **独立审计认知分歧对比**：
   - 比较指定文件：`agentdiff team compare ../a.md ../b.md --format html --output ../audit.html`
   - 比较共享审计目录：`agentdiff team compare`（读取 `TEAM/audits/*.md`）
   - 导出语义分组输入包：`agentdiff team compare ../a.md ../b.md --format prompt --output ../packet.json`
2. **团队分工与变更复核**：
   - 初始化个人计划：`agentdiff team init --goal "<目标>" --watch <路径> --owner <名字>`
   - 查看看板：`agentdiff team brief [--shared|--local] [--member <名字>]`
   - 共享计划与刷新快照：`agentdiff team share` / `agentdiff team refresh`
3. **跨设备/智能体 Git 任务交接**：
   - 扫描依赖预览：`agentdiff handoff discover --workspace . --task <任务名> --plan <plan.json>`
   - 保存/恢复交接：`agentdiff handoff save --task <任务名> --done "..." --next "..."` / `agentdiff handoff resume --task <任务名>`
4. **本地 stdio MCP**：`agentdiff mcp`（仅提供 `agentdiff_team` 与 `agentdiff_handoff`）。
