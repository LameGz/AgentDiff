# 项目协作工作台

[回到首页](../README.md) · [团队分工](./team.md) · [只做本地交接](./task-handoff.md) · [项目生命周期](./project-lifecycle.md)

要分配智能体执行任务、订阅运行进度或核对交付时，使用编排服务和工作台。以下是原有工作流、配置和历史测评的完整说明。测试表中的结果对应各自记录的版本与环境。

## 功能

<table>
<tr>
<td width="50%" valign="middle">

### 持续项目：需求、版本、验收在同一个地方

新建项目绑定工作目录与验收命令；追加需求进入下一版，失败在同版本重试；版本选择器回看上一版。项目 ID、目录与需求历史跨服务重启恢复。

[项目手册](./project-journey.md) · [HTTP 生命周期](./project-lifecycle.md)

</td>
<td width="50%">
<img src="./images/project-journey-v2.png" alt="同一项目追加修改后的 V2 编排与验收记录" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### 混合模型池：按工作选模型

免费、低价、强模型放进同一个池；API 模型、OpenCode 等 CLI 和自定义执行器共用一套工作流。项目模式按任务难度、专长与估算费用选择主脑、协调、实现和审查模型，候选数量不限四个。四档 `light / mid / heavy / ultra` 是能力档位；Jev 只做判断，不写代码。

[路由实现](../app/router.py) · [配置示例](../config.yaml)

</td>
<td width="50%">
<img src="./images/workspace-dark.png" alt="TIERS 档位页：四档指派与待分类模型池" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### 运行记忆图：事件流的可检索投影

`events.jsonl` 是唯一事实记录；图记忆是它的投影，不是第二套真相。按组件 / 文件 / 步骤检索，深度 2、宽度 5 的有界 BFS，可导出 Synapse。

[图记忆](../app/graph_memory.py) · [生命周期](../app/memory_lifecycle.py)

</td>
<td width="50%">
<img src="./images/features/memory-graph.png" alt="运行记忆图：事件流投影出的节点与关系" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### 事件先于界面：每一步都能回放

谁在几点被派了什么、Jev 研判了什么、哪一步返工、花了多少 token，全部落事件流。网页、CLI 和图记忆都只是它的渲染器。

[事件层](../app/events.py) · [编排器](../app/orchestrator.py)

</td>
<td width="50%" valign="middle">

```json
{"type":"run.started","tier":"mid"}
{"type":"jev.note","tier":"mid"}
{"type":"step.started","step":"core_impl"}
{"type":"step.routed","step":"core_impl","provider":"free-flash"}
{"type":"step.tests","step":"core_impl","ok":true}
{"type":"step.rework","step":"biz","review":"audit"}
{"type":"run.completed"}
```

</td>
</tr>
<tr>
<td width="50%" valign="middle">

### 给其他智能体调用

15 个 MCP 工具和 HTTP 生命周期接口。现有编码智能体可以发需求、订阅进度、取回交付，不必自己再实现一套调度循环。

[MCP 协议](../skills/agentdiff/SKILL.md) · [工具定义](../app/mcp.py)

</td>
<td width="50%" valign="middle">

```text
MCP 15 tools
  start · run · status · result · events · revise
  skills · calibration · free
  memory · prd · dream · free_channels · handoff
```

</td>
</tr>
</table>

### 其他工具

- **免费模型雷达** —— OpenRouter `$0` 目录 + OpenCode zen 免费档 + 本机对照；额度、期限与可用性取决于供应商。
- **Kilo 免 Key 通道** —— 公共网关目录探测，显式勾选后接入；发现目录不代表已完成调用测试。
- **PRD 路径审计** —— 需求清单与验收分离，“执行完成”不等于“审计通过”；结论必须引用真实产物原文。
- **Dream Layer** —— 显式 NREM / REM / 晨报 / 人工确认；不会自动运行，也不会执行梦话。
- **技能库** —— 出厂为空，按路由描述注入；空文件夹可见，没有技能可派时主脑不会硬编一个。
- **成本账本** —— API 与 CLI 的可观测程度不同；未知价格不等于零费用，套餐额度也不等于按量价。
- **风险闸** —— 确定性代码判定，断网也在；Jev 只能在其基础上收紧，不能把 blocked 放松。
- **校准回路** —— 扫事件流做决策-结果配对，p 分桶成功率反哺阈值。

## 工作方式

