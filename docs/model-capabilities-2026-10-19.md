# 模型能力研究与路由依据

核实日期：2026-10-19。对应结构化种子：`app/model_capabilities.json`。这是可更新的路由先验，不是本项目已经实测的能力排行榜。初期一个月后复核；价格、活动和通道可用性在实际运行前复核。

## Jev 能做什么

[官方入门](https://docs.typesafe.ai/introduction)把 Jev 定位为对状态回答有界问题的决策模型。它能在候选中选择、分项评分和判断审查必要性；生成任务计划由生成模型承担。[Choice](https://docs.typesafe.ai/primitives/choice)最多接受255个选项，可组合多题；更大的池可分批逐项评价。[组合评分](https://docs.typesafe.ai/patterns/composite-scoring)建议拆开维度，再由程序组合。

[1.13 已知限制](https://docs.typesafe.ai/model-jaggedness/jev-1.13)明确提到数学精度、候选顺序和无关上下文问题。因此价格、预算、排序和图校验交给代码；confidence 不当成任务通过概率。Jev 可以参与价格优化，但它自身不能证明一棵任务树的全局最优性。

## 有来源的模型定位

下表“建议任务”是根据官方能力作出的初始分工建议，仍需用本项目同类任务校准。未找到可靠独立证据的“某家最强”不作为事实写入。

| 具体模型 | 核实到的能力/限制 | 初始建议任务 | 来源 |
|---|---|---|---|
| GLM-5.3 | 文本输入；1M上下文；官方定位复杂工程、长程Agent | 项目规划、跨模块分析与审查 | [BigModel](https://docs.bigmodel.cn/cn/guide/models/text/glm-5.3) |
| GLM-5.3-Flash | 原生视觉/视频输入、文本输出；1M上下文；官方强调视觉编码和文档工作流 | 前端截图实现、文档处理、视频理解；实际操作需执行器 | [Z.AI](https://docs.z.ai/guides/vlm/glm-5.3-flash) |
| GLM-4.7-Flash | 官方免费模型入口；其他供应商的额度不能由此推定 | 有界文本与编码子任务，先检查配额 | [BigModel](https://docs.bigmodel.cn/cn/guide/models/free/glm-4.7-flash) |
| deepseek-flash → V4.1-Flash-1017 | 当前别名映射和1M上下文可核实；Vision文档明确图片输入 | 编码、工具使用、截图理解；前端质量需专项测 | [版本和价格](https://api-docs.deepseek.com/quick_start/pricing/)、[视觉接口](https://api-docs.deepseek.com/guides/vision/) |
| deepseek-v4-pro → V4-Pro-0813 | 当前定价表标为不支持视觉；支持工具和思考 | 文本推理/编码候选，不能因为Pro名称就优先于新Flash | [DeepSeek](https://api-docs.deepseek.com/quick_start/pricing/) |
| kimi-k3 | 1M上下文、视觉与视频输入；官方面向长程编程和知识工作 | 大材料综合、跨文件分析；长窗口不等于检索准确率保证 | [模型列表](https://platform.kimi.com/docs/models)、[输入能力](https://platform.kimi.com/docs/get-api-key) |
| kimi-k2.7-code | 编码定位；256K上下文；有独立高速型号 | 编程实现/修订，按具体型号测速度 | [Kimi](https://platform.kimi.com/docs/models) |
| claude-haiku-5-5 | 官方面向高吞吐、低延迟分类/抽取/子任务；1M上下文 | 抽取、分类、小型子任务 | [Haiku](https://platform.claude.com/docs/en/models/haiku-5-5/overview) |
| claude-sonnet-5-5 | 官方强调速度与智能平衡，支持文本/图片/工具 | 编码、阶段审查候选；需验证本地质量 | [模型概览](https://platform.claude.com/docs/en/models/overview) |
| gemini-3.8-flash | 官方视频指南支持静态与agentic视频处理 | 音视频理解；不能把理解能力当作视频生成能力 | [视频理解](https://ai.google.dev/gemini-api/docs/video-understanding) |
| qwen3-coder-flash | 官方编码专用模型，代码生成/补全/工具；2026-10-15页面同时建议考虑新通用模型 | 编码候选，不能标为最新通义模型 | [Alibaba Cloud](https://www.alibabacloud.com/help/en/model-studio/qwen-coder) |
| MiniMax-M3 | 官方定位编码/Agent/原生多模态；最大1M，最低保证512K上下文 | 长程编码、多材料/视频分析；按实际通道上下文限制过滤 | [MiniMax](https://www.minimax.io/models/text/m3) |

关于“最新DeepSeek前端和视频很强”：前端、图片理解、原生视频输入、视频生成应分成四项。当前核实的DeepSeek Vision接口明确支持图片；没有据此把原生视频输入/生成登记为已验证能力。较早发布日志的前端优化声明也不能当成最新版本跨供应商第一名。

## 独立评测与社区说法

[Arena Coding](https://arena.ai/leaderboard/code)区分WebDev和Image-to-WebDev，适合寻找前端任务的外部线索。本次抓取没有取得可复核的具体排名快照，因此未硬编码胜负。

[Artificial Analysis](https://artificialanalysis.ai/leaderboards/models)同时展示智能、每任务费用、速度与上下文，并区分同模型的effort和fallback设置。这说明模型名、参数与执行框架必须一起记录；综合榜分数不能直接当作前端、中文写作或本项目交付成功率。本次不复制其综合分数作为本地路由分数。

社区经验可登记为`community_prior`假设，附链接、日期和适用任务；无来源的“约定俗成”只保留为待测假设。更新优先级：当前通道可用性和硬限制 → 本地重复验收证据 → 独立同类评测 → 官方定位 → 社区经验。样本少时必须显示样本数和不确定性。

## 价格与账户

能力种子不带价格。运行时从具体通道读真实配置；未知/零价格不等于免费。同一个模型在BigModel、Z.AI、OpenRouter、OpenCode或Command Go的费率、套餐、额度与权限不同。上一轮Command Go Haiku4.5返回套餐权限不足，该失败不能被官方型号存在或免费候选清单覆盖。

`data/routing.json`保存通道级覆盖：`channels.<provider>.availability`、`input_modalities`、`context_tokens`、`price_in/out`、`currency`；免费必须同时声明`free:true`和`price_source`。不得把资料中的参考价直接写为当前账户实际账单。没有模态适配声明时，当前文本执行器只能承担文本任务，即使底层模型支持视频。

当前成本策略是“满足Jev适配阈值的候选中，选估算费用较低者”；尚未建立足够本地成功率样本，因此不声称已学习到每种任务的最优模型或全局最优任务树。
