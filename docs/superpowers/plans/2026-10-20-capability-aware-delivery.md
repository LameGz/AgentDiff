# 能力适配交付 Implementation Plan

> **For agentic workers:** 按 `executing-plans` 的分批实现与检查点方式执行；如所在环境有相应 skill，先读取。用户已指定 zCode 实现、Codex 独立审计。本计划不要求启动宿主原生子代理；涉及供应商协作与产品实跑时必须通过 Agent Tree 编排。

**Goal:** 将“拆好再凭评分选人”改为有可信任务契约、实测证据、完整成本与验收反馈的能力适配交付，并保留单执行者路径。

**Architecture:** 保留 Runner 和 ProjectService 主干，在专门模块实现契约、上下文、检查、证据、成本与策略。事件为权威记录，模型建议与实测结果分离；legacy → shadow → opt-in active 分阶段启用。

**Tech Stack:** Python 3.12 / FastAPI / 文件事件流；React 19 / TypeScript / Next.js 静态导出；pytest / Node 契约测试；真实供应商实验显式 opt-in。

**配套规格：** [详细设计](../specs/2026-10-20-capability-aware-delivery-design.md)。本文所有新函数、模块、事件和测试为拟新增，不表示现有代码已经支持。

## 0. 执行约定与依赖图

开始基线 `c4a39a0188549b81558bf8d1105dbe162ce1d355`。先读根 `AGENTS.md`、区域 docstring 和 [协作手册](../../handoffs/zcode-operating-guide.md)。先检查 zCode 或其他协作者是否已修复 P0，已修复则审计和补测，不重复实现。

```text
T0 认领/基线
 ├─ T1 增量引用修复 ─────────────────────────────────┐
 ├─ T2 CLI 失败观测 ── T3 调用与货币账本 ────────────┤
 └─ T4 契约与检查注册 ── T5 独立验证 ── T6 能力证据 ─┤
                        └─ T7 上下文准备 ────────────┤
                                                    ↓
                      T8 方案与路由纯策略 → T9 项目接线/恢复
                                                    ↓
                                  T10 前端证据 → T11 四组实验
                                                    ↓
                                            T12 审计/交付
```

T1/T2/T4 概念上可独立，但会触及共享入口；每轮指定一位入口集成人，先做模块再顺序接线。禁止两个助手同时编辑同一 checkout。每项独立提交；每个 PR 可运行且不默认启用未验证策略。

建议 PR 划分：

| 批次 | 任务 | 可验收交付 |
|---|---|---|
| PR-A | T0–T1 | 同项目增量证据不再依赖模型复制摘要 |
| PR-B | T2–T3 | 及时失败、调用归属和完整费用口径 |
| PR-C | T4–T5 | 可校验任务契约与独立节点检查 |
| PR-D | T6–T7 | 可重建实测档案与受控上下文 |
| PR-E | T8–T9 | shadow/active 策略和项目恢复 |
| PR-F | T10 | 用户能看到实际派活依据与交付路径 |
| PR-G | T11–T12 | 可复现四组实验及最终审计 |

不把“全部 PR 合完”当成本期唯一交付；P0 与计量可先独立改善现有产品。

## T0：认领与基线检查

**读取：** `AGENTS.md`、`web/AGENTS.md`、`app/projects.py`、`app/project_planning.py`、`app/project_routing.py`、`app/project_execution.py`、`app/accounting.py`、原先导报告。

- [ ] 运行下面命令，记录分支/HEAD/未提交改动；新分支名仅为建议，已有同名分支不得重置。

```bash
git fetch origin
git status --short
git log -5 --oneline
git log --oneline HEAD..origin/main
git switch -c zcode/capability-delivery
python -m pytest tests -q
```

- [ ] PR #4 未合并时从包含其功能的 checkout 开始；已合并则用最新 main。保留 main 上新增价格档案与 README 修改。
- [ ] 在 PR 描述登记负责路径、接口变化、测试范围和付费调用状态“未启动”；新旧检查数量有变化时记录原因。
- [ ] 把环境/运行数据放在专用测试目录，普通 CI 不加载真实凭据。

**完成条件：** 可重现离线基线，所有基线失败有归属，不通过删测试或覆盖他人代码消除失败。

## T1：修复增量证据引用

