# 从 Agent Tree 迁移到 AgentDiff

[AgentDiff](https://github.com/LameGz/AgentDiff) 的首个版本取自 [Agent Tree 的 4ea2c6a](https://github.com/LameGz/agent-tree/commit/4ea2c6aa2948daa5808d9b3e9e6013db21c338bb)，在独立仓库中继续开发。旧仓库保留原提交历史。两边的 Git 历史各自独立，建议另行克隆新仓库，保留原目录中的本地修改和私有配置。

## 安装

在独立的 Python 3.10+ 环境中使用本仓库的源码安装。

```sh
git clone https://github.com/LameGz/AgentDiff.git
cd AgentDiff
python -m pip install -e .
agentdiff --version
python examples/audit_demo.py --html ../audit.html
```

请核对仓库所有者为 `LameGz`。同名的第三方工具也可能提供 `agentdiff` 命令。若电脑上已有其他工具，建议在各自的虚拟环境中安装，并给 MCP 客户端填入完整的可执行文件路径。

## 入口对照

| 功能 | 新项目 | 旧项目升级后 |
| --- | --- | --- |
| 命令行 | `agentdiff team compare a.md b.md` | `agent-tree` 仍可调用相同命令 |
| MCP | `agentdiff mcp` 提供 `agentdiff_team` 等工具 | `agent-tree mcp` 和 `mcp_server.py` 仍列出 `agenttree_team` 等旧工具。两组名称都可调用 |
| 项目绑定 | `AGENTDIFF_WORKSPACE` | 继续读取 `AGENT_TREE_WORKSPACE` |
| 任务交接 | `AGENTDIFF_HANDOFF_DIR` | 同时支持 `AGENT_TREE_HANDOFF_DIR` |
| 命令行安装的数据目录 | Windows 的 `%APPDATA%/agentdiff` 或其他平台的 `~/.agentdiff` | 如果还没有新目录，会沿用原来的 `agent-tree` 或 `.agent-tree` 目录 |
| 个人计划与审计 | 当前工作区 Git 目录下的 `agentdiff/team/` | 新目录尚不存在时沿用原来的 `agent-tree/team/` |
| 共享计划与报告 | `TEAM/plan.json`、`TEAM/updates/` 和 `TEAM/audits/` | 无需改文件。`team refresh` 接受旧版生成且内容校验通过的快照，仍会保护手动修改 |
| 技能与工作台 | [skills/agentdiff/SKILL.md](../skills/agentdiff/SKILL.md)、`agentdiff serve` | 更新指向原源码目录的客户端路径后再启动 |
| Docker Compose | 服务名为 `agentdiff`，工作台默认端口 18096 | 切换前先停用占用同一端口的旧服务，按需继续挂载原有数据目录 |

如果新旧环境变量同时存在，`AGENTDIFF_*` 优先。`AGENTDIFF_HOME` 可指定安装模式下的个人目录。工具不会自动复制或合并两处数据。使用源码模式时，配置和工作台数据默认仍在各自的源码目录。如需复用，可明确设置 `AGENTDIFF_DATA` 和 `AGENTDIFF_CONFIG`。保持密钥和个人资料私有，不要把这些内容写入协作文件。

## 自己维护的业务项目

只升级工具时，业务仓库的 Git 远端、分支、提交和 `TEAM/` 都不用改。先进入业务仓库运行 `agentdiff team brief` 检查已有共享计划，或用 `agentdiff team brief --local` 查看个人计划。

如果原先交接的是 Agent Tree 源码本身，新仓库有新的远端和独立的提交历史。旧交接的作用域和代码版本无法直接套用。请保留旧记录，在新仓库重新确认任务和证据。

[审计对照](audit-comparison.md) · [团队协作](team.md) · [任务交接](task-handoff.md)
