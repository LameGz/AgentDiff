# 按执行能力拆包、用验收校准路由：详细设计

日期：2026-10-20。交付对象：zCode 实现，Codex 独立审计。

**状态：设计交付，尚未实现。** 本文定义下一阶段范围和验收条件；不代表已获得新的付费实验额度。配套：[实施计划](../plans/2026-10-20-capability-aware-delivery.md)、[zCode 开工任务书](../../handoffs/2026-10-20-zcode-next-phase.md)、[上一轮交接](../../handoffs/2026-10-20-zcode.md)。

## 1. 目标、依据和非目标

用户目标：把已有供应商放入统一池，让主脑根据执行者实际能力拆分任务，Jev 辅助研判，尽量由够用的便宜模型完成；交付后在同一项目继续修改。优化对象是**满足验收质量和时间要求的一次完整交付成本**，不是调用了多少小模型。

当前代码基线为 `c4a39a0188549b81558bf8d1105dbe162ce1d355`，功能分支 `feat/jev-adaptive-pool`，PR #4。设计时本地工作区干净，远端 main 相对该功能线仍有两个价格/README 文档提交。实施前重新 fetch 和认领文件，勿覆盖协作者更新。

已观察的问题来自[六轮先导](../../benchmarks/pool-pilot-2026-10-19.md)：库存任务两组均 18/18，统一池估算费用高 62.3%；免费限流拖到 600 秒才接手；增量计划的错误复用摘要阻断执行。单次实验不证明混合模型方向无效，但证明现有方案尚未展示经济优势。

代码确认的缺口：

- `planning_pool()` 传入档位、强项、价格状态、上下文，没有实测能力分布。
- `select_provider()` 依据 Jev 适配分布达到 0.7 后择低估算价；这个值不是验收成功率。
- 缺省费用用 8000/2000 输入输出估算，未联合比较拆分、重试、审查、集成成本。
- `Runner._context()` 可能带入完整需求和前序结果；依赖串行化不应意味着必须阅读全部前序内容。
- 节点 `acceptance` 主要是文字，不是可独立归因的受信检查结果。

本期不做：模型权重或内部 Attention 修改、训练新的大型路由模型、常驻第二主脑、无限递归、共享目录并发写、自动套餐升级、公开多租户服务、Tauri 安装包重做。

## 2. 六个必须成立的设计决定

| 编号 | 决定 | 可验证含义 |
|---|---|---|
| D1 | 允许不拆 | 合法输出含一个 worker 的 direct 方案；不能为了展示团队强制增加协调者 |
| D2 | 拆包与执行者能力联合考虑 | 主脑看到实测摘要，工作包包含接口、依赖、证据、检查和上下文约束 |
| D3 | Jev 是建议来源 | `jev_fit` 与 `empirical_pass_rate` 分字段；没有实测就显示 unknown |
| D4 | 成功由独立检查证明 | worker 自评、生成的自测、review PASS 不能单独生成可靠能力样本 |
| D5 | 优化完整交付成本 | 主脑、Jev、全部尝试、缓存、补充上下文、审查和集成均计入 |
| D6 | 证据能够重放 | 事件为事实，聚合档案/页面/预算是可重建投影；旧运行不因新价格变化重算 |

“小模型”在本设计中指实际便宜且能力适合该工作包的通道，不按不可见参数量推断能力。模型官方能力、渠道权限、CLI 工具表现、限流和价格分别记录。

## 3. 最小产品闭环

```mermaid
flowchart TD
  A[项目需求与调用方验收条件] --> B[读取池、价格和历史实测快照]
  B --> C[现有主脑一次生成 direct 与可选 split 方案]
  C --> D[确定性检查任务契约、依赖、上下文与成本]
  D --> E{质量证据与预算是否支持拆分}
  E -->|支持| F[Jev 辅助候选研判与程序选人]
  E -->|证据不足或无明显收益| G[够用的单执行者或保守策略]
  F --> H[受控上下文与串行执行]
  G --> H
  H --> I[节点独立检查、全项目验收]
  I --> J[事件归因、费用结算与能力投影]
  J --> K[同项目追加修改]
  K --> B
```

Jev 不额外为每个候选写一篇解释。程序从排除原因、样本数、价格和验收记录生成解释；原始建议有界留档。第一版只维护最多两种方案、一次合法性修复，避免为了优化而反复调用主脑。