**修改：** `app/project_planning.py`、`app/projects.py`（仅规划/复用接线）。
**测试：** `tests/test_project_incremental.py`、`tests/test_journey_incremental_acceptance.py`；新增 `tests/test_project_reuse_refs.py`。

- [ ] 先添加失败回归：复制真实 `plan.rejected.txt` 到测试输入；验证旧 65 位摘要被拒且原因包含 `reused_tasks[0].files`。不要修改原报告文件。
- [ ] 为新引用格式写测试：有效 task/source_run/paths 可由已验收事件解析；当前文件变动、未验收来源、错版本、缺任务归属、路径逃逸、混用 files/paths 均拒绝。
- [ ] 运行 `python -m pytest tests/test_project_reuse_refs.py -q`，确认新协议用例因实现缺失失败，旧拒绝用例仍有效。
- [ ] 在原模块拆出下列纯解析/验证边界；输出仍使用现有可信 files 结构，勿让模型提供证据：

```python
# 拟新增接口；path_fields 用于精确错误位置。
def parse_reuse_reference(item: dict, path_fields: str) -> dict:
    """校验新/旧二选一结构；非法抛 ValueError，错误含字段路径。"""

def resolve_reuse_references(
    plan: dict, journal: list[dict], workspace: str
) -> tuple[list[dict], str | None]:
    """从已验收来源解引用、核对当前哈希；失败返回具体原因。"""
```

- [ ] 更新 INCREMENTAL_SYSTEM 优先要求引用，不要求复制摘要；旧 parse_plan/verify_reuse 调用点兼容。合法性修复不在此任务额外实现，留给 T9 统一预算。
- [ ] 跑针对性回归及完整后端；提交 `fix: resolve incremental reuse from accepted evidence`。

```bash
python -m pytest tests/test_project_reuse_refs.py tests/test_project_incremental.py tests/test_journey_incremental_acceptance.py tests/test_project_history.py -q
python -m pytest tests -q
```

**完成条件：** 正常 V1→V2 和 no_change 可行；旧错误摘要仍拒绝；所有验证发生在 worker 写盘前；原失败证据保持原样。

## T2：CLI 失败与调用归属

**新增：** `app/cli_observation.py`。
**修改：** `app/router.py` 的 CLI 调用边界、`app/project_execution.py`、必要的 `benchmarks/worker.py` 适配。
**测试：** 新增 `tests/test_cli_observation.py`；复用 `tests/test_benchmark_processes.py`、`tests/test_project_cli_boundary.py`。

- [ ] 用本地模拟子进程输出结构化终局错误后保持运行，写“无需等待总超时即可结束”的失败测试；同时模拟普通日志含 rate-limit 字样但继续成功，不能误判。
- [ ] 定义统一观察记录，事件由执行器发出，不从其他会话共享日志抓取：

```python
def classify_terminal_message(message: dict) -> dict | None:
    """返回 {category, terminal, retryable, status_code, reason} 或 None。"""

def normalize_native_usage(message: dict, call_id: str) -> dict | None:
    """返回有来源的 model.call 增量；缺失项保持 None/unknown。"""
```

- [ ] 明确识别 `rate_limited/unavailable/tool_error/timeout/context_insufficient`；status_code 没采到就 null。适配器版本写进元数据。
- [ ] 进程树只按本次创建 PID 管理；取消、超时、错误读取均清理本次资源；日志去敏并限制长度。
- [ ] 验证取消及 blocked 不进入接手，普通 stderr 不视为成功或失败证据；其他任务进程仍存活。
- [ ] 执行回归并提交 `fix: surface owned CLI failures before task timeout`。

```bash
python -m pytest tests/test_cli_observation.py tests/test_benchmark_processes.py tests/test_project_cli_boundary.py tests/test_project_pool_execution.py -q
```

**完成条件：** 模拟终局错误后立即走退出/清理路径；不是单纯缩短所有模型超时。真实免费通道行为留到 T11。

## T3：可重放调用、费用与预算

**新增：** `app/project_costs.py`。
**修改：** `app/accounting.py`、`app/jev.py`、`app/router.py`、`app/project_execution.py`。
**测试：** 新增 `tests/test_project_costs.py`；扩展 `tests/test_jev_usage_events.py`、已有 accounting 测试。

