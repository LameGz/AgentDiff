# 更新日志

所有重要变更记录在此。格式参照 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [0.5.1] · 2026-12-31

### 四模型实战压测驱动的 P0/P1 加固

- **消除验证与测试建议中的假通过 / 漏报**：
  - `check_continue._suggest_test_command` 移除 JS/TS 危险的 `test <path>` 兜底（POSIX 内建 `test` 恒返回 0），改为探测 `package.json` 中的 `vitest`/`jest`，未知运行器时不伪造命令；并对 `next_commands` 按目标测试文件去重，同时不让过期 `partial_run` 压掉整文件重跑建议。
  - `workspace_graph.build_import_graph` 将已删除路径（含 `--base` 模式下的已提交删除）保留在解析候选表中，消除“删模块即让调用方在反向影响里隐身”的假阴性；同时按闭包计算 `coverage_complete`，不再因无关超大文件污染整个仓库的验证完整度。
  - `workspace_graph.test_integrity_warnings` 纳入整文件删除的测试文件（含 `--base` 已提交删除）、未跟踪新测试文件、`pytestmark = pytest.mark.skip`、`conftest.py` 中的 `collect_ignore`/skip 及 Jest `.only`/`.only.each`/`fit`/`fdescribe` 告警，并在 `--base` 模式下改为单次 `git diff <base>` 避免重复计数。
  - `verify_store` 校验 `--timeout` 范围（1–3600 s）、Windows 下通过 `shutil.which` 解析 `.cmd`/`.bat` 垫片（保持 `shell=False`）、正确剥离 `python -m pytest` 解释器前缀避免误判 `-m` 为筛选参数、识别 `-kfoo` 紧贴短参和 `tests/` 尾斜杠目录、仅已知测试运行器无参运行时绑定仓库测试、非测试命令与空覆盖统一标为 `unscoped`（不再误判 `fresh`）、超时时刷新失败状态。
- **消除噪音与边缘文案问题**：
  - 区分未跟踪缓存产物（`__pycache__` / `.pytest_cache` / `.pyc` / 未跟踪 `build`/`dist` 等）与 Git 已跟踪源码（不再误过滤 `src/build/tool.py`），且 `is_test_path` 排除 `tests/conftest.py`、`__init__.py` 等非用例辅助文件。
  - `worktree_collisions` 改用 `--untracked-files=all`，并在 `worktree list` 或兄弟 worktree 读取失败/超时时降级跳过并标记 `worktrees_truncated`。
  - `continue show` 在存在超限/隐藏改动文件时返回 `uncertain`，并在存在失败/过期/未测项时清晰提示“现场指纹一致，可续作；验证待补”；HTML 报告补齐静态覆盖提示并修复仅改文档时的空态文案；文本截断补充总数提示。
- **审计报告中文格式容错**（`app/audit_sources.py`）：支持中文头别名（`由:`/`作者:`、`提交:`/`版本:`、`任务:`）与 `引用:` 行（兼容单对反引号包裹），以及同文件紧邻逗号多行段（如 `app/foo.py:17-21, 213-219`）与逐段精准匹配。

## [0.5.0] · 2026-12-31

### 面向一人多 AI（OPC）与小项目的日常闭环

- **新增零配置改后体检 `agentdiff check`**（`app/workspace_graph.py`、`app/check_continue.py`）：无需 `plan.json` 或预先初始化，直接分析当前 Git 脏工作区（或 `--base` 到 `HEAD`）的反向导入影响面、Python 变化函数命中提示、受影响但未验证的测试、测试 diff 断言净减少 / 新增 `skip` 告警，以及同机多 `git worktree` 直接与依赖级碰撞；支持文本、JSON 与零 JS 带 CSP 的单文件 HTML。
- **新增自动过期本地验证账本 `agentdiff verify`**（`app/verify_store.py`）：仅在本地 CLI 显式执行 `agentdiff verify [--spec SPEC.md:行号] -- <命令>`，自动反推测试命令覆盖的源码依赖并记录 SHA-256 指纹，后续任意未提交改动或 Spec 条目改动均自动将对应验证标为 `stale` / `spec_changed`。
- **新增支持脏工作区的同机换 AI 交接 `agentdiff continue`**（`app/check_continue.py`）：区分工具实时读取的硬事实与上个窗口填写的软上下文；工作区未提交修改指纹一致时直接 `ready` 续作，发生变动时输出精确 `drift` 清单而不锁死正文。
- **MCP 扩展至 4 个本地工具**：新增 `agentdiff_check`（纯只读）与 `agentdiff_continue`（不执行任意命令），保留 `agentdiff_team`、`agentdiff_handoff` 与 `agenttree_*` 兼容前缀。