## 4. 工作包契约 v2

### 4.1 计划外壳与旧协议

增加显式 `schema_version: 2` 的规划入口；旧数组和旧增量对象继续走原解析器，保持旧 fixture 形状。v2 不得被旧解析器当普通对象而忽略新约束。

v2 顶层字段：

| 字段 | 类型/约束 |
|---|---|
| schema_version | 必须为整数 2 |
| mode | `first_build / incremental / no_change` |
| base_revision | 首轮 null；增量必须匹配可信已验收基线 |
| change_summary | 非空字符串，最多 2000 字符 |
| affected_paths | 相对路径数组，最多 64，复用既有路径防护 |
| reused_tasks | 新版引用形式或旧版严格摘要形式，见第 10 节 |
| strategies | 非 no_change 时 1–2 个；必须含 direct，split 可省略 |
| acceptance_targets | 最多 64 条非空描述；不等于可执行命令 |

`no_change`：strategies 为空且必须验证复用证据；不创建虚构 worker。`direct` 只有一个 worker，由平台附加最终审查；`split` 允许现有 coordinator/worker/reviewer 树。两者均保留 96 节点、4 层硬上限，本期软策略默认不超过 8 个 worker、3 层；超过软值需记录具体收益依据并由配置显式放开。

每个 strategy 含 `id`（direct/split）、`rationale`（≤1000 字符）、`tasks`、`integration_check_ids`。禁止主脑生成真实价格、样本统计、可信哈希或验收成功概率。归一化后选定 strategy 的 tasks 才传给现有 `_build_steps()`。

### 4.2 每个任务的执行契约

保留 `id/title/task/needs/role/children`。增加 `contract`，字段如下，缺失关键字段报精确 JSON 路径：

```json
{
  "schema_version": 1,
  "task_family": "bounded_edit",
  "objective": "按已确定的接口实现库存数量校验",
  "read_paths": ["warehouse/core.py"],
  "write_paths": ["warehouse/validation.py"],
  "interfaces": ["validate_quantity(value) -> int；拒绝 bool、非整数及非正数"],
  "invariants": ["不改变数据库结构；错误类型遵循已给定公共接口"],
  "required_context_refs": ["requirement:current", "interface:quantity-v1"],
  "optional_context_refs": [],
  "input_from": [],
  "output_contract": "只提交实现文件及简短交付说明",
  "check_ids": ["quantity-contract-v1"],
  "risk": "normal",
  "coupling": "low",
  "max_input_tokens": 8000,
  "max_output_tokens": 2000,
  "preferred_profile_ids": []
}
```

示例中的 Token 上限仅说明字段，**不是任何型号的已验证甜点区**。

字段规则：

- `task_family` 为版本化枚举：`extraction / bounded_edit / local_feature / cross_module / frontend / long_context / writing / integration`；未知类型保守归入 unclassified，不能映射成轻任务。
- `risk` 为 normal/high，模型只能建议；最终风险取调用方限制和确定性规则中更严格者。
- `coupling` 为 low/medium/high，结合共享写路径和接口依赖重新检查；模型不能自行覆盖冲突。
- 路径数组各 ≤32，必须规范化、拒绝越界和符号链接逃逸；规划声明不是操作系统写权限隔离。执行后核对实际差异。
- 字符串引用数组各 ≤32；interfaces/invariants 每条 ≤1000 字符；objective/output_contract 各 ≤2000 字符。
- Token 为 1–2,000,000 的整数、bool 非整数；还要满足实际通道窗口及输出上限。未知 tokenizer 不假装精确计数。
- `preferred_profile_ids` 最多 3，只是提示；最终仍由路由和硬约束选择。
- `input_from` 是必要上游任务 ID 子集；`needs` 是调度先后。串行化追加的前驱不自动成为内容依赖。接口引用必须解析到已验证记录，不能依赖尚未完成节点。

### 4.3 检查注册与执行边界

新增项目配置 `acceptance_registry`：调用方设置 `check_id -> argv/cwd/timeout/scope/check_version`，复用现有命令验证及风险闸。worker/主脑只能引用 ID，不得在计划里生成 shell 命令让后端直接执行。

旧 `test_commands` 归一化成稳定的 integration 检查 ID，不自动当成每个节点都适用。没有可信节点检查的任务允许执行，但节点结果为 `unverified`，不能进入“实测够用”样本。