- [ ] 写表驱动测试覆盖缓存包含/不包含输入、推理包含/不包含输出、免费有来源/零价无来源、CNY/USD/缺汇率、失败无 usage、CLI 占位与子调用去重。
- [ ] 为每次实际请求分配 call_id，重试产生新 ID，重复上报保留原 ID；Jev Choice/Score/风险 q 全走相同计量出口，不修改 fail-open 语义。
- [ ] 实现纯函数，金额 Decimal，输出 JSON 使用字符串：

```python
def price_call(call: dict, tariff: dict, fx: dict | None) -> dict:
    """返回 original_amount/currency/budget_amount/unknown_components/source。"""

def project_cost_summary(events: list[dict], currency: str) -> dict:
    """去重重放，保留已知金额和 unknown；禁止把缺值当零总额。"""

def budget_decision(events: list[dict], proposed: dict, limit: dict) -> dict:
    """按已结算+未结清预留+新预留决定 allow/reason。"""
```

- [ ] 从新口径向旧 `cost_usd` 作兼容投影；没有可确认美元值时不填伪造金额。旧事件只作 legacy_estimate，不重定价。
- [ ] 增加重放测试：重复 settled 只记一次、settled 替代 reservation、未知结果不释放、超支阻断下一次、崩溃未响应不自动重发。
- [ ] 校对实际 HTTP meter 与事件计数可对账；提交 `feat: account for complete project calls and pending costs`。

测试示例（字段是拟新增契约）：

```python
def test_settlement_replaces_reservation():
    from app.project_costs import budget_decision
    events = [
        {"type": "project.cost.reserved", "reservation_id": "r1",
         "amount": "0.10", "currency": "CNY"},
        {"type": "project.cost.settled", "reservation_id": "r1",
         "call_id": "c1", "amount": "0.08", "currency": "CNY"},
    ]
    result = budget_decision(
        events, {"amount": "0.05", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is True
    assert result["projected_amount"] == "0.13"
```

```bash
python -m pytest tests/test_project_costs.py tests/test_jev_usage_events.py tests/test_project_pool_execution.py -q
```

**完成条件：** 费用不重复、缺失不归零；预算重启后不重置，主脑和 Jev 不能绕过本轮调用前预算。

## T4：工作包 v2 和受信检查注册

**新增：** `app/project_contracts.py`。
**修改：** `app/project_tree.py`、`app/project_planning.py`、`app/project_store.py`、`app/projects.py` 项目配置入口。
**测试：** 新增 `tests/test_project_contracts.py`、`tests/test_project_check_registry.py`；扩展 tree/规划兼容测试。

- [ ] 把规格 4.1–4.3 的字段上限逐项变成 schema 校验；拒绝 bool Token、未知版本、绝对路径、未注册检查、未解析接口引用。
- [ ] 实现以下入口，返回 normalized 数据；错误均为带字段路径的 ValueError，不静默删除新约束：

```python
def validate_contract(raw: dict, registry: dict) -> dict:
    """检查并规范化一个执行契约。"""

def validate_strategy(raw: dict, registry: dict) -> dict:
    """复用 expand_tasks 验证拓扑，再验证 contract 和 input_from。"""

def parse_plan_v2(raw: str, incremental: bool, registry: dict) -> dict:
    """验证显式 v2 外壳；不调用模型，不执行命令。"""
```

- [ ] 顶层不带 schema_version 仍走旧 parse_plan；schema_version=2 明确走新入口，首次和增量都有测试。no_change 空策略且复用有效。
- [ ] acceptance_registry 通过调用方配置写事件 `project.acceptance_registry.updated`，每轮冻结版本。argv/cwd/timeout 使用既有确定性校验，计划仅引用 check_id。
- [ ] 旧 test_commands 转 integration ID，既有 UI/API 不要求立即添加新字段。涉及 check_id 重命名需要新版本而非改写旧记录。
- [ ] 跑回归并提交 `feat: validate versioned task contracts and trusted checks`。

```python
def test_direct_strategy_cannot_hide_two_workers():
    from app.project_contracts import validate_strategy
    import pytest
    with pytest.raises(ValueError, match="direct"):
        validate_strategy(
            {"id": "direct", "rationale": "single",
             "tasks": [
                 {"id": "a", "task": "one", "needs": []},
                 {"id": "b", "task": "two", "needs": ["a"]}],
             "integration_check_ids": []},
            {})
```

