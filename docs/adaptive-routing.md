# 统一模型池：配置与实际边界

代码入口：`model_capabilities.py`（模型先验）、`project_routing.py`（硬过滤、Jev判断与估算）、`project_tree.py`（任务树验证）、`project_execution.py`（有限接手）。项目服务负责接线；核心 Runner 只增加一个步骤执行扩展点。

## 模型池与规划

照常在供应商设置或 config.yaml 中增加 API/CLI 通道。项目模式从全部可用通道选择：主脑、协调和审查只允许 API；写盘任务只允许 CLI。型号数量、任务数量和并发度不是同一个设置。

主脑收到一个有界池摘要（最多64个模型，并明确记录省略数），用于团队规模和任务粒度判断。执行路由仍覆盖完整合法池：Choice最多255候选，逐候选适配评分每批32个，不因池增大静默只取前四个。超大池的调用成本会增加，应按实际需求控制候选数量。

资料种子包含12个具体型号的来源和能力；用户设置的 models.json 支持平铺和旧包装格式，描述作为用户先验标注，不冒充官方证据。家族模糊匹配不再自动填入推测的供应商价格。自动发现拿到真实价格时仍可使用该通道目录的价格。

## 通道级事实

在实际数据目录放 `routing.json`，通道名必须与 providers 中的名称一致。例如：

```json
{
  "policy": {"max_attempts": 2, "budget_usd": null},
  "channels": {
    "flash-free": {
      "free": true,
      "price_source": "https://opencode.ai/v2/docs/console/models/ 核实日期2026-10-19，限时活动",
      "input_modalities": ["text"],
      "context_tokens": 131072
    },
    "paid-mid": {
      "currency": "USD", "price_in": 0.15, "price_out": 0.50,
      "price_source": "示例：请替换为当前通道费率",
      "input_modalities": ["text"], "context_tokens": 131072
    },
    "account-denied": {"availability": "unavailable"}
  }
}
```

上面的付费价格只展示字段，不能据此认定用户账户费率。免费需操作方核实来源和活动期限，程序不会因ID包含free或价格为0就推断免费。非USD费率暂不跨币种折算，估算记未知。没有通道模态声明时仅当作文本执行器；没有通道上下文上限时，不能满足明确声明上下文长度的任务。模型官方1M窗口不等于每个代理/CLI实际开放1M。

## Jev 怎样参与

先排除无权限、角色错误、必需模态/上下文不满足和预算不允许的通道，再问Jev：任务难度、候选适配度、审查必要性和候选选择。Score请求使用官方的有序`criteria`数组；`legend`是响应说明，不再误作请求字段。

适配量表为“不足/部分适配/够用/强适配”。默认采用“够用或强适配”的合计概率至少0.7的候选，再从有已知估算费用的候选中择低价。这是对量表判断的概率，**不是交付成功率**。若仅返回score/confidence则保守兼容；证据不足时按已知适配得分、难度档、费用状态和稳定名称回退，不按注册顺序任选第一位。

`model.routing.decision`保存候选、原始分布、评分、排除项和最终选择。`jev-fit-cost`、`jev`、`policy-fallback`分别表示适配加成本策略、高置信Choice和保守回退。失败回退不会伪装成Jev直选。模型知识和任务文本是证据数据，不应当作额外系统指令。

## 树与执行

旧数组继续可用，新增节点形式如下。`children`里必须放对象，不能仅放id；`acceptance`是字符串数组。

```json
[
  {"id":"lead","role":"coordinator","task":"给出模块实现指导","needs":[],"children":[
    {"id":"code","role":"worker","task":"实现模块","needs":[],"difficulty":"mid","skills":["coding"],"acceptance":["通过指定检查"]},
    {"id":"check","role":"reviewer","task":"审查实际实现","needs":["code"]}
  ]}
]
```

最多96节点、4层；前序展开，子节点自动依赖父协调节点。引用父id只表示父协调本身完成；要审查子成果需显式依赖子任务。平台增加最终审查。任一阶段审查未通过都不能被最后一个PASS覆盖。最后一个写盘节点运行调用方检查，阶段审查节点不会被误当成写盘节点。

共享目录按链串行，保留父节点元数据和依赖供现有图展示；尚无独立工作树上的并行写入或运行中自由扩张任务树。每次用户提交仍是有边界的一轮编排，不能自主在后台追逐新目标。

## 接手、成本与连续修改

项目默认同一步最多尝试两位模型，配置上限为三次。换人继续用原工作区和上下文，每次仍过原风险闸。已确认401/403等无权限通道在本轮后续节点中排除；取消后不再接手或预留下一次调用，在途调用何时结束取决于执行器。每次实际成功返回的provider进入产物来源记录。

`budget_usd`为本轮估算和已观测费用闸，未配置则不设此闸。默认输入/输出估算为8000/2000 tokens，节点可声明更具体的估算。预留包括失败尝试并从事件恢复，已观测费用更高时以较高者检查下一次调用。未知价格在设预算时不能当作免费；路由模型开销及CLI内部调用缺失会明确标记，不是完整账单上限。单次调用仍可能超出预估，供应商级限额应在供应商设置。

