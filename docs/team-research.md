# 五个人改不同的文件，为什么还会把照片存两遍？

在[五人相册计划](./examples/team-five.json)里，林岚的智能体知道相册可能已经写入，只是回执丢了，建议暂停（`receipt=hold`）。陈默的智能体沿用队列超时重试的经验，准备再写一次（`receipt=retry`）。两份代码可以顺利合并。用户重启应用后，却可能看到两张一样的照片。

计划里特意留空了 `decisions`。再次写入时，相册能否识别同一笔请求？两人可以模拟回执丢失后连续重启两次，检查相册里有几张照片，再约定恢复策略。许宁据此复核界面，周航和叶青可以继续做 Windows 文件命名和缩略图。

## 哪些现成做法值得借鉴

| 上游做法 | 在这个场景里的取舍 |
| --- | --- |
| [OpenSpec](https://github.com/Fission-AI/OpenSpec) 把变更提案、需求和实现任务分别写进仓库。 | 林岚的假设、陈默的假设、团队决定要能分开查看。先提交的意见不能自动覆盖其他人的选择。 |
| [AGENTS.md](https://github.com/agentsmd/agents.md) 用普通 Markdown 为不同编程助手提供项目说明。 | 共享一份人和智能体都能读的任务快照，另用独立的更新文件保留来龙去脉。无需重写项目原有的 AGENTS.md。 |
| [Beads](https://github.com/gastownhall/beads#readme) 用 `bd ready` 列出未被阻塞的任务，也支持 `bd init --stealth` 供个人在共享项目里使用。 | 先让一个人整理出可并行的任务。只有一份本地计划时，无法保证其他人没有同时认领。 |
| [MCP Agent Mail](https://github.com/Dicklesworthstone/mcp_agent_mail_rust#file-reservations-for-multi-agent-editing) 允许智能体限时声明要编辑的文件范围。 | 写入范围重叠值得提醒。相册和队列分别写两个文件，还得对照双方明确写下的假设。 |
| [GitHub CODEOWNERS](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners) 能按改动文件邀请负责人审查 PR。 | 保留原有评审流程。即使 PR 只改了相册，也要沿任务依赖提醒恢复服务和界面的负责人。 |
| [Git AI 的记录标准](https://github.com/git-ai-project/git-ai/blob/801d0e88846a13ffc2e2f33587e55f4c17a579c2/specs/git_ai_standard_v3.0.0.md#L252) 区分未追踪的贡献与有依据的作者归属。 | 没有任务记录的普通提交同样进入影响分析。无需猜测对方用过什么模型，或替对方宣布任务完成。 |

## 谁需要安装

- **只有林岚装。** 她可以根据同事的普通 Git 提交和 PR 讨论整理计划。陈默没说过如何处理回执时，就请他确认，不能从文件名猜出 `retry`。
- **林岚没装。** 陈默把受影响的任务、分歧和验收步骤贴进 PR。林岚用普通评论补上接口约束，陈默将双方确认的决定写回计划。
- **五个人都装。** 评审前先对齐计划版本和代码提交。每个人可以继续使用自己的智能体。共享任务、假设和验证结果就够了，私人对话留在各自的客户端。

这是基于上游文档设计的协作示例。路径和任务依赖能帮助定位复核范围，业务行为还要靠实际测试验证。