检查程序和规则由调用方控制；工作区内可被 worker 修改的测试必须校验基线哈希，发生改动则降为 worker_self_test。最终隐藏 benchmark 检查留在模型不可见位置，不能进入生产上下文。

节点检查结果需要绑定：任务契约摘要、attempt_id、输入/输出文件摘要、检查版本、退出码及有界日志。最终项目验收检查各部分组合后的真实行为。子节点全过但集成失败，项目仍失败。

## 5. 模型“甜点区”证据模型

### 5.1 事实、建议、聚合分开

- 官方档案：`app/model_capabilities.json`，属于先验。
- Jev 输出：`jev_suggestion`，属于本次建议。
- 执行/检查事实：run 事件中记录，不能由模型提交。
- 能力摘要：`data/capability-index-v1.json`，可删除重建的缓存，非新的权威数据库。

模型档案键至少包括：`provider + resolved_model/revision + executor_kind + executor_version + prompt_version + task_family + check_version`。渠道相同名字但模型别名解析结果变了，旧证据标为 stale；无法解析版本时显示 alias_unpinned。不同模态、执行器和角色不混用成绩。

任务条件分层：输入规模（≤4k、4–12k、12–32k、>32k）、耦合度、修改文件数、接口是否完整。区间是统计分组，不预设舒适区。过稀时显示 insufficient；跨桶聚合只能作为先验参考，不能继承可靠通过率。

### 5.2 结果归因

一个 logical task 有多个 attempt，每个 attempt 可有多个真实 model call：

```text
logical_task_id -> attempt_id -> call_id[]
                             -> verification_id[]
```

能力结果枚举：

- `pass_first`：首次尝试完成且可信节点检查通过。
- `pass_after_repair`：经过修复，首次通过指标仍记失败。
- `quality_fail`：可信检查确定不满足契约；另记录错误类型。
- `context_insufficient / contract_invalid`：拆包或输入不足，单独评价规划，不直接判模型智力不足。
- `rate_limited / unavailable / tool_error / timeout`：服务与执行可靠性；不能从质量分母里简单当作通过或失败。
- `cancelled / unverified`：保留事实，不生成质量标签。

同时显示“条件质量通过率”和“端到端可交付率”，后者包含服务失败，避免一个经常不可用的模型因排除失败而显得可靠。只给最后接手者记录其实际结果；原模型失败保留。整体 PASS 不回填所有节点 PASS。

同一输入的重复运行不当独立新任务；有 case_id/task_fingerprint，统计独立案例数和重复数。基准集评分规则修正时保留原标签、规则版本和统一重评分记录。

再记录 `context_phase=initial/repair`。整条任务的首次通过与某模型在修复阶段的通过分别统计：第二位模型修好了第一位的产物，不能给第二位补一个“从头一次通过”，也不能把第一位的失败归给第二位。用于自动派发的 initial 桶不混入 repair 桶。

### 5.3 冷启动与保守资格

初始策略值（可配置，需实验验证，不是论文结论）：

- 自动降低到便宜候选的质量资格：同条件桶至少 20 个不同已标注案例，覆盖至少 3 个独立项目/基准家族。
- 对首次通过率计算单侧 95% Wilson 下界（z=1.645），下界 ≥0.80 才能称 empirical_eligible。0.80 是正常风险的工程门槛，不是承诺成功率。
- high 风险任务不因达到该门槛自动降档；继续强模型/调用方明确选择，并保留独立审查。
- 样本少显示 n、原始成功数、区间和 insufficient。冷启动默认使用已有保守策略；可由调用方固定候选开展小规模校准，但记录为实验。
- 仅采集“实际被选择模型”的结果会有选择偏差。实测对比用冻结匹配案例；第一版不在用户任务上自动探索、不在线训练 bandit。
- 定义 `evidence_max_age_days=30`，超过后标 stale，不能悄悄改成失败；版本变化立即失效。实验中冻结 cutoff，避免前面的测试泄漏到后面的评分。

冷启动不以“大量付费刷题”作为上线前提。先收集日常任务的独立检查结果；先导实验可在调用方明确限定的候选中使用 `experimental=true`，但不得给它写入 empirical_eligible。校准投入单独记账，并报告摊销前后的成本；实验性探索与稳定自动降档是不同能力。

## 6. 上下文准备与能力适配规划

### 6.1 规划输入