```bash
python -m pytest tests/test_project_contracts.py tests/test_project_check_registry.py tests/test_project_tree.py tests/test_project_incremental.py -q
```

**完成条件：** 新契约端到端不丢字段；旧数组测试保留原形状；主脑不能通过检查命令注入获得额外权限。

## T5：独立节点验收和结果归因

**新增：** `app/project_verification.py`。
**修改：** `app/project_execution.py`（原 caller 返回之后、step.completed 之前检查）、`app/projects.py`（最终验收接线）。
**测试：** 新增 `tests/test_project_verification.py`。

- [ ] 写失败测试：worker 回 PASS 但可信测试失败；工作区测试被改动；无节点检查；集成失败但各节点通过；接手后不能抹除首尝试失败。
- [ ] 从原 `_run_checks` 行为复用命令执行设施；避免形成一个绕过租约、取消和风险闸的新 shell 执行器。
- [ ] 实现检查与分类边界：

```python
def classify_outcome(attempt: dict, verification: dict | None) -> dict:
    """输出 outcome、evidence_grade、first_pass；不读取模型自评分。"""

def verification_summary(results: list[dict], trusted: bool) -> dict:
    """检查全部成功且可信才 pass；缺失返回 unverified。"""
```

- [ ] 节点检查失败走明确 quality_fail，不在这里另加隐蔽重试循环；所有重试预算由统一 attempt 管理。检查时间计入耗时，模型审查调用计费。
- [ ] 比对 before/after 文件快照，实际越出 write_paths 标 scope_violation 并阻止交付；这是事后检测，不能宣称具备 OS 沙箱。
- [ ] 提交 `feat: record independently verified task outcomes`。

```python
def test_worker_pass_without_trusted_checks_is_unverified():
    from app.project_verification import classify_outcome
    result = classify_outcome(
        {"attempt_index": 1, "execution_status": "completed", "worker_text": "PASS"},
        None)
    assert result["outcome"] == "unverified"
    assert result["first_pass"] is None
```

```bash
python -m pytest tests/test_project_verification.py tests/test_project_delivery.py tests/test_project_review_regressions.py tests/test_project_pool_execution.py -q
```

**完成条件：** 能定位“模型没做好 / 上下文不足 / 通道不可用 / 没有证据”，不会把项目通过当每个节点都一次通过。

## T6：可重建能力档案

**新增：** `app/project_evidence.py`。
**修改：** `app/model_capabilities.py`（官方先验与本地证据分栏），`app/project_projection.py`（摘要）。
**测试：** 新增 `tests/test_project_evidence.py`。

- [ ] 写事件 fixture：不同模型版本/执行器/检查版本不能混桶，同 case 重复不增加独立案例数，失效证据不自动继承。
- [ ] 定义纯投影与查询接口：

```python
def build_evidence_index(events: list[dict], cutoff_ts: float) -> dict:
    """按模型/渠道/版本/任务条件聚合可信记录；不调用模型。"""

def wilson_lower(successes: int, total: int, z: float = 1.645) -> float | None:
    """total=0 返回 None；输入非法拒绝。"""

def evidence_for(index: dict, channel: dict, contract: dict, policy: dict) -> dict:
    """返回 status、样本数、质量/可用性、区间和 empirical_eligible。"""
```

- [ ] 限流样本排除质量标签但纳入端到端可交付统计；取消、未知检查单列。initial/repair 上下文分桶，接手者不继承前者失败或凭空获得从头一次通过。高风险资格受策略限制。
- [ ] 实现缓存原子写入、源事件游标与版本；缓存损坏/删除后重建得到相同结果，不能静默漏掉旧运行。
- [ ] 提交 `feat: derive model capability evidence from verified outcomes`。

```python
def test_no_samples_is_not_zero_or_certain_success():
    from app.project_evidence import wilson_lower
    assert wilson_lower(0, 0) is None
    assert 0.87 < wilson_lower(20, 20) < 0.90
    assert wilson_lower(1, 1) < 0.80
```

```bash
python -m pytest tests/test_project_evidence.py tests/test_model_capabilities.py -q
```

