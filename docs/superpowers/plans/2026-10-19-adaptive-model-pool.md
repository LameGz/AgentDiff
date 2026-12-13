# 统一模型池实施计划

> For agentic workers: use executing-plans task by task. 用户要求通过 Agent Tree 调用供应商执行工作包，Codex 负责集成和最终审计；不用 Codex 子代理代替产品编排。

**Goal:** 让 Jev 使用可追溯能力档案在统一模型池内派活，并让主脑表达有边界的分层协作。

**Architecture:** 能力加载、路由策略和任务树验证放独立模块；projects.py 只接线，orchestrator.py 不增长新的规划机制。旧任务数组与已验收项目的增量计划继续兼容。

**Tech Stack:** Python 3.12、现有 Runner/ProjectService、文件事件流、pytest；供应商模型通过现有 API/CLI 通道调用。

## 1. 可核实模型档案

- [x] docs/model-capabilities-2026-10-19.md：官方与独立评测的定位、限制、来源与日期。
- [x] app/model_capabilities.json：具体版本的结构化种子，不写密钥，不将参考价冒充通道价格。
- [x] tests/test_model_capabilities.py：先证明平铺知识库、独立 data_base、版本匹配和未知价格的失败案例。
- [x] app/model_capabilities.py：加载、合并、相关摘要；接入 orchestrator._model_brief 与项目派活。
- [x] 运行新增测试及原路由测试；确认 Jev 实际收到档案内容。

## 2. 分层计划表达

- [x] 通过 Agent Tree 将 app/project_tree.py 和 tests/test_project_tree.py 工作包交给供应商执行。
- [x] expand_tasks(raw,max_nodes=96,max_depth=4) 验证旧数组/父子树，返回拓扑任务列表；拒绝坏角色、重复/悬空/环、深度和节点超限。
- [x] projects.py 接入验证、API coordinator/reviewer 与 CLI worker；更新规划提示并保留旧计划兼容。
- [x] 检查中间审查、最终审查、验收命令的位置与上下文；不启用共享目录并发写。

## 3. 路由策略与接手

- [x] app/project_routing.py：统一候选档案、分项 Jev 判断、价格和可用性过滤、原始决策留痕。
- [x] tests/test_project_pool_routing.py：六个以上模型、不同任务不同选择、候选扰动、未知价、Jev 故障、API/CLI 边界。
- [x] app/project_execution.py：项目局部 Runner 步骤扩展；限定失败接手并重新经过风险闸，记录实际 provider。预算检查不能因 Jev 故障失效。
- [x] 保护取消/恢复、验收及事件唯一事实语义；适当运行全量离线检查。

## 4. 真实路径与报告

- [x] 实际 Jev 派活探针记录输入档案、原始输出、最终策略与被排除通道；未知价格如实显示。
- [x] 通过 Agent Tree 运行轻任务和带分层审查的较重任务，再在原项目追加修改。
- [x] 汇总完成率、Token、费用覆盖率、耗时及失败；未完成项目不得计算同等交付节约率。
- [x] 更新 README 和本计划状态；提交经过审计的改动，保留可复现证据。

当前 UI 已按真实角色区分协调/实现/审查，并标注回退、未展开节点与缺失用量。

## 后续独立工作（未完成，不列入本次结果）

- [ ] 冻结版本后三策略、每组至少三次的完整经济性 benchmark。
- [ ] 以本地重复验收数据校准模型专长与失败成本；目前仍是有来源的先验和估算策略。
- [ ] 分层折叠和完整成本对比界面；共享工作区之外的隔离并发写入。

验证：后端578通过、1跳过；前端新增角色/路由渲染及实际SSE订阅回归，完整契约65通过；TypeScript和静态构建通过。真实路径、失败尝试和成本限制见 docs/benchmarks/adaptive-pool-2026-10-19.md。