现有主脑一次收到：当前需求、上一已验收基线、受信接口/检查 ID、池的硬约束、各任务家族的少量证据摘要、真实费率/未知状态、总预算及策略限制。最多 64 个模型摘要的既有界限保持，明确省略计数；执行路由仍可检查完整池。

主脑提出 direct 和可选 split，说明拆分为何降低执行难度，明确谁保留全局设计/集成责任。不要把“读文档、总结、再总结”拆成付费协调链；纯格式转换和可确定工作优先现有程序工具。

若所有 worker 都需要全量工程背景，或存在多个交叉写路径与未决接口，应合并任务或保留强模型；不给小模型未经确定的架构决策。任务个数不是优化目标。

### 6.2 ContextPacket

由 `project_context.py` 从受信项目记录、当前工作区和必要依赖构造，不另加默认模型摘要调用：

```text
packet_id, contract_hash, baseline_revision
required_items[{ref, hash, bytes, token_estimate, estimator}]
optional_items[{ref, hash, included, omission_reason}]
instructions, interfaces, invariants, public_check_ids
estimated_input_tokens, estimate_kind, complete, missing_required_refs
```

必须包含：当前任务目标、项目级关键不变量、指定接口、直接依赖输出、必要文件片段、公开验收要求。完整项目背景通过必要引用保留，不是盲目删到固定长度。敏感文件沿用省略规则，引用解析不得读取工作区外内容。

required 内容超上限时不截断关键接口：输出 `context_insufficient`，在派发前尝试同角色更大窗口合格候选；仍不可满足则使用一次有界规划修复或终止本轮并给出具体缺口。不得偷偷忽略 Token 上限。估算器不精确时保留不确定标记和安全余量，provider 的真实超窗错误仍要归因。

MVP 不增加全新交互式工具协议。执行者发现缺信息可按适配器约定返回结构化 `needs_context`；只从允许引用补一次，计入同一步最多尝试次数及费用。没有结构化支持的执行器按普通失败分类，不解析自然语言“好像缺点东西”来自动循环。

程序生成的 packet 不能限制 CLI 后续自主读取整个仓库。每个适配器声明 `context_control=prompt_only/tool_enforced`；默认前者。无工具读取轨迹时不能宣传总上下文已被硬控制，实测要包括 CLI 后续读文件的 Token。

## 7. 路由和方案比较

### 7.1 路由顺序

1. 角色、可用性、权限、模态、窗口、确定性风险与预算过滤。
2. 匹配冻结能力快照，提取 empirical_eligible 与 insufficient/stale 候选。
3. 在 empirical_eligible 中比较完成该任务的预计成本和延迟；证据不足时使用明确记录的保守策略。
4. Jev 为陌生任务提供 task_family/适配建议，或在相近候选中辅助排序。建议不可覆盖硬约束、凭空创建实测资格或清除失败。
5. 保存候选证据、排除原因和最终 policy_reason。不能只保存最终名字和一个置信度。

取消当前每个节点固定 Choice + Score 的重复决策模式作为 active 新策略目标：已有可用实测记录时不必再次问 Jev；需要建议时只用一次有界 batch，保留超大池分批。是否有额外风险 q 调用单独记录，不混成“路由只有一次调用”。

在 `routing.json` 新增 `policy.delivery`，其 `mode = legacy | shadow | active`，缺省 legacy。shadow 只运行确定性新策略，对同一份已有建议/证据作比较，不额外调用模型、不改变派发。依赖新增模型规划的反事实只能在离线 benchmark 生成，shadow 不伪造方案效果。

建议初始配置形状如下；null 金额表示未设置该新预算，不表示付费调用获得授权。旧 `budget_usd` 继续兼容：新 limit 为 null 且旧预算非空时继承旧 USD 预算；两种预算都非空时必须同一币种且同额，否则配置校验拒绝，不能静默挑宽松值。

```json
{
  "policy": {
    "max_attempts": 2,
    "delivery": {
      "mode": "legacy",
      "budget": {"currency": "CNY", "limit": null},
      "min_savings_ratio": "0.15",
      "min_savings_amount": "0",
      "min_distinct_cases": 20,
      "min_project_families": 3,
      "first_pass_lower_bound": 0.8,
      "evidence_max_age_days": 30,
      "max_plan_repairs": 1,
      "max_context_supplements": 1,
      "max_elapsed_seconds": null,
      "soft_worker_limit": 8,
      "soft_depth_limit": 3,
      "baseline_provider": null
    }
  }
}
```