**完成条件：** 没有样本就是 insufficient；UI 所用数字可以逐条追到有检查版本的事件。

## T7：上下文准备

**新增：** `app/project_context.py`。
**修改：** `app/projects.py` 的项目 context hook、`app/project_execution.py`；不改变普通工作流默认上下文。
**测试：** 新增 `tests/test_project_context.py`。

- [ ] 写 fixture 覆盖：串行前驱不自动加入内容、required 超限不能截断、optional 可省略、敏感文件不泄露、缺引用/越界/符号链接拒绝。
- [ ] 实现：

```python
def build_context_packet(
    contract: dict, refs: dict, channel: dict, estimator
) -> dict:
    """返回规格 ContextPacket；complete=False 时不生成可派发任务。"""
```

- [ ] worker 上下文由 packet 构造；审查仍读取其应有的实际工件证据，不能为了精简而误删最终审查材料。复用 `context_enricher`/step_caller，若必须增加 Runner hook 只增加通用扩展点并补普通流程回归。
- [ ] tokenizer 不支持时写 estimate_kind，通道窗口仍硬过滤。记录 prompt_only 与 tool_enforced 的差异，统计原生 CLI 后续调用。
- [ ] 结构化 needs_context 最多补充一次且占同一步尝试额度；不存在此协议时不从自由文本触发循环。
- [ ] 提交 `feat: prepare bounded task context with required references`。

```bash
python -m pytest tests/test_project_context.py tests/test_project_hierarchy_integration.py tests/test_project_runtime_contract.py -q
```

**完成条件：** 能解释给某模型传了什么、缺了什么、为什么选择该窗口；不声称提示词上限等于 CLI 总 Token 上限。

## T8：能力适配策略（先纯函数，后接线）

**新增：** `app/project_strategy.py`。
**修改：** `app/project_routing.py`，保留 legacy 路由。
**测试：** 新增 `tests/test_project_strategy.py`，扩展 `tests/test_project_pool_routing.py`。

- [ ] 写场景：有可靠便宜候选、无样本、Jev 高分但实测差、费用未知、区间重叠、高风险、超窗、预算不足、免费不可用。
- [ ] 实现确定性接口：

```python
def choose_channel(
    contract: dict, candidates: list[dict], evidence: dict,
    jev_suggestion: dict | None, policy: dict
) -> dict:
    """返回 selected/by/rejected/evidence_ids/estimated_cost。"""

def choose_strategy(
    strategies: list[dict], estimates: dict, policy: dict
) -> dict:
    """返回 strategy_id/reason/experimental；无合法策略明确失败。"""
```

- [ ] 资格、费用和 Jev 分字段；质量记录不足不能变成 empirical_eligible。保守 fallback 不伪装成经过校准的选择。
- [ ] 采用规格 7.3 的 direct 默认与保守公式：split 上界须低于 direct 下界扣除 15% 或最小节省金额后的值；保存估算假设，不将单节点概率相乘。
- [ ] 在 shadow mode 对同一输入算新选择，但不得额外 HTTP 请求或改变实际 dispatch；实测计数验证额外调用为零。
- [ ] 提交 `feat: compare direct and split delivery with evidence-aware routing`。

```python
def test_overlapping_cost_ranges_keep_direct():
    from app.project_strategy import choose_strategy
    result = choose_strategy(
        [{"id": "direct", "valid": True}, {"id": "split", "valid": True}],
        {"direct": {"low": "1.00", "high": "1.30", "currency": "CNY"},
         "split": {"low": "0.90", "high": "1.40", "currency": "CNY"}},
        {"min_savings_ratio": "0.15", "min_savings_amount": "0",
         "budget_currency": "CNY"})
    assert result["strategy_id"] == "direct"
    assert result["reason"] == "cost_uncertain"
```

```bash
python -m pytest tests/test_project_strategy.py tests/test_project_pool_routing.py -q
```

**完成条件：** 所有实际派发有明确理由；Jev 断网仍可按既定规则执行，确定性 blocked 不能被放松。

## T9：主脑、执行、恢复及 API 接线

**修改：** `app/projects.py`、`app/project_execution.py`、`app/project_planning.py`、`app/project_projection.py`、`app/project_store.py`。
**新增测试：** `tests/test_project_capability_delivery.py`、`tests/test_project_policy_recovery.py`。

