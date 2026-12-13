# AGENTS.md — AgentDiff 开发指南

给 AI 编码助手和人类贡献者的路由手册。根文件只放全局适用的;每个区域有自己的
`AGENTS.md`(目标 ~8k 字符),**动哪个区域先读哪个区域的文件**。

**永远不要放弃正确的解法。**

## AgentDiff 是什么

**同一个项目，不同智能体的独立审计与 Git 协作。** 优先让成员对照原话、引用和版本，发现理解分歧。
`agentdiff team compare` 默认离线，报告仅供核实，不能自动改变分工、验收或团队决定。
已确认的决定通过团队计划与更新记录。工作台支持按需编排、留痕与审计。
对外用 `agentdiff` 和 `agentdiff_*`，维护[兼容入口](docs/migration.md)。

**身份红线(架构定位, 改功能前先对照)**:
- 我们是**被调用的插件**——被 agent(MCP/HTTP)和人(网页/命令)调用, 不自带人格、
  不做自主循环、不养自己的记忆体/目标系统。会话与事件是数据, 不是"自我"。
- 借鉴 hermes 等参考实现时只取**机制**(软删 rewind/家族档案/审批底线/调度纪律),
  不取**形态**(人格文件/自主 agentic loop)。
- 新功能自检: "这个能力离开调用方还有意义吗?" 有 → 偏离插件定位, 重新想。

两条不变量几乎决定每个设计决策,也是 review 任何改动的透镜:

- **事件流是唯一事实记录。** `data/runs/<id>/events.jsonl` 是编排发生什么的唯一
  权威来源;UI、CLI、监测端点都只是它的渲染器。任何新机制必须先落事件再谈渲染;
  任何"内存里有但事件流里没有"的状态都是缺陷。
- **编排层是窄腰,能力长在边缘。** 核心编排器(orchestrator.py)不随产品扩张;
  新能力一律以 技能(skill)/模板(template)/执行器(executor)/插件 的形式到达,
  而不是往核心里加代码。`app/skills.py` SEED 出厂为空就是这条的体现。

## 区域路由表

| 改什么 | 先读 | 关键约束 |
|---|---|---|
| 编排流程/步骤生命周期 | `app/orchestrator.py` 模块 docstring | 四机制(测试闭环/打回/升级/派活)语义不许破坏;每步产物独立落盘(幂等续跑) |
| 模型路由/新供应商 | `app/router.py` 模块 docstring | 三池按真实定价竞价;CLI 执行器只承担 worker;新家族进 `MODEL_CATALOG` |
| 前端 | `web/AGENTS.md` | TS 严格模式;事件渲染一律走 `types.ts` 的契约类型;禁止绕过 `api.ts` 直 fetch |
| 技能库 | `app/skills.py` | 库出厂为空;种子墓碑机制;白盒留痕(skill.injected/routed_by) |
| Jev 决策模型 | `app/jev.py` | fail-open 是铁律:Jev 任何故障都回落,永不挡编排 |
| 部署引导 | `app/server.py` 的 health/setup | 未配 key 必须前置拦截并给指引,不允许跑到一半失败 |
| 测试 | `tests/` | 零网络(FakeRouter/MiniRouter 仿真);新机制必须带测试;基线 83+ 全绿 |

## 技术栈

- 后端:Python 3.12 + FastAPI,零数据库(纯文件存储 events.jsonl/state.json)
- 前端:React 19 + TypeScript + Next.js 静态导出(`web/`),事件渲染走强类型契约(`web/src/types.ts`)
- 执行器:opencode(统一执行层,75+ 家模型)· hermes · 任意 headless CLI

## 红线

1. 密钥只走环境变量或 `/data`(本地),永不进仓库
2. CLI 执行器只承担 worker——planner/reviewer 不会兜底落到有写权限的通道
3. 执行器送出前过风险闸(确定性代码,不依赖网络服务)
4. 安全闸的确定性拦截(blocked)不依赖决策模型——断网时闸必须还在; Jev 只能在 warn 之上单向收紧(可撤销度/需人审达标才升级 blocked), 永远不能把 blocked 放松