baseline_provider 可由调用方指定可信通道；为 null 时使用当前合法保守选择，标 baseline_unmeasured，不声称可靠性已证实。配置先规范化成纯函数使用的 policy（含 budget_currency），冻结在 run 中。未知 mode、负数金额、NaN、越界概率、无效 provider 必须拒绝；单纯缺省才回退 legacy。

max_elapsed_seconds 为 null 或正整数。预计延迟来自匹配历史区间并按当前串行执行累加，缺失标 unknown；实际截止时间通过现有取消与进程清理机制执行，不能保证供应商在途请求立即停止。

### 7.2 成本口径

使用货币 Decimal，金额序列化为字符串。费率快照含 provider、精确型号、币种、输入/输出/缓存读写价、阶梯条件、来源、checked_at、有效期。未能拆分缓存时给区间或 unknown，不将全部输入和缓存重复相加。

```text
总交付成本 =
  规划 + Jev/风险判断 + 全部执行尝试 + 上下文补充
  + 节点验证中的模型调用 + 阶段/最终审查 + 集成修复
```

确定性检查耗时单列；没有计费依据时不编造计算资源费用。所有候选策略使用相同预算币种；跨币种需显式、带日期来源的转换快照，缺失则不可比较。不得继续使用固定除数 7 冒充市场汇率。

对有匹配历史的任务，用每个案例完整尝试链实际成本估计预计成本，避免把失败/升级费漏掉；样本不足使用配置区间并标 assumption。模型自己输出的 Token 估计只是估计来源之一。区间上界不是账单硬上限。

不将各节点成功率相乘作为项目成功率；集成失效相关性单独报告，没有项目级数据时质量资格仅表示节点条件通过，不承诺整项目可靠。

### 7.3 选 direct 还是 split

初始启用规则：

- 两个方案先通过契约/依赖/检查/窗口校验；无效方案不能因为便宜入选。
- split 各实现节点须有经验资格或调用方明确的实验候选，集成检查完整。
- 自动选择 split 要满足 `split费用区间上界 <= direct费用区间下界 - max(direct下界×15%, 最小节省金额)`，且不超调用方时间限制。15% 是保守启动参数，需消融实验调整；两区间都必须有可追溯依据。
- 成本区间有重叠或关键成本 unknown 时，不能声称已证明更便宜；默认 direct/原保守方案，记录 uncertainty，而非多问几个大模型投票。
- 项目同时无法满足质量、预算或上下文时，应返回具体无法满足项，终止本轮，不能降低验收门槛。

主脑无合法输出时最多一次修复，仅提供字段错误和必要契约；拒绝原文保留。修复不是自动授权加预算。新方案只能在 worker 开始前替换；执行中不随意改变 DAG 或复用已写入结果。

## 8. 计量、事件与恢复

新增逻辑 ID 由后端生成，绝不由模型提供：

| 事件 | 关键内容 |
|---|---|
| project.policy.snapshot | mode、版本、阈值、费率/证据快照摘要 |
| project.acceptance_registry.updated | 调用方受信检查版本、命令配置摘要与来源；作为项目事件记录 |
| project.plan.candidates | 方案 artifact 引用、schema、验证结果 |
| project.plan.selected | strategy_id、成本区间、排除原因、是否实验 |
| project.context.prepared | packet_id、缺失项、估算方式、上下文控制级别 |
| project.task.attempt.started | logical_task_id、attempt_id、provider、契约摘要 |
| project.task.verified | attempt_id、check_version、结果、证据摘要 |
| project.task.outcome | outcome_id、归因、首次通过标记、证据等级 |
| project.routing.evaluated | legacy/建议/实测/最终选择分别记录 |
| project.cost.reserved / settled | reservation_id、attempt/call_id、原币与预算币、已知/未知 |

沿用 `model.call` 作为模型用量事实，新增 `call_id/attempt_id/usage_source/price_snapshot_id/amount/currency/unknown_components`。外层 CLI 占位与内部原生调用用 parent_call_id 关联，计量投影选择有权威 usage 的层级，不能双加。失败、超时、Jev 风险 q 也需要调用事实；没有 usage 的调用仍记录 missing。