- [ ] 新配置位于 `routing.json.policy.delivery`，按规格 7.1 验证并规范化；旧/new 预算冲突拒绝。缺省 legacy，run 启动时冻结策略、费率、证据 cutoff 和检查版本。mid-run 配置变化不改变既有记录。
- [ ] active 主脑一次生成 direct/可选 split，最多一次字段修复；每次都经费用闸。v2 解析/复用/策略选定/事件落盘后才启动 worker。
- [ ] 将 contract/input_from 传过 tree → normalized plan → steps → caller；用集成测试保证字段没有中途丢失。
- [ ] attempt_id 后端分配；补上下文/换人/修复共用默认 2、最多 3 次上限。跨重启恢复已用次数和预算，不嵌套乘法重试。
- [ ] 新只读 evidence API 验证 project/run 归属，分页 100 上限；ProjectService.get 新字段可选。敏感原文和模型凭据不返回。
- [ ] 写取消/崩溃/恢复 fixture：预留后未发请求、已发未响应、已结算未完成 step、验收未结算、模型返回迟到；不能自动重复不可确定的收费调用。
- [ ] 同项目测试覆盖 V1→V2→no_change→只读提问→服务重启，原数据和历史证据保持。
- [ ] 提交 `feat: wire capability delivery into persistent project runs`。

```bash
python -m pytest tests/test_project_capability_delivery.py tests/test_project_policy_recovery.py tests/test_project_service_contract.py tests/test_project_runtime_contract.py tests/test_journey_incremental_acceptance.py -q
python -m pytest tests -q
```

**完成条件：** 新机制经过 Agent Tree 本身的 ProjectService/Runner 运行；未开 active 时旧项目路径不变。

## T10：用户可见的路由证据

**新增：** `web/src/projects/ProjectRoutingEvidence.tsx`、`web/tests/project-routing-evidence.test.cjs`。
**修改：** `web/src/types.ts`、`web/src/state.ts`、`web/src/LivePanel.tsx`、`web/src/projects/useProject.ts`、`web/src/projects/ProjectPage.tsx`、`web/package.json`。

- [ ] 先扩展数据和命名 SSE 事件契约，客户端仍走现有 api 导出。新 test 加入 test:contracts。
- [ ] 写组件/订阅测试：Jev .9 不显示成功率90%、n=0显示样本不足、费用缺失显示未完整、旧 run 到达不污染新项目。
- [ ] 实现方案选择摘要、节点可展开证据、尝试与检查、费用各项。大树默认折叠，不能在截断节点下暗示全部可见；保留 overflow 数。
- [ ] 页面与 API 重放结果一致；最终交付状态绑定 acceptance 的 run/revision，不能把 run.completed 当已验收。
- [ ] 跑真实浏览器路径：新建→执行→查看派活/失败→验收→追加修改→刷新/重启；使用本地替身完成必需验收，真实模型另记。
- [ ] 提交 `feat: explain task assignment and complete delivery cost in project UI`。

```bash
cd web
npm run test:contracts
npx tsc --noEmit
npm run lint
npm run build
```

**完成条件：** 用户能看见“为何交给它、依据多少、真实花了什么、失败在哪里”，没有假精度百分比。

## T11：四组可复现实验

**新增：** `benchmarks/capability_run.py`、`benchmarks/capability_cases.py`、`benchmarks/capability_report.py`、`tests/test_capability_benchmark.py`。
**修改：** `benchmarks/meter.py`、`benchmarks/processes.py`（只复用并补缺口）、`benchmarks/README.md`。

- [ ] 不修改旧 benchmark 的冻结结果。实现独立入口，默认只 dry-run，不发模型请求。
- [ ] 接口必须包含以下拟新增选项，价格/池配置不包含密钥：

```text
python -m benchmarks.capability_run --dry-run --output <新的绝对目录>
python -m benchmarks.capability_run --run-live --manifest <冻结清单>
    --budget-currency CNY --max-known-cost <本轮获准金额> --output <新的绝对目录>
```