### 核心准确度修复与体验打磨（v0.4.1 合并纳入）

- **审计对比与语义防曲解**：修复 `audit_match.py` 第三份报告引用其他文件或平台时用全组交集静默抹除已有冲突的问题；拆分重试间隔（`重试间隔`）与 `TTL` 避免误归类；修复赋值语句早返回截断同句其余事实及条件词污染；`audit_semantic.py` 新增离线极性/数值复核（`polarity_suspect`），阻止模型把明显相反原话强行归为共识。
- **静态导入与符号级覆盖增强**：`handoff_imports.py` 支持 Python `src/` 布局、`from pkg import *` 与 `importlib.import_module` 识别/未完整标记、Dart 读取 `pubspec.yaml` 解析自身 `package:` 引用、带注释的 JSONC `tsconfig.json`；`handoff_symbols.py` 放宽 `re.compile` 与纯模块级常量表达式，在 AgentDiff 自身 `app/` 上的覆盖率从 4/24（16.7%）提升至 14/24（58%）。
- **团队流程与错误诊断**：`team_store.normalize` 自动稳定拓扑排序，不再要求手写 `plan.json` 预先排序；新增 `agentdiff team decide key=value`；解耦脏工作区提示与无关任务状态（仍阻止脏工作区提交/验收）；`semantic_provider.py` 补充脱敏错误类别（HTTP 状态码 / 超时 / 网络 / JSON 解析），仍不泄露密钥或上下文。

## [0.4.0] · 2026-12-27

### 架构收敛（只保留 AgentDiff 核心）

- **彻底剥离旧 Agent-Tree 编排工作台**：移除 HTTP 控制面（`server.py` / `orchestrator.py` / `projects.py` / `router.py` / `jev.py` / `dream_bridge.py` / `graph_memory.py` / `free_channels.py` / `prd_audit.py` / `session.py` / `skills.py`）、Next.js 前端（`web/`）、Tauri 桌面壳（`src-tauri/`）、个人机器 `config.yaml`、Docker 与基准脚本，消除全部本机无鉴权控制面、密钥外泄 SSRF、RCE 与旧 UI XSS 攻击面。
- **零第三方运行时依赖**：`pyproject.toml` 改为纯 Python 3.10+ 标准库（`dependencies = []`），移除所有 Python 3.11+ 独占调用；`agentdiff mcp` 收敛为纯本地 stdio 进程，仅提供 `agentdiff_team`（只读）与 `agentdiff_handoff`。
- **核心算法与安全加固**：
  - 提取纯标准库 `app/core_utils.py` 与 SSRF 防护的 `app/semantic_provider.py`（仅 HTTPS/loopback、禁止重定向、纯 API 只读）。
  - 修复 `safe_text` 凭据正则缺词界导致的常规词汇误杀（如 `risk-assessment`、`task-scheduler`、`api_key=os.environ`）。
  - 修复 `audit_match.py` 否定极性反转、条件词干扰、单位换算断裂（`m` 单位与词界）、模态误判与中英双语持久化/TTL 匹配。
  - 增强 `audit_sources.py` 带说明文字行的 Python 常量核验与报错行号提示；优化 Windows OneDrive 重解析点兼容性与 `squash`/`rebase` 分叉历史诊断。

## [Unreleased] · 2026-12-13

### AgentDiff