`cost_usd` 保留旧兼容读取，新精确口径新增 `cost_summary`；unknown 不再被新 UI 当作零。旧无 ID 事件按 `(run_id, seq)` 只重放一次，标 legacy_estimate；不事后臆造真实价格。

预算公式：已结算金额 + 未结算预留 + 新预留。结算要替换对应预留而非相加；已知实际超估算后停止下一次派发。未知结算保持 unknown/未结清，不能释放为零继续花。每轮启动冻结 policy，重启按事件恢复。

进程崩溃落在“请求发出但响应未知”时记 indeterminate，不能为了补齐统计自动重发收费请求。仍是供应商侧软预算，不保证在途调用不超支。

同一 logical task 的尝试数跨重启、补上下文、换模型统一累加，默认 2、硬上限 3；不能外层 3 次再嵌套另一层 3 次。cancelled/blocked 立即停止派发，风险闸仍在原 `_call_step` 路径。

## 9. 可解释界面与 API

保留现有项目状态枚举；规划失败使用 failed + 明确 reason_code，而非引入无恢复路径的“永远等待”。ProjectService.get 增加可选 `planning_decision/cost_summary/evidence_summary`，旧字段保持。

新建只读接口 `GET /api/projects/{id}/routing-evidence?run_id=...`，必须验证 run 属于项目，只返回有界摘要（每页最多 100 条，cursor 翻页）。通过现有客户端 api 导出访问；本基线客户端实际位于 `web/src/types.ts`，不要仅为文件命名重构整个网络层。

项目页至少展示：

- 本轮直接执行还是拆分、原因、计划版本；不写未经证明的“最优方案”。
- 可展开节点：执行者、公开契约、必要依赖、实际尝试、检查与当前失败原因。
- Jev 建议与实测记录并排；例如“样本不足”，不能把 `0.9` 显示成“成功率 90%”。
- 费用：已知刊例/供应商返回/估算/未知项分别显示；含规划和失败，不只 worker。
- 下一版继续使用同项目历史；刷新、SSE 重连、切换 run 不串记录。

所有新增 SSE 命名事件同步 types/state/useProject 订阅；UI 由事件重放和只读接口恢复。模型输出文本按数据展示，不执行 HTML 或指令。

## 10. 前置缺陷与兼容

### 10.1 增量引用修复（P0）

新增引用形态 `{task_id, source_run, paths, reason}`；模型不复制 SHA。后端从已验收 run 的交付与任务证据解析摘要，并核对 task 归属、base_revision、当前文件和路径。只有整项目快照、没有可归属任务的文件证据时拒绝任务复用或要求重做，不猜测归属。

旧 `{files:{path:sha}}` 继续严格验证，错误 65 位摘要仍拒绝并给出字段路径。两种形态不能在同一条中混用；解析后的可信内部结构统一为 files。`no_change` 必须有有效复用；磁盘改动、未验收来源、过期版本、重复/冲突 ID 全部拒绝。原先导失败记录不修改。

### 10.2 CLI 限流及时返回（P0）

按本次调用独占的结构化输出/stderr 识别明确终局错误，区分限流与普通进度日志。只管理本次拥有的 PID 树，保留退出码和原始有界原因；没有数字 HTTP 状态码时不写 429。模拟子进程验证失败后外层不等到 600 秒；实际供应商行为以之后的 opt-in 实跑确认。

### 10.3 默认迁移方式

新配置缺失 = legacy。旧项目不强制重规划；已开始的 run 用冻结的原策略。shadow/active 只作用于明确选择的新一轮；回滚为 legacy 不清除事件和新能力样本。缓存损坏可重建，事件损坏显示证据不完整，不能静默宣布全部通过。

## 11. 四组消融与完整路径实验

本期重做实验方法；与旧六轮数字分报告，不拼接平均值。

| 组 | 路径 | 主要用途 |
|---|---|---|
| A | 强模型一个 worker + 统一最终验收/审查 | 当前任务的单执行者基线 |
| B | 冻结拆法，worker 全用同一强模型 | 与 A 比较整体拆分/协调开销 |
| C | 和 B 完全相同的契约、拓扑、上下文规则与检查，仅 worker 由混合池路由 | 与 B 比较选人效果，含新增路由成本 |
| D | 主脑读取能力记录，选择 direct 或重拆的 split，再混合路由 | 与 C 比较能力适配拆包；与 A 比较实际价值 |