Jev调用用量现在可入事件。通用CLI未返回标准用量时标为`usage_missing/cost_unknown`；本轮实跑另从原生CLI日志统计Token，不能把CLI事件的缺失数当成0 Token。尚未用重复本地样本学习“任务种类→实际成功率”，也不宣传已算出最优团队。

追加修改继续使用原项目id、修订、已验收文件哈希与任务台账。结构化增量计划明确本轮改动/复用；只读提问也进入同一候选池，但不新增执行run、不启动CLI、不改变项目修订。

## 能力适配交付（2026-10-24 起）

代码入口：`project_contracts.py`（v2 工作包契约）、`project_check_registry.py`（调用方检查注册/冻结）、`project_verification.py`（独立验收归因）、`project_evidence.py`（实测能力投影）、`project_context.py`（受控上下文包）、`project_strategy.py`（direct/split 比较与确定性选人）、`project_costs.py`（预留-结算账本）。核心 `orchestrator.py` 未扩张。

### 交付策略（routing.json policy.delivery）

```json
{"policy": {"delivery": {
  "mode": "legacy",
  "budget": {"currency": "USD", "limit": null},
  "min_savings_ratio": "0.15", "min_savings_amount": "0",
  "min_distinct_cases": 20, "min_project_families": 3,
  "first_pass_lower_bound": "0.8", "evidence_max_age_days": 30,
  "max_plan_repairs": 1, "max_context_supplements": 1,
  "baseline_provider": null}}}
```

- `mode` 缺省 `legacy`（原行为）；`shadow` 只在同一输入上计算确定性选择并落 `project.routing.evaluated` 事件，不改变派发、不产生额外模型调用；`active` 允许在实测资格校准（`calibrated=true`）且候选与 legacy 同池时改派。
- 配置非法（未知 mode、负数、NaN、越界概率、非法 provider）在 run 启动即失败，不静默回落。`delivery.budget` 与旧 `budget_usd` 都设置时必须同币种同额，否则拒绝。
- 预算闸（USD 限额）按事件重放口径执行：已结算 + 未结清预留 + 新预留 vs 限额；`project.cost.reserved/settled` 落权威事件流，结算金额取实际 `cost_usd`，未知结算 `amount=null` 持续占用，崩溃未结算的预留跨重启仍占用。非 USD 限额在无汇率快照时记录 `project.budget.skipped`，不装作已闸。
- split 自动入选需满足 `split费用上界 ≤ direct费用下界 − max(下界×min_savings_ratio, 最小节省金额)` 且区间不重叠；重叠或关键成本 unknown 时 `cost_uncertain` 保 direct。策略级费用区间估算尚未接入（当前恒保守 direct），T11 冻结实验补齐。

### 实测能力证据（三分：先验 / 建议 / 实测）

- 事实来源只有 `project.task.verified` 事件（受信检查产生的独立归因）；worker 自评、review PASS 从不进分母。
- 分桶条件含 provider、model/revision、executor kind/version、prompt version、task_family、输入规模、耦合、写路径数、接口声明、check_versions 与检查定义摘要、initial/repair、risk、experimental、context_control。渠道在 routing.json 显式声明 `model_revision/executor_version/revision_pinned` 才算版本钉死（`caller_explicit_pin`），否则 `alias_unpinned`，旧证据不继承。
- 经验资格（empirical_eligible）默认门槛：≥20 个不同质量案例、≥3 项目家族、首次通过率单侧 Wilson 下界（z=1.645）≥0.8、证据 ≤30 天、版本钉死、来源流完整、normal 风险、initial 阶段、非实验。无样本显示 insufficient，只有过期记录显示 stale；repair 与 experimental 可展示但不能冒充 initial 资格。
- 缓存 `capability-index-v1.json` 为可删除重建的投影（原子替换、含源流游标）；`GET /api/projects/{id}/evidence` 只读返回；`GET /api/projects/{id}/routing-evidence?run_id&cursor` 分页返回本轮派活/费用证据（≤100/页，run 归属校验）。

### 主要事件

| 事件 | 事实 |
| --- | --- |
| `project.policy.snapshot` | 本轮冻结的策略 mode/阈值/预算/证据 cutoff |
| `project.contract.plan.validated` | 合法策略、选用策略与 `strategy_decision` |
| `project.context.prepared` | 上下文包完整性、缺口、估算方式、控制级别 |
| `project.task.attempt.started` / `project.task.verified` | 尝试与独立归因（outcome/first_pass/检查/越界） |
| `project.routing.evaluated` | legacy 与确定性选择分字段（含是否校准、拒因） |
| `project.cost.reserved` / `settled` | 预留-结算账本（未知结算保持 unknown） |

### 诚实边界

独立验收是后验差异检查，不是 OS 沙箱；契约 Token 字段是声明上限，上下文包按声明装订（`prompt_only` 不限制 CLI 后续自主读取，其真实用量由 CLI 观测计量）。`Jev 置信`与实测资格在前端分字段展示，无样本显示"样本不足"，费用未知显示"未完整"，不出现假精度百分比。
