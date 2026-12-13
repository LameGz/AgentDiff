# 当前模型池：价格、能力与实验分工

核实日期：2026-10-19，Asia/Shanghai。运行配置13条通道，去掉执行器供应商前缀后为10个型号/免费别名（完整model字符串共13种）。API与CLI指向同一型号时，不当成两种智力。目录快照另有Command95、OpenCode45、OpenRouter469条；这些是目录数量，**不表示已全部加入池或账户全部可用**。

API配置4条、CLI执行器9条；按本次官方清单，9条配置有明确免费声明、4条为国内CNY付费，Jev决策通道另计。配置存在与当前可调用是两回事。

## 当前池的通道价格

全部为每百万Token。CNY与USD分别列示，不用国际站价冒充国内价。刊例估算不代表账户折扣后实扣。

| 型号/通道 | 币种 | 新输入 | 输出 | 缓存读 | 当前角色/限制 |
|---|---|---:|---:|---:|---|
| GLM-5.3 / BigModel国内 | CNY | 8 | 28 | 2 | API主脑/审查，CLI实现；两条配置 |
| GLM-5.3-Flash / BigModel国内 | CNY | 0.8 | 2.8 | 0.23 | API与CLI各一条；付费 |
| Beam / Command `reflection/beam:free` | USD | 0 | 0 | 0 | API/CLI各一条；活动及套餐入口限制 |
| North Mini Code / OpenRouter `cohere/north-mini-code:free` | USD | 0 | 0 | 未单列 | 当前配置为API；限流 |
| DeepSeek V4.1 Flash Free / OpenCode | USD | 0 | 0 | 0 | 限时免费CLI |
| GLM-5.3-Flash Free / OpenCode | USD | 0 | 0 | 0 | 限时免费CLI；与国内付费入口分开 |
| MiMo-V2.6-Flash Free / OpenCode | USD | 0 | 0 | 0 | 限时免费CLI |
| Nemotron3.5 Lightning Free / OpenCode | USD | 0 | 0 | 0 | 限时免费CLI |
| Nemotron3.5 Super VL Free / OpenCode | USD | 0 | 0 | 0 | 限时免费CLI；现有适配器仅传文本 |
| LongCat2.5 Preview Free / OpenCode | USD | 0 | 0 | 0 | 限时免费CLI |
| Jev1.13 Free / OpenCode（决策通道） | USD | 0 | 0 | 不适用 | 不计入13个生成通道；只判断 |

来源：[BigModel国内价](https://docs.bigmodel.cn/cn/guide/start/pricing)、[OpenCode价格/免费清单](https://opencode.ai/v2/docs/console/models/)、[Command Beam](https://commandcode.ai/models/beam-free)、[OpenRouter North](https://openrouter.ai/cohere/north-mini-code:free)。缓存存储在BigModel当前限时免费；免费通道不代表无限额度或永久免费。

## Haiku：可候选，但先核实权限

| Command型号 | 输入条件 | USD输入/M | USD输出/M | USD缓存读/M |
|---|---|---:|---:|---:|
| Haiku5.5 | ≤100K输入 | 0.10 | 0.50 | 0.01 |
| Haiku5.5 | >100K输入 | 0.50 | 2.50 | 0.05 |
| Haiku4.5 | 200K窗口 | 1.00 | 5.00 | 0.10 |

来源：[5.5分段价](https://commandcode.ai/models/claude-haiku-5-5)、[4.5价格与套餐](https://commandcode.ai/models/claude-haiku-4-5)。缓存写、工具及套餐折扣需另外核对，不能跨渠道套用。5.5页面标GOAT及以上、4.5标Pro及以上；现有4.5曾真实返回MODEL_NOT_IN_PLAN。目录取得不等于权限通过，不能擅自开通/升级套餐。Haiku不在当前13条活动配置中，本轮不消费USD付费通道。

OpenRouter同名模型价可能是多个供应商报价的聚合起点，且有时段/上下文阶梯。正式使用应固定具体endpoint与回退策略，并核对响应cost，不能把模型目录最低价当每个请求的实扣价。[模型目录](https://openrouter.ai/api/v1/models) · [GLM5.3供应商报价](https://openrouter.ai/api/v1/models/z-ai/glm-5.3/endpoints)。

## 强项是待本地验收的先验

| 型号 | 一手资料支持的定位 | 适合先测什么 | 来源 |
|---|---|---|---|
| GLM5.3 | 复杂工程、长程Agent | 架构拆分、跨模块集成、审查 | [官方概览](https://docs.bigmodel.cn/cn/guide/start/model-overview) |
| GLM5.3Flash | 多模态、视觉编码、文档 | 有界编码、写作；截图适配后再测视觉 | [官方模型页](https://docs.bigmodel.cn/cn/guide/models/vlm/glm-5.3-flash) |
| DeepSeekV4.1Flash | 编码、工具；视觉文档支持图片 | 实现、修复；不登记为原生视频生成 | [官方Vision](https://api-docs.deepseek.com/guides/vision/) |
| Beam | 编码、推理、Agent任务 | 代码实现与修复；效率声明仍需本地测 | [Reflection发布](https://reflection.ai/blog/beam-is-available) |
| NorthMiniCode | 轻量Agent编码、终端工具 | 小型修复、抽取、代码子任务 | [型号页](https://openrouter.ai/cohere/north-mini-code:free) |
| MiMoV2.6Flash | 编码/工具；训练报告讨论工具重复 | 小包实现；记录是否工具空转 | [小米官方研究](https://mimo.xiaomi.com/blog/mimo-v2-6-tool-call-repetition) |
| Nemotron3.5Lightning | 高效推理、Agent、长上下文 | 分类、抽取、有界小任务 | [NVIDIA研究](https://research.nvidia.com/labs/nemotron/Nemotron-3.5-Super-and-Lightning/) |
| Nemotron3.5SuperVL | 多模态Agent与长上下文 | 文档理解；接口适配后做图像任务 | [NVIDIA发布](https://blogs.nvidia.com/blog/nemotron-3-5-super-vl/) |
| LongCat2.5Preview | 编码、原生工具、长上下文 | 材料综合、代码子任务 | [LongCat官网](https://longcat.ai/) |
| Haiku5.5 | 快速分类、抽取、并行子任务 | 结构化整理、轻审查，先核对套餐 | [官方模型说明](https://platform.claude.com/docs/en/models/haiku-5-5/overview) |

这些定位不构成跨供应商“最强”排名。免费渠道的量化、补丁与服务参数未全部披露，不能把原厂全部分数搬到免费别名。当前文本执行器不会因为底层型号支持图片/视频就自动获得输入适配能力。

## 计算与实验范围

`刊例费用 = (非缓存输入×输入价 + 缓存读×缓存价 + 输出含推理×输出价) / 1,000,000`，另外核对缓存写/存储和工具费用。API推理已含completion时不得再加；原生CLI按其独立字段合并。缺用量不是零费用。

本轮只用国内CNY付费和明确免费的通道；按¥10已知刊例累计软停止。路由模块的USD字段在实验副本中使用固定除数7做内部比较；这不是实时汇率，最终计量直接用CNY价。原工作台配置不因此变更。实验设计与结果见配套先导报告。

单价示例（非整轮项目报价）：10万新输入+1万输出、无缓存时，GLM5.3为¥1.08，Flash为¥0.108。Agent工具循环会产生多次请求，不能据此给一个项目固定报价。