```mermaid
flowchart TD
    A[用户需求 / 后续修改] --> B[项目与版本记录]
    B --> C[Jev 研判主脑候选]
    C --> D[API 主脑拆成有界任务]
    D --> E[Jev 研判执行模型]
    E --> F[免费 / 低价 / 强模型执行器池]
    F --> G[实际文件与自测]
    G --> H[API 审查模型]
    H --> I[调用方验收命令与文件证据]
    I --> J[版本交付与历史]
    J --> A
```

主脑负责拆解，Jev 提供判断，AgentDiff 负责调度、记录与状态管理。Jev 无配置、故障或置信度不足时按既定规则回退；日志里的 `by=default` 不能解释成 Jev 高置信度决策。

项目模式支持统一候选池和有界分层任务：模型池不限四个候选，任务树最多96个节点、4层。API 协调节点可以指导子任务，CLI 节点负责写盘，API 阶段审查再回收结果；共享工作区的任务仍串行执行。主脑会收到实际候选池摘要，按任务规模决定拆分粒度。

Jev 的能力判断和代码的价格计算分别留痕。`by=jev-fit-cost` 表示在适配判断达到阈值的候选中选较低估算费用，`policy-fallback` 表示保守回退；两者都不代表全局最优或已经提高准确率。[配置与边界](./adaptive-routing.md) · [有来源的模型能力研究](./model-capabilities-2026-10-19.md) · [本轮真实路径与遗漏](./benchmarks/adaptive-pool-2026-10-19.md)

项目模式当前按顺序运行实现工作包。普通工作流支持依赖关系与并发波次，两者的能力边界不同。

## 真实测试与 Benchmark

用同一需求、独立检查和真实模型调用，对照单模型执行与 AgentDiff 混合模型编排。规划、Jev、CLI 工作者、审查和返工的开销都计入，避免只统计小模型的 Token。

| 任务 | 组别 | 独立检查 | 执行 / 验收 | 总 Token / 生成费参考 |
| --- | --- | --- | --- | --- |
| 精确对账 | 单 GLM-5.3 | 40/40 | completed | 163,245 · $0.103511 |
| 精确对账 | AgentDiff 混合池 | 40/40 | completed / accepted | 294,704 · $0.003315 |
| 事务与并发库存 | 单 GLM-5.3 | 18/18 | completed | 483,449 · $0.268432 |
| 事务与并发库存 | AgentDiff 混合池 | 18/18 | failed / failed | 1,315,332 · $0.002795 |
| 追加预留功能 | 单 GLM-5.3 | 26/26 | completed | 763,121 · $0.322285 |
| 追加预留功能 | AgentDiff 混合池 | 26/26 | failed / failed | 588,097 · $0.003795 |

- **精确对账**：两组都交付成功、检查 40/40；付费生成参考小计降低 **96.8%**，总 Token 增加 **80.5%**，耗时从 148.3s 增至 197.0s（**+32.8%**）。
- **复杂库存 / 追加修改**：混合池检查 18/18、26/26，但分别在 496.0s、492.0s 失败（480s CLI 超时）；不能追认整轮成功，也不能宣称同等交付下省钱。
- **三项都未观察到检查得分提升。** 这是一次配对工程试验，不是统计显著性，也不是账户实扣账单；价格是公开标价参考。
- 失败、未知费用、路由回退和观测缺口都保留在报告里，没有用复测伪装成原始证据。

方法与逐项记录 → [真实 benchmark 报告](./benchmarks/2026-10-19.md) · 复现入口 → [benchmarks/](../benchmarks/README.md)。历史实验另见 [测试日志](./test-log.md)；不同任务、模型、价格和输出预算之间不能直接比较“节省率”。

> 编排可能降低强模型的使用量，也可能因为拆解、重复上下文和审查增加总 Token 或耗时。小任务不一定值得拆，复杂任务也不保证自动完成。

新增的 [自适应模型池实跑记录](./benchmarks/adaptive-pool-2026-10-19.md) 覆盖分层任务、超过四个执行候选、同项目追加修改和失败换人，保留失败与遗漏；它不是与上表配对的经济性基准，不能据此推算节省率。

准备自己的实验：[当前池输入/输出/缓存价格与能力](./model-pool-prices-2026-10-19.md) · [五类测试用例与先导规则](./benchmarks/pool-test-cases-2026-10-19.md)。

[六轮先导实测](./benchmarks/pool-pilot-2026-10-19.md)：库存任务两组独立检查均18/18，当前统一池估算费用反而高62.3%；追加修改被无效复用摘要阻断。失败与计量边界如实保留，不能据此宣传普遍省钱或准确率提升。

## 快速开始

已验证环境：Python 3.12、Node.js 22、Git。完整工作台需要构建前端；仅安装 Python 服务时提供内置简版界面。

