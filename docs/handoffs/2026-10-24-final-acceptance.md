# T12 总验收与审计交接（能力适配交付线）

日期：2026-10-24。交付人：zCode；审计：Codex。

批次与代码（按堆叠顺序，前两批已合并，后四批待审）：

| 批次 | 分支 / 提交 | 状态 |
| --- | --- | --- |
| PR-A 增量引用修复 | `d35ab4a..b149a64`（PR #5） | 已合并 |
| PR-B CLI 观测+计量 | `zcode/cli-cost-observation`（PR #6） | 已合并（含审查修复） |
| PR-C 契约与独立验收 | `codex/prc-task-verification`（PR #7） | 已合并 |
| PR-D 证据与上下文 | `codex/prd-evidence-context`（PR #8） | 已合并 |
| PR-E 策略与预算接线 | `zcode/strategy-wiring` @ `90254bd` | 待审 |
| PR-F 前端证据卡 | `zcode/routing-evidence-ui` @ `cf4d940` | 待审（依赖 PR-E） |
| PR-G 四组实验离线链 | `zcode/capability-benchmark` @ `c405671` | 待审（依赖 PR-F） |
| 本批 文档与总验收 | `zcode/final-acceptance` | 待审（依赖 PR-G） |

## 验证矩阵（设计 §12，D1–D6 逐条）

| 要求 | 证据（测试/事件） | 状态 |
| --- | --- | --- |
| D1 允许不拆 | `test_project_contracts.py::test_direct_strategy_*`（direct 必须在场、单 worker）；`test_contract_delivery.py`（单 worker 走完整交付与追加修改）；`selected_strategy` 显式选 split 但 direct 仍在场（契约 2 用例） | 通过 |
| D2 能力拆包 | `test_project_contracts.py`（schema 校验、越界路径、未注册检查、Token 边界）；`test_project_context.py`（缺引用/超限在写盘前 `context_insufficient` 拦截且不接手）；`test_capability_benchmark.py`（dry 链 worker 越界即 scope_violation） | 通过 |
| D3 校准路由 | `test_project_evidence.py`（n=0=insufficient、别名未钉死/版本变化不继承、服务失败不进质量分母）；`test_project_strategy.py`（Jev 建议不能造资格、无资格=保守 fallback 且 `calibrated=false`、高风险不降档）；`test_project_strategy_wiring.py`（shadow 零额外调用、active 改派带证据） | 通过 |
| D4 独立结果 | `test_project_verification.py` + `test_contract_delivery.py`（worker PASS 不能覆盖失败检查、可修改检查不被信任、集成失败拒绝交付、修复通过不回填首过） | 通过 |
| D5 完整成本 | `test_project_costs.py`（缓存/推理包含语义、无来源零价、外币分列、CLI 子调用展开不双计、重放去重）；`test_cli_observation.py`（终局优先、失败请求留事实）；`test_jev_usage_events.py`（风险路径计量对账） | 通过 |
| D6 可恢复 | `test_project_costs.py`（结算替换预留、未知结算占用、崩溃预留跨重启）；`test_project_strategy_wiring.py`（重启后预算闸从事件重放，不重置不重发）；`test_projects.py`（中断/恢复既有用例） | 通过 |
| 持续项目 | `test_contract_delivery.py`（V1→V2 保留各自证据）、`test_project_reuse_reference.py`（引用式复用/拒绝路径）、`test_journey_incremental_acceptance.py` | 通过 |
| UI | `web/tests/project-routing-evidence.test.cjs`（Jev≠成功率、样本不足、费用未完整、run 隔离、折叠溢出、SSE/API 契约） | 通过（组件级） |

复跑命令：`python -m pytest tests -q`（本批 784 passed / 4 skipped）；`cd web && npm run test:contracts && npx tsc --noEmit && npm run lint && npm run build`（76 passed / 0 错 / 0 错 / 构建成功）。

## 未完成项（如实列出）

1. **策略级费用区间估算未接入**：`strategy_decision` 恒为 direct + `cost_uncertain`；split 真正可选依赖 T11 实验汇总的节点实测成本链。
2. **四组实验未实跑**：只有离线链与清单/报告机制；真实付费对比需新预算授权（`--run-live` 硬门已在）。无任何节费/准确率结论。
3. **真实浏览器端到端走查未运行**（无浏览器环境）；前端语义由组件/契约测试覆盖。
4. **预算闸仅 USD 限额可执行**（估算口径限制）；CNY 限额记录 `budget.skipped` 不装作已闸。汇率快照机制未设计。
5. **active 默认不开启**：缺省 legacy；上线门槛（冻结对照质量不退步 + 整次交付成本改善）依赖第 2 项完成。
6. `max_elapsed_seconds` 已校验未单独接线（沿用现有取消机制）；`needs_context` 结构化补充协议未实现（无适配器声明，不从自由文本触发）。

## 请 Codex 重点复核

- PR-E：active 改派后预留金额仍取 legacy 估算（保守方向偏高）；结算窗口按 `seq>reservation` 圈调用在串行前提下的边界；`routing-evidence` 默认 run 的选取。
- PR-F：`routingEvidenceView` 对 `model.routing.decision`/`step.routed` 同名字段的合并顺序；折叠上限 12。
- PR-G：B/C 冻结计划的组无关性（rationale/change_summary 已剥离组名）；`selected_strategy` 扩展对 D1 的保持；dry-run 的 Router 类级替换在 finally 恢复。
- 全线：真实调用为 0；文档（adaptive-routing/project-journey/README/CHANGELOG）与代码行为的一致性。

## 结论

能力适配交付线的**离线部分全部落地并通过矩阵验证**；active 策略默认关闭，等四组冻结实验（需新预算）给出质量与整次交付成本的实测改善证据后再评估放开。旧 benchmark 冻结结果未改动；本批无任何"更省钱/更准"宣传。