B/C 的主脑/协调/审查固定相同通道，只有 worker 分配不同。B/C 共用预先生成并冻结的合法计划；生成成本在每个策略的逻辑交付成本中按相同规则计入，实验实际支付账本只算一次，不双算实际支付。同时报告“固定计划执行成本”和“含规划完整成本”。A/D 自身规划调用按实际计入；最终验收和最终审查契约一致。额外阶段审查必须列出，不伪装成只改变一个变量。

C/D 使用相同候选池、路由政策、能力快照、上下文构造规则和重试上限，主要变化是规划是否依据执行能力调整任务与接口。不能让 C 使用旧路由、D 使用新路由后把全部收益归给拆分；若要比较旧路由，另设扩展实验并独立报告。D 选择 direct 属于合法结果，仍按 D 组保留。

校准集与正式评估按项目/模板家族分离，冻结证据截止时间；评估期间不更新路由画像。各组相同初始环境与工具版本、独立工作区；随机化/轮换顺序，记录缓存和限流。不能为某组额外喂隐藏检查或手工修复。

场景与最低检查：

| 场景 | 必须验证 |
|---|---|
| 有约束写作/提取 | 格式、事实引用、遗漏、字数；主观质量另盲评 |
| 单模块修复 | 最小复现、边界值、原行为回归、无越界改动 |
| 库存跨模块 V1 | API/CLI/存储契约、错误类型、事务与幂等 |
| 同项目 V2 | 各组自己的已验收 V1、真实旧数据、迁移与新需求 |
| 前端流程 | 浏览器操作、刷新/重连、空/错/长任务状态、可用交付 |
| 长资料 | 引用定位、矛盾处理、跨段信息；不能只检查输出长度 |

先用离线替身跑完整四组及超时/失败路径，再在新预算下选三个核心场景各一轮验证方法；之后至少三次独立重复。三次仍不足以宣称普遍统计显著，只用于找效应方向和异常。

V1 未验收的组，其 V2 标 `blocked_by_baseline`，不得混入正常增量成功率；另跑恢复实验但独立标记。总实验成本仍包含失败 V1 和恢复。

指标：整项目独立验收、首次通过、总尝试数、升级率、上下文补充、实际用量及缺失、费用、端到端耗时、模型调用和 Jev 调用数、集成失败、保留数据情况。失败费用全部保留。

报告分别给全样本总花费/成功交付数、失败率和配对双成功样本成本；后者明确有幸存偏差，不可单独宣传。结果显示 D 没有改善时，保留 legacy/direct 默认，发布失败原因，不继续加模型制造复杂度。

## 12. 上线门槛与验收矩阵

| 要求 | 自动验证 | 上线条件 |
|---|---|---|
| D1 不拆 | direct 计划 fixture 和项目集成 | 单 worker 可走原交付/追加修改 |
| D2 能力拆包 | 契约字段、引用、预算、上下文检查 | 缺接口/越窗在写盘前明确失败 |
| D3 校准路由 | n=0/低样本/失效样本/高 Jev 低实测 | 不把建议变成实测资格 |
| D4 独立结果 | 可修改测试、无检查、集成失败 fixture | 不产生虚假 PASS 样本 |
| D5 完整成本 | 缓存、推理、CLI 占位、重放、币种测试 | 无双计数，unknown 保持可见 |
| D6 可恢复 | 重启、重复事件、取消与预算恢复 | 不重发不确定调用、不重置次数 |
| 持续项目 | V1→V2→问答→重启 | 历史、数据、验收分别连续 |
| UI | 契约测试 + 实际浏览器 | 节点证据与最终事件一致 |

active 发布为 opt-in，只有 P0、计量、契约、观测、策略与 UI 离线验收全部通过才开放。默认启用还需冻结对照中质量不退步且整次交付成本确有改善；不以“廉价模型选择比例上升”代替产品收益。暂不预定版本号，合入时遵循仓库版本规则。

## 13. 研究依据

- [RouteLLM](https://arxiv.org/abs/2406.18665)：用偏好数据学习路由，支持“路由需要结果数据”的设计动机；不直接证明工程任务树经济性。
- [FrugalGPT](https://arxiv.org/abs/2305.05176)：探索学习模型级联组合与成本/质量取舍；本项目仍需计入工具执行和集成费用。
- 本文的阈值、数据结构、上线步骤是本项目工程方案，不冒充论文已验证结论。