- [ ] manifest 固定四组、精确模型/通道、策略、plan/contract/check hashes、证据 cutoff、随机种子、顺序、缓存条件、代码 SHA、重复数。默认没有 `--run-live` 时拒绝任何出站模型调用。
- [ ] A/B/C/D 全走真实 Runner/ProjectService，控制层仅准备、注入受信策略限制、采集、独立评分。任何基准专用 override 限实验入口，不能从普通项目请求注入任意执行器。
- [ ] B/C 固定同一计划/检查/上下文规则，协调和审查固定，worker 选择才是变量。记录逻辑分摊成本与实际支付，不能混加。
- [ ] C/D 固定同一池、路由政策、证据快照与重试上限；只让 D 依据能力改变规划/任务契约。D 选 direct 仍算 D；不能把旧路由与新路由差别混进拆分收益。
- [ ] 为六类场景写公开 smoke 和独立检查；隐藏检查不复制到模型工作区。V2 使用各组自己的 V1，没基线标 blocked_by_baseline。
- [ ] 离线用 fake provider 验证完整链、失败/缺用量/价格未知/取消/异步验收结算；按匹配最终验收事件取结果。
- [ ] 新预算获准后才运行先导；若没有预算，交付 dry-run、可复现脚本和待执行清单，报告“未实跑”，不能用仿真金额代替。
- [ ] 先导方法通过后扩到至少三次重复；评估集不更新能力档案。整轮预算下一次派发前检查，未知付费通道默认排除。
- [ ] 输出表、JSON、冻结清单、工件哈希、失败归因及原始观测缺口。供应商实扣未查询时只叫刊例/响应费用。
- [ ] 提交 `test: add four-arm capability decomposition benchmark`。

```bash
python -m pytest tests/test_capability_benchmark.py tests/test_benchmark_meter.py tests/test_benchmark_processes.py -q
```

**完成条件：** 可以回答拆分本身是否划算、换模型是否划算、重新拆包是否改善，而不是只展示一次多模型成功动画。

## T12：总验收与交给 Codex 审计

**更新文档：** `docs/adaptive-routing.md`、`docs/project-journey.md`、README 当前能力/限制、CHANGELOG；新增真实实验报告仅在实际执行后。

- [ ] 按规格 D1–D6 和验收矩阵逐条附测试/事件证据；遗漏项列为未完成。
- [ ] 后端、前端契约、类型、lint/build、打包资源验证。检查 wheel 包含新增数据资源；不修改主版本格式迎合外部工具。
- [ ] Git diff 只包含认领范围，无密钥、本机运行数据、旧报告改写。所有新增证据链接可访问。
- [ ] 交回 commit/PR、验证命令及结果、真实调用 run id、成本未知项、恢复和兼容影响；由 Codex 独立审计后处理发现。
- [ ] 初始默认保持 legacy，shadow 和 active 按规格门槛开放；没有重复实测改善证据就不宣称省钱，不默认切换。

总回归：

```bash
python -m pytest tests -q
cd web
npm run test:contracts
npx tsc --noEmit
npm run lint
npm run build
```

## 规格覆盖与审计重点

| 规格 | 任务 | Codex 重点检查 |
|---|---|---|
| §4 契约、检查 | T4–T5 | schema 分流、元数据丢失、模型命令注入、可修改测试冒充独立验收 |
| §5 能力证据 | T5–T6 | 小样本假精度、失败排除偏差、重复计样、版本污染 |
| §6 上下文与规划 | T7–T9 | 必要条件截断、CLI 自主读文件、全局不变量丢失 |
| §7 成本与选人 | T3、T8 | 强制拆包、未知费用归零、Jev 越过经验资格 |
| §8 事件与恢复 | T2–T3、T9 | 双计费、预算/次数重置、崩溃重发、取消后派发 |
| §9 UI/API | T10 | 假成功率、旧 run 污染、事件订阅遗漏、分页越权 |
| §10 前置与兼容 | T1–T2、T9 | 哈希放宽、无来源复用、旧协议静默变形 |
| §11 实验 | T11 | B/C 不同拓扑、评估泄漏、失败剔除、费用漏项 |
| §12 发布门槛 | T12 | 未实跑声称省钱、未经批准默认切 active |

本轮计划交付不包括实现代码或供应商调用。zCode 首批先做 PR-A、PR-B；稳定后进入契约与证据阶段，不一次性把全套新机制塞进 `projects.py`。