- 新仓库 [LameGz/AgentDiff](https://github.com/LameGz/AgentDiff) 从原项目最后一次发布的源码起步，主打不同智能体对同一项目的认知分歧自动发现。
- 主命令改为 `agentdiff`，MCP 工具使用 `agentdiff_*`。原有启动方式、配置和协作文件仍可使用。[升级说明](docs/migration.md)

## 2026-12-12

### 认知分歧自动发现

- `team compare` 可以直接比较多份独立 Markdown 报告。离线标出分歧、共识、待辨别项和缺失证据，保留原话、未表态者与 Git 版本。提供 Markdown、JSON 和可筛选的单文件 HTML。
- 共享报告可放入 `TEAM/audits/`，由 `team brief`、`team refresh` 和只读 MCP 工具 `agenttree_team` 展示。对照结果能关联负责人和下游任务，不改变任务状态。
- 可选用已有智能体补充语义分组。校验本轮快照、独立署名和原话。只有明确指定 `--provider` 才向指定 API 发送材料。[使用指南](docs/audit-comparison.md) · [离线演示](examples/audit_demo.py)

### 同一项目，多位开发者和智能体

- 新增 `team init/brief/share/update/refresh`。个人计划默认保留在 Git 目录，显式共享后，同事可以只用 Markdown 和 Git 参与。
- 对照每个任务的假设与团队决定，提示重叠写入范围，保留分支间的并行声明。验收由另一署名附上依据。项目约定或代码改变后，重新检查相关任务。
- 新增只读 MCP 工具 `agenttree_team`、离线 HTML 看板、[五人演示](examples/team_demo.py)和[操作指南](docs/team.md)。

### Git 任务交接

- 新增本地 `handoff discover/save/resume` 和 MCP 工具 `agenttree_handoff`。按仓库、分支、任务核对版本，冲突和未提交改动优先要求复核。
- 绑定任务计划后，沿 Python、Dart、JavaScript 和 TypeScript 的导入关系发现缺失的读取路径和任务依赖。可在本地查看两次提交间的引用证据。
- 对可识别的 Python 顶层函数体修改，区分先查、后查任务。原文件级命中保留。
- Web 顶栏增加 Git 交接指南。[操作说明与版本兼容](docs/task-handoff.md) · [离线示例](examples/handoff_demo.py)

### 2026-10-24 项目交付

### 新增
- 版本化任务契约与独立验收：调用方注册受信检查（版本/源摘要冻结），计划只引用检查 ID；worker 写盘后先做文件差异与节点检查再放行，检查失败/越界阻止交付，PASS 文本不产生质量样本；v2 复用同时核对任务级文件台账。
- 实测能力证据：从 `project.task.verified` 事件重建可删除的能力投影，分桶含版本/条件/阶段，渠道显式钉版才继承资格；无样本显示 insufficient，服务类失败不进质量分母但进端到端可交付统计；`GET /api/projects/{id}/evidence` 只读。
- 受控上下文包：契约 worker 上下文按必要引用装订，缺失/敏感/超预算在派发前拦截且不触发换人；估算方式与缺口显式记录。
- CLI 观测与完整计量：终局错误（限流等）早于总超时返回、只清理本次进程树；每次真实请求独立 `call_id`（含 CLI 原生子调用与失败请求）；费用 Decimal 口径，缓存/推理包含语义、无来源零价、外币与未知结算均不归零；Jev 风险研判进项目计量。
- 交付策略框架：`policy.delivery`（legacy/shadow/active + 预算 + 资格阈值），shadow 零额外调用记录确定性比较，active 校准后可改派；预留-结算预算闸跨重启恢复；direct/split 保守比较与 `GET /api/projects/{id}/routing-evidence`。
- 工作台「派活与费用」证据卡：方案/节点/尝试/检查/费用分列展示，Jev 置信与实测资格分字段，无假精度百分比。
- 四组能力消融实验离线链：冻结清单（计划/检查哈希、种子顺序、代码 SHA）、真实编排零出站 dry-run、`blocked_by_baseline` 与幸存偏差标注；`--run-live` 需冻结清单与预算上限，当前未实跑。

### 修复
- 增量复用改为引用式声明：模型只引用任务/run/路径，摘要由后端从已验收证据解析并对照当前磁盘；拒因落到具体字段，非法计划的原文与拒绝事件不因诊断异常丢失。
- 快照截断按确定顺序采证，不再依赖文件系统遍历次序。

## [Unreleased] · 2026-10-19


## [0.3.1] · 2026-10-19

### 新增
- 统一项目模型池：有来源的具体型号能力档案、通道级价格/额度/模态/上下文约束，以及完整 Jev 评分和回退证据。
- 有界分层任务树：最多96节点、4层，支持 API 协调/阶段审查与 CLI 实现；共享工作区串行执行。
- 项目步骤有限接手、取消立即停止、无权限通道本轮排除，以及按预留和已观测费用检查后续调用。
- 主脑获得真实候选池摘要；后续只读问答与增量修改延续项目历史和同一模型池。

### 修复
- 模型知识库平铺/包装格式与数据目录不一致，保存的能力描述现在可进入真实派活输入。
- Score 请求按官方协议发送有序 criteria；Jev 用量可观测，CLI 缺失用量明确标识。
- 去除规划预选与实际执行的重复路由；阶段审查失败不能被最终 PASS 覆盖；未知价格不再从模糊家族表猜测。
- 工作台订阅真实路由/接手事件，区分协调、实现、审查和策略回退；不再固定声称审查模型为中档，并提示未展开节点及不完整用量。

### 验证与限制
- 真实模型路径包含超过四个执行候选、分层协作、同项目追加修复与迭代；保留403、无效计划和独立补测发现的遗漏。
- 本轮是开发过程冒烟验证，不是冻结的三组重复经济性 benchmark；没有完整账单，不发布节约率。

## [0.3.0 后续项目工作区] · 2026-10-19

### 新增
- 持续项目工作区：版本化需求、只读问答、同版本失败重试、固定目录和交付历史。
- 基于已验收交付的增量规划，任务复用须校验来源、基线版本与实际文件哈希。
- 项目工作台：会话与草稿恢复、模型分工、真实检查、版本切换和窄屏交付面板。
- 显式真实模型 benchmark：精确对账、事务与并发库存、原项目追加需求；合并 API、Jev 与原生 CLI 用量，独立评分并保留失败。

### 修复
- 项目及共享目录写入租约覆盖完整运行，拒绝重复执行与竞争写入。
- CLI 绑定工作目录；规划/审查保持 API 通道；自测、取消、续跑和返工的完成条件一致。
- 前端异步回调与事件订阅隔离，过期响应不再污染另一项目或运行。
- 计划失败、审查覆盖不足、验收失败与长运行状态明确展示；历史验收对应真实交付运行。
- 路由与 Jev 请求补充 User-Agent，空返回尝试也保留已返回的用量；Compose 默认仅发布本机端口。

### 文档
- 全量重写 README，说明主脑/Jev/模型池、安装、连续交付、真实测试和现阶段限制。
- 同步项目手册、前端技术栈和 MCP 自动入口说明；不以未知费用或模型自述替代验证。

## [0.3.0] · 2026-10-11

### 新增
- **Kilo 免 Key 免费通道**（app/free_channels）: 公共网关目录探测(只认服务端 isFree=true,
  双通道 代理+直连), 显式勾选接入不覆盖已有配置; 实测 16 个免费模型
- **图记忆**（app/graph_memory + memory_lifecycle）: 事件权威投影成图(run/step/artifact/
  event/operation/conversation), 有界 BFS 检索(深度2宽5), Synapse 真实 schema 导出
  (可配 canonical 索引); 服务生命周期自动快照
- **PRD 路径审计**（app/prd_audit）: 需求清单+验收分离"执行完成/审计通过", 勾通过必须
  引用真实产物原文(哈希校验), 返工/产物变更自动失效; 模型拆分/独立审计可选(仅 API
  reviewer, 拒 CLI 执行器)
- **Dream Layer 联动**（app/dream_bridge）: 显式 NREM(本地入图)/REM(投递废料)/跑一夜
  (fake|real)/晨报/人工确认; webhook 外发闸剥离; 无上游 NREM 接口, NREM 为 agent-tree
  侧整理不冒充
- **MCP 4 新工具**: agenttree_memory / agenttree_prd / agenttree_dream /
  agenttree_free_channels(全部显式动作)
- **前端四面板**: Compose 左列 PRD+Dream, 中列图记忆, 供应商页免费通道

### 修复
- 事件序号根基 bug: 服务重启后重号、并发写乱序(图引用可靠性前提)
- SSE 订阅无 run 过滤导致串台 + 回放/订阅间隙丢事件(先订阅后回放消重)
- GitHub 技能导入: trees 单次调用(匿名限流 60/h 烧不起) + 代理/直连双通道换路

## [0.4.0] · 2026-10-07

### 新增
- **TIERS 档位指派页**: 四槽(light/mid/heavy/ultra)各显示当前指派模型 + Change 按钮
  → 全局模型选择对话框(37+ 探测模型带真价/擅长/总结, 搜索过滤, 点选指派, 多选保存);
  留空 = 该档按价格竞
- **免费模型雷达**: 三路并查(OpenRouter $0 目录 + opencode zen 免费档 + 本机对照),
  一键接入 light 档
- **自定义通道**: 不在目录里的端点(base url + key 探测建档, 家族聚合只留当打版本)
- **MCP server** (`mcp_server.py`): 9 工具暴露编排能力——`agenttree_run` 把 SSE 事件
  实时映射成 progress 通知(agent 像看直播一样收到每步研判与派活); 服务没起自动拉起
- **懒启用**: ZCode `/agenttree` 一条命令拉起服务+开直播页(ctl.py start/stop/status/open)
- **模型知识学习**: `/api/models/learn` + 探针带回官方描述/真价/上下文, 落 models.json;
  Jev 派活 criteria 优先读知识库(擅长标签+一句话定位+真价)
- **`#watch=<run_id>` 深链**: 打开页面自动锁定直播那场 run
- **ULTRA 顶配档**: 路由梯子扩为 light→mid→heavy→ultra(Jev 不自动派, 显式指定/升档末站)
- **成本账本**: model.call × providers 真实定价, run.completed 带 `cost_usd`, 面板显示
- **校准回路**: `app/calibration.py` 扫 events.jsonl 做决策-结果配对, p 分桶成功率→建议阈值
- **hermes 四件套**: 家族档案(app/profiles.py, 8 家 thinking 策略分派)/会话软删 rewind/
  密钥分层供给(app/secrets.py, ErrorKind 九类)/错误重复计数(同 signature 第2次升档)
- **测试闭环增强**: 批量问询(派发时一次问 route+needs_review)/风险闸模型侧 blast radius
  (warn 且不可撤销≥1.5 或需人审≥0.7 单向升级 blocked)/sharp 双闸(p≥0.7 且 margin≥0.15)

### 修复
- 保存/删除语义: 覆盖层墓碑(删了不再复活) + key 三级继承链(UI 保存不再抹掉 env key)
- glm-5.3 系空返回根因: thinking 默认 disabled(config.yaml), flash 预算 4096→8192
- secrets.env 加载(run.py 启动自动灌入)——key 不再随 shell 会话丢失
- 通道页供应商按域名归一去重(api.deepseek.com 与 /v1 同家, 不再重复占卡)
- 保存端点 200 空响应(`_Empty` 类插进装饰器与函数之间, POST 一直打在类上)
- LIVE 页 v6 遗留 `#live{display:none}` 导致整页隐藏的潜伏 bug

### 变更
- **定位红线**: 编排插件层, 不是智能体(不做人格/自主循环/记忆体)——写入 AGENTS.md
- LIVE PANEL 监控屏(终端风常转架构图): 布局永不移动, 动的是状态; 真实事件驱动
- 前端迁移 React 19 + TypeScript + Vite(types.ts 契约层, tsc 编译期拦截)
- Providers 页交互对标 hermes-cn: 网格卡片在上 + 详情面板在下(配置唯一发生地)

## [0.3.0] · 2026-10-05

### 新增
- 判决实验五场(量化对比): 轻文本/难文本/开发任务/便宜 Worker/鹈鹕骑车(五臂归因)
- 判决结论: 难文本编排 100% vs 一把梭 80%; 开发任务编排是唯一形态(一把梭无法自证);
  免费模型当 Worker $0.002 拿 100%; 专家提示占画质涨幅 3/4, 编排回路本体 +1 分
- 技能库白盒: GitHub URL 导入/手建/agent 添加; 双模(call 派遣 / pack 装备注入);
  右键改分类/删除; 使用计数留痕
- PRD 路径衍生: 金字塔固定, 路径由 PRD 从技能库衍生

### 修复
- parse_skill_md shebang 剥离(脏卡修复)
- GitHub 目录条目 download_url=None 批量导入失败(改 path 拼 raw URL)

## [0.2.0] · 2026-10-04

### 新增
- React 19 + TypeScript + Vite 前端迁移(types.ts 契约层)
- hermes 提供商目录接入(37 profiles 核对)
- Jev 决策模型真接入(jevmodel.org System One, fail-open)
- opencode 统一执行层(一个二进制驱动 75+ 家模型干活)

## [0.1.0] · 2026-10-03

### 新增
- 初始发布: 多 Agent 协作编排层
- 主脑编排 + Jev 研判分档 + light/mid/heavy 三池派活 + Advisor 三节点审计
- needs-DAG 波次并行 + 幂等续跑 + 工作层修订 revise
- 执行器风险闸(CLI 送出前确定性拦截破坏模式)
- 事件流 events.jsonl 单一事实源(每次决策留痕)
- FastAPI + SSE + REST 三命令(任意 agent 唤醒协议 skills/agent-tree/SKILL.md)