```bash
git clone https://github.com/LameGz/AgentDiff.git
cd AgentDiff
python -m venv .venv
```

激活环境：Windows PowerShell 执行 `.venv\Scripts\Activate.ps1`，macOS / Linux 执行 `source .venv/bin/activate`。随后：

```bash
python -m pip install -e .
cd web
npm ci
npm run build
cd ..
python -m app.main serve
```

打开 **[本地工作台](http://127.0.0.1:18096/)**。在供应商页面配置 API 端点、模型和密钥，通过 **[配置检查](http://127.0.0.1:18096/api/setup)** 确认可用通道。

项目模式需要可用的 API 模型及至少一个 CLI worker；规划和审查不会降到有写权限的 CLI 通道。使用 OpenCode 时，还需要安装并配置 OpenCode 本身，确保目标模型可用。

<details>
<summary><strong>配置自己的模型池（YAML 示例）</strong></summary>

通过设置页面或 `config.yaml` 配置通道。以下是结构示例，模型和价格需按自己的供应商核对；不填价格表示未知，不能当作免费。

```yaml
providers:
  brain:
    base_url: https://open.bigmodel.cn/api/paas/v4
    key_env: ZAI_API_KEY
    model: glm-5.3
    tier: heavy
    max_tokens: 8192
    extra:
      thinking: {type: enabled}
      reasoning_effort: low
  worker:
    kind: cli
    model: opencode/glm-5.3-flash-free
    tier: light
    cmd: opencode run --pure -m opencode/glm-5.3-flash-free
    timeout: 600
```

CLI 命令接收 stdin 提示词，stdout 作为步骤交付说明，在项目绑定目录中执行。还可以增加中档 API 模型负责审查，并接入多个 CLI worker 供路由选择。免费模型的可用性、配额和活动期限取决于供应商。

Jev 可选。原生 System One 通道通过 `JEVMODEL_API_KEY`、`JEV_BASE_URL`、`JEV_MODEL` 配置，也支持本地 OpenAI 兼容决策模型；具体见 [Jev 实现](../app/jev.py)。环境变量须在服务启动之前设置。

</details>

## 跑一个项目，再追加修改

1. 进入「项目」，新建需求，选择工作目录并填写验收命令。例如 `[["python","-m","pytest","-q"]]`。
2. 启动项目，观察主脑计划、各任务的模型与运行状态。
3. 在「交付与验收」查看检查结果、文件变化和交付说明，确认当前版本的验收状态。
4. 继续在同一项目「提交修改」，例如“保留现有功能，增加 CSV 导出”。已有验收基线时走增量规划。
5. 使用版本选择器回看上一版；选择「提问」解释项目状态；失败后可在同一版本重试。

项目 ID、工作目录和需求历史保持关联。刷新和服务重启后可以恢复；中断的写入任务不会自动重放。复用旧任务必须引用真实来源运行和匹配的文件哈希。

> **已实跑的路径：** FastAPI + SQLite 项目任务管理 V1，通过验收后，在同一个项目追加 CSV 导出、筛选修复和启动说明修正，V2 再验收；浏览器创建的数据在代码迭代和服务重启后仍保留。

历史交付保存验收和文件指纹元数据，不是完整源码版本控制；代码版本仍应交给 Git 管理。详见 [项目工作区手册](./project-journey.md) 和 [HTTP 生命周期接口](./project-lifecycle.md)。

## 给其他智能体调用

AgentDiff 是可被调用的编排层。现有编码智能体可以发送需求、订阅进度、取回交付，无须自己再实现一套调度循环。

### MCP

支持 stdio MCP 的客户端可配置：

```json
{
  "mcpServers": {
    "agentdiff": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/LameGz/AgentDiff", "agentdiff", "mcp"]
    }
  }
}
```

需要已安装 `uv`，且 Git 能访问仓库。此方式安装 Python 服务和简版界面，完整工作台按源码方式构建。客户端外层配置格式以对应宿主为准。

| 组 | 工具 |
| --- | --- |
| 编排 | `agentdiff_start` · `agentdiff_run` · `agentdiff_status` · `agentdiff_result` · `agentdiff_events` · `agentdiff_revise` |
| 资产与路由 | `agentdiff_skills` · `agentdiff_calibration` · `agentdiff_free` |
| Git 任务交接 | [`agentdiff_handoff`](./task-handoff.md) |
| 只读项目分工、[独立审计对照](./audit-comparison.md)与复核 | [`agentdiff_team`](./team.md) |
| 记忆与审计 | `agentdiff_memory` · `agentdiff_prd` · `agentdiff_dream` · `agentdiff_free_channels` |

### HTTP

```text
POST /api/run                          发起普通工作流
GET  /api/events/{run_id}               订阅 SSE 事件
GET  /api/runs/{run_id}/result          读取交付正文
POST /api/projects                     创建持续项目
POST /api/projects/{id}/run             启动 / 同版本重试
POST /api/projects/{id}/turns           追加修改 / 只读提问
GET  /api/projects/{id}                 项目、历史与验收
```

完整接口以运行服务的 [OpenAPI](http://127.0.0.1:18096/docs) 为准。普通自动入口支持 `AGENTDIFF_PLANNER_PROVIDER` 指定规划 API 通道；项目模式有独立的主脑选择流程。

## 记录、权限与边界

- **事件先于界面。** `data/runs/<id>/events.jsonl` 是事实记录，状态、工作台与图记忆是投影。
- **密钥保存在本机。** 通过环境变量或本地配置提供；`secrets.env` 不入 Git，也不要把密钥放进需求。
- **执行器需要自己的隔离。** 发送前有确定性风险闸，Jev 只能在其基础上收紧；它们不能替代操作系统、容器或 CLI 权限配置。
- **当前面向可信本机。** 服务与 Compose 默认发布到 loopback；多人或远程访问需另配认证和访问控制。
- **证据有上限。** 项目快照默认最多 500 文件、单文件 4 MiB，文本审查约 64,000 字符。覆盖不足时需要额外审查。
- **费用不是账单。** API 和 CLI 的可观测程度不同；未知价格不等于零费用，套餐额度也不等于按量价。
- **接手有上限。** 普通显式固定通道保持原语义；项目模式默认最多两次模型尝试，可在同角色权限范围内换人，取消和硬风险拦截不会触发换人。失败可能留下部分文件，验收前不会算作交付。
- **预算是估算与观测闸。** 可在项目下一次调用前按预留估算和已观测费用检查预算；不能限制供应商单次请求内部超支，也不能把缺失用量或未知价格算成零账单。
- **能力适配交付是分阶段启用的。** 版本化任务契约、独立验收、实测能力证据、受控上下文与 direct/split 比较已可用；交付策略缺省 `legacy`，`shadow/active` 需显式配置；split 自动入选需要策略级费用区间估算（尚未接入，当前恒保守 direct）。实测资格门槛（样本数/家族数/Wilson 下界/版本钉死）是工程策略，不是模型成功率承诺；无样本显示证据不足。
- **四组消融实验只有离线链。** `python -m benchmarks.capability_run --dry-run` 走真实编排但零出站模型调用；真实付费对比实验需要新的预算授权与冻结清单，当前未实跑、无节费结论。
- **桌面安装包尚未完成验收。** [Tauri 源码](../src-tauri/) 已有，当前已验证交付以本地网页工作台为主。

源码运行默认使用仓库内 `data/`、`config.yaml`、`secrets.env`。安装态默认使用 Windows `%APPDATA%/agentdiff` 或其他平台 `~/.agentdiff`；可通过 `AGENTDIFF_HOME`、`AGENTDIFF_DATA`、`AGENTDIFF_CONFIG` 配置位置。

## 开发与验证

```bash
python -m pip install -e . pytest httpx
python -m pytest tests -q
cd web
npm run lint
npm run test:contracts
npm run build
```

本轮 2026-10-19 复跑：后端 **578 passed、1 skipped**，前端 **65 passed**，TypeScript 与生产构建通过；lint 退出码 0，仍有既有警告。普通回归使用模型与执行器替身，不消耗供应商额度；真实 benchmark 需显式启动。

## 致谢

- [codeg](https://github.com/spacering-net/codeg) —— 工作台设计体系（shadcn token / 组件库 / Tauri 桌面形态）参考与移植来源（Apache-2.0）
- [trellis](https://github.com/yarg119/trellis) —— Jev fork layer 思路出处（sharp/split 路由、fail-open）
- [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent) —— 家族档案 / 软删 rewind / 密钥分层 / 调度纪律参考
- [Eynzof/Hermes-CN-Desktop](https://github.com/Eynzof/Hermes-CN-Desktop) —— 设置页交互形态参考
- [emilkowalski/skills](https://github.com/emilkowalski/skills) —— UI 动效纪律（taste pass）
- [ythx-101/live-panel-skill](https://github.com/ythx-101/live-panel-skill) —— LIVE PANEL 动效语法出处
- [opencode](https://github.com/sst/opencode) —— 统一执行层（75+ 家模型共用的“手”）
