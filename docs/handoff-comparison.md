# 一个开发者在多台设备之间交接任务

2026-12-12 · [本地使用指南](./task-handoff.md) · [交接实现](../app/handoff.py) · [回归用例](../tests/test_handoff.py)

**建议优先验证一个动作。** 白天用一个智能体保存项目 A 的任务，回家换一个智能体后，先核对项目、分支和代码状态，再决定哪些交接内容能作为下一步依据。切到项目 B 时，即使目录名、任务名和提交都相同，也不应取回 A 的记录。

## 四个项目分别处理了什么

以下为固定提交上的静态源码审阅。聚焦项目选择、传递内容、接手判断与分叉处理。没有安装这些工具，没有比较它们的性能或活跃度。

| 项目及可核对的实现 | 设计选择 | AgentDiff 采用的部分与取舍 |
|---|---|---|
| [Anchor · 制备交接包](https://github.com/JingxuanC/anchor/blob/395336382c0e78059cefb2c7ee3101fc0b725acd/internal/handoff/handoff.go#L369-L457) · [恢复判断](https://github.com/JingxuanC/anchor/blob/395336382c0e78059cefb2c7ee3101fc0b725acd/internal/handoff/handoff.go#L741-L797) | 把任务树、证据和代码状态一起冻结。检查事件恢复、分支、提交与暂存区及工作区差异。没有携带文件内容的未提交状态会标记为不完整。 | **重合最多。** 借鉴先核对再继续。首版只保存任务摘要、提交与工作区是否有变化，无法传输文件或重建未提交状态。无需另建一套会话树。 |
| [AIMS · 交出任务](https://github.com/visaroy/aims/blob/b49a2d993b1fab008a9966bdf5924159b4458275/lib/aims-handoff#L24-L74) · [检查状态](https://github.com/visaroy/aims/blob/b49a2d993b1fab008a9966bdf5924159b4458275/lib/aims-adopt#L18-L42) · [接手](https://github.com/visaroy/aims/blob/b49a2d993b1fab008a9966bdf5924159b4458275/lib/aims-adopt#L141-L163) | 以专用 Git 分支和工作树承载会话。写入方交出后，接手人根据已观察到的远端提交检查并发更新。 | 借鉴“基于我已读到的版本更新”。首版用父版本 ID 记录来源。离线产生两个后继时两者都保留，交由人核对。没有远端独占权，不改变用户的 Git 流程。 |
| [OACP 项目记忆协议](https://oacp.dev/docs/protocol/shared-memory/) · [agent-memory 的同步范围](https://github.com/kiloloop/agent-memory/blob/d3fc6df3f6a82d450d0ed86b01cd8b6f634c1af6/src/agent_memory/layout.py#L75-L91) · [同步冲突处理](https://github.com/kiloloop/agent-memory/blob/d3fc6df3f6a82d450d0ed86b01cd8b6f634c1af6/src/agent_memory/sync.py#L527-L575) | 将组织信息、项目事实、决策、未完事项和本地缓存分开。Git 同步有明确的内容范围，遇到冲突时保留本地提交。 | 只允许四个主动填写的文本字段和必要元数据进入交接目录。按任务限制读取范围。首版用已有私有同步目录或拷贝传输，未引入组织级记忆和自动 Git 同步。 |
| [AgentMem · 项目识别](https://github.com/virling/agentmem/blob/52f576351607715bc0c04fc7d62a9e5ccf5da2c7/src/store.js#L37-L54) · [存储分区](https://github.com/virling/agentmem/blob/52f576351607715bc0c04fc7d62a9e5ccf5da2c7/src/store.js#L121-L150) · [交接写入](https://github.com/virling/agentmem/blob/52f576351607715bc0c04fc7d62a9e5ccf5da2c7/src/store.js#L184-L192) · [会话开始时的上下文](https://github.com/virling/agentmem/blob/52f576351607715bc0c04fc7d62a9e5ccf5da2c7/src/hooks.js#L14-L37) | 利用仓库来源或本地根目录归并工作树，区分本机、团队、组织。写入新交接时替换同一作用域下的旧交接。 | 借鉴跨目录的仓库识别，补充当前分支与任务名。保留多条并行历史，缺少 origin 时不猜项目。智能体需要显式调用工具。 |

## 值得继续验证的差异

只凭“跨设备共享记忆”无法证明产品独特。Anchor 已经会检查交接时的代码状态，AIMS 已经有跨机器接管。AgentDiff 自己的积累在 [工作包契约](../app/project_contracts.py)、[验收证据](../app/prd_audit.py) 和 [原始依赖图](../app/project_tree.py)。后续价值取决于能否把任务交接精确到具体交付物和验收项。

例如 GearLab 的相册接口从三种状态改成两种时，理想结果是提醒恢复逻辑和验收任务核对“无法确定是否已入相册”的场景，同时让 Windows 文件命名任务继续。后续实现的[任务影响分析](./superpowers/plans/2026-12-12-task-impact.md)已能在显式绑定计划时按文件范围和原始依赖定位相关任务。路径命中无法证明具体接口语义或哪条验收发生了变化。

## 这轮改动的边界

- 本机项目 ID 继续服务原有编排记录。便携交接单独按仓库、分支、任务定位。没有迁移既有数据，没有向其他项目自动开放本地历史。
- 复用 [事件写入](../app/events.py)、[摘要计算](../app/project_check_registry.py) 和 [敏感内容检查](../app/project_context.py)。每个版本独立存储。读取只检查当前范围，拒绝内容不一致或缺失父版本的记录。未引入外部依赖。
- 同一份文件可在两个目录间复制。跨设备传输、用户身份、访问权限以及宿主智能体原来的聊天记忆仍由外部工具管理。两台机器均未收到对方变更时，无法提前阻止双方并发工作。
- 两个同来源、同分支、同任务的副本会共享交接。单仓多业务应在任务名前添加业务前缀，或各用独立交换目录。多客户共用一台机器时，需使用分开的受控目录和独立客户端环境。

## 最值得做的下一次试用

让一位开发者连续切换两个真实项目，使用两个客户端。记录接手到第一次有效修改的时间、需要重复说明的内容、无关任务收到的提示，以及有多少次因未提交代码不得不手工核对。和常用的手写交接或已有工具比较。若主要摩擦是大量无关提交触发复核，优先做任务与文件证据的绑定。若主要摩擦来自搬运代码，再评估接入成熟的工作树及代码传递工具。
