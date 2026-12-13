# 模型定价档案（官方价 2026-10-07 抓取；第三方增补见 15–16 节）

> 规则：1–14 节只用官方来源（官网 pricing 页 / 官方文档 / 官方 changelog），不用第三方比价站。
> 每条数据附来源 URL 与置信度。官方价抓取日期统一为 **2026-10-07**。
> 币种按官网原文记录（CNY = 元/百万 token；USD = $/1M tokens）。人民币价如需美元参考，可按 1 USD ≈ 7.2 CNY 粗换（估计值，非官方）。
> **增补记录：第 15 节 AIHOT 榜单价（第三方，2026-10-19）；第 16 节 Command Go 补缺参考（用户提供，2026-10-20）。**
> **例外：第 15–16 节是第三方 / 用户提供数据，单独标注，不混入官方价；与官方价冲突时以官方价为准。**

---

## 1. 智谱 BigModel / Z.AI

- 国内站 `open.bigmodel.cn/pricing` 为 JS 动态页，静态抓取为空；同公司国际官方站 `docs.z.ai` 的 Pricing 页（官方文档，标价 USD）可完整抓取，下方以此为准。
- **来源**: https://docs.z.ai/guides/overview/pricing （抓取 2026-10-07）
- **置信度**: 官方一手

### 通用按量价（USD / 1M tokens，输入 / 缓存输入 / 输出）

| 模型 | 输入 | 缓存输入 | 输出 |
|---|---|---|---|
| GLM-5.3 | $1.40 | $0.26 | $4.40 |
| GLM-5.3-Flash | $0.15 | $0.03 | $0.50 |
| GLM-5.3-FlashX | $0.37 | $0.075 | $1.25 |
| GLM-4.7 | $0.60 | $0.11 | $2.20 |
| GLM-4.7-FlashX | $0.07 | $0.01 | $0.40 |
| GLM-4.7-Flash | 免费 | 免费 | 免费 |
| GLM-4.6 | $0.60 | $0.11 | $2.20 |
| GLM-4.5 | $0.60 | $0.11 | $2.20 |
| GLM-4.5-Air | $0.20 | $0.03 | $1.10 |
| GLM-4.5-AirX | $1.10 | $0.22 | $4.50 |
| GLM-4.5-Flash | 免费 | 免费 | 免费 |
| GLM-4.6V（视觉） | $0.30 | $0.05 | $0.90 |

（其他：GLM-5.2/5.1 同 5.3 价；GLM-5 $1.00/$0.20/$3.20；GLM-4.5-X $2.20/$0.45/$8.90；缓存存储限时免费；Web Search $0.01/次）

### GLM Coding Plan（编码套餐，订阅制，不是按量）

- **来源**: https://docs.z.ai/devpack/overview 、 https://docs.z.ai/devpack/notice/usage-revision.md （抓取 2026-10-07）
- **置信度**: 官方一手
- 2026-07-30 起新售套餐改为 **credits 积分制**（旧 Legacy Plan 停售但可续费）。官方表述 "Starting at just **18 USD per month**"（Lite 起步价）；Pro/Max 具体价在 https://z.ai/subscribe （JS 动态页，静态抓取不可得，置信度：官方文档快照仅确认起步价）。
- 额度（5 小时 credits / 每周 credits）：
  | 套餐 | 5 小时 | 每周 |
  |---|---|---|
  | Lite | 2,000 | 10,000 |
  | Pro | 12,000 | 60,000 |
  | Max | 28,000 | 140,000 |
- 扣费公式：credits = (输入×倍率 + 缓存输入×倍率 + 输出×倍率)/10,000；GLM-5.3 倍率 6.9/1.7/24，GLM-5.3-Flash 2.3/0.56/8；高峰（周一至周五 14:00–18:00 UTC+8）按标准计，低谷 5 折。
- 套餐包含模型：GLM-5.3、GLM-5.3-Flash（GLM-4.7 请求自动路由到 5.3-Flash）。
- **编码套餐 vs 按量的区别**：套餐是包月订阅 + 信用额度（5h/周双限），额度内不限 token 数，折算下来官方自述约为月费 15–30 倍的按量价值；按量 API 则按上表逐 token 计费、无额度概念。

**一句话擅长**：GLM-5.3 是开源系旗舰，官方定位 coding/agentic 工具调用（Claude Code 等编码代理首选之一）；GLM-5.3-Flash 适合高频低价 agent 打杂。

---

## 2. Kimi（Moonshot）

- **来源**: https://platform.kimi.com/docs/pricing （platform.moonshot.cn 301 跳转至此；抓取 2026-10-07）
- **置信度**: 官方一手（CNY 价）

### K2/K3 通用按量价（CNY 元/百万 token）

| 模型 | 输入(缓存命中) | 输入(缓存未命中) | 输出 | 备注 |
|---|---|---|---|---|
| kimi-k3 | ¥2.00 | ¥20.00 | ¥100.00 | 1M 上下文；缓存写 ¥20(5min)/¥40(1h) |
| kimi-k2.7-code | ¥1.30 | ¥6.50 | ¥27.00 | 256K 上下文 |
| kimi-k2.7-code-highspeed | ¥2.60 | ¥13.00 | ¥54.00 | 高速档 |
| kimi-k2.6 | ¥1.10 | ¥6.50 | ¥27.00 | 256K 上下文 |

### kimi-for-coding（Kimi Code Plan）套餐价

- 官网入口 https://www.kimi.com/coding 为客户端渲染应用，套餐档位数据由登录后 API 下发，**静态抓取与文档站内均不含具体档位价格**；页面仅确认 "Kimi Code Plan 及更高档位套餐可使用 K3 模型"、一次订阅覆盖桌面/CLI/IDE。
- **结论**：套餐具体档位价 **未查到官方公开静态价（需登录 kimi.com/coding 查看）**。
- **置信度**: 官方页面存在但数字不可抓取（如实记录）。

**一句话擅长**：kimi-k3 官方定位 1M 超长上下文旗舰（长文档/长代码库通读）；k2.7-code 系列定位编码 agent。

---

## 3. DeepSeek

- **来源**: https://api-docs.deepseek.com/quick_start/pricing （抓取 2026-10-07）
- **置信度**: 官方一手

### 当前在售价（USD / 1M tokens，分高峰/低谷，低谷为高峰 5 折）

| 模型 | 输入(缓存命中) | 输入(缓存未命中) | 输出 |
|---|---|---|---|
| deepseek-flash（DeepSeek-V4.1-Flash） | $0.006（峰）/ $0.003（谷） | $0.30 / $0.15 | $1.20 / $0.60 |
| deepseek-v4-pro（V4-Pro-0813） | $0.044 / $0.022 | $1.32 / $0.66 | $3.96 / $1.98 |

- 高峰时段：UTC 周一至周五 01:00–04:00 与 06:00–10:00（官方原文）。
- 旧名 deepseek-v4-flash / deepseek-v4-flash-vision-exp 仍映射到 Flash 模型。
- 缓存命中价即上表"缓存命中"列，仅为未命中的 ~2%。

**一句话擅长**：官方定位极致性价比的通用+推理模型，Flash 适合大批量低成本任务，v4-pro 对标一线旗舰的推理/编码。

---

## 4. 中转站 688.qzz.io

- 首页仅渲染 "New API" 标题；`/api/pricing` 返回 `{"message":"Unauthorized, not logged in and no access token provided"}`，无任何公开定价页。
- 所询模型（gpt-6.1-sol、gpt-5.6-terra、gpt-5.6-luna、gpt-6-astra）对应的上游官方价见第 9 节 OpenAI 表（该站即转发这些模型）。
- **结论**：**中转站内部价，官方渠道无公开定价（需登录站内查看分组倍率）**。
- **置信度**: 实测（2026-10-07 curl 验证）。

---

## 5. OpenRouter（免费档限制）

- **来源**: https://openrouter.ai/docs/faq （抓取 2026-10-07）
- **置信度**: 官方一手

免费模型（`:free` 变体）限制：
- 未充值账户：**50 次免费模型请求/天**（官方注明 "low rate limits (50 requests per day total)"）。
- 已购买 ≥10 credits：**1000 次/天**。
- 官方提醒免费模型 "usually not suitable for production use"；目录端点 `/api/v1/models` 自带真价，无需单独存档。

**一句话擅长**：一个 key 路由全网模型 + `:free` 白嫖档，适合 agent 的兜底/实验路由。

---

## 6. StepFun（阶跃星辰）

- **来源**: https://platform.stepfun.com/docs/zh/guides/pricing/details.md （抓取 2026-10-07）
- **置信度**: 官方一手（CNY 价）

### 文本/多模态（CNY 元/百万 token，输入 / 缓存命中 / 输出）

| 模型 | 输入 | 缓存命中 | 输出 |
|---|---|---|---|
| step-5-preview（多模态推理旗舰） | ¥7.00 | ¥0.35 | ¥20.00 |
| step-3.7-flash（多模态推理） | ¥1.35 | ¥0.27 | ¥8.10 |
| step-3.5-flash / step-3.5-flash-2603 | ¥0.70 | ¥0.14 | ¥2.10 |
| step-1o-turbo-vision | ¥2.50 | ¥0.50 | ¥8.00 |

- 推理过程 token 与最终回复均按输出价计费。
- 音频模型（stepaudio-2.5-chat ¥10/¥2/¥25 等）与图像按张计费（step-2x-large ¥0.1/张），从略。
- 无 USD 标价。

**一句话擅长**：官方定位多模态推理 + 实时语音（step-audio 系列是国内第一梯队 realtime audio），step-3.5-flash 便宜适合批量。

---

## 7. MiniMax

- **来源**: https://platform.minimax.cn/docs/guides/pricing-paygo （platform.minimaxi.com 302 跳转至此；抓取 2026-10-07）
- **置信度**: 官方一手（CNY 价）

### 当前在售（CNY 元/百万 token）

| 模型 | 输入 | 输出 | 缓存读 | 备注 |
|---|---|---|---|---|
| MiniMax-M3（≤512k 输入） | ¥2.10 | ¥8.40 | ¥0.42 | "永久五折"后价 |
| MiniMax-M3（>512k 输入） | ¥4.20 | ¥16.80 | ¥0.84 | 长输入档 |
| MiniMax-M3 Priority 档 | 标准价×1.5 | ×1.5 | ×1.5 | `service_tier=priority` |
| MiniMax-M2.7 | ¥2.10 | ¥8.40 | ¥0.42 | 缓存写 ¥2.625 |
| MiniMax-M2.7-highspeed | ¥4.20 | ¥16.80 | ¥0.42 | 高速档 |

**一句话擅长**：官方定位超长上下文 agent/编码模型（M 系列 1M 级上下文），性价比向。

---

## 8. 豆包 / 火山引擎（Volcengine Ark）

- **来源**: https://docs.volcengine.com/docs/82379/1544106 （"模型价格" 官方文档，经官方内容 API `docs.volcengine.com/api/doc/getDocDetail?DocumentID=1544106` 抓取，2026-10-07；页面为 JS 渲染，WebFetch 抓不到，用官方 API 取到全文）
- **置信度**: 官方一手（CNY 价）

### 在线推理（常规）（CNY 元/百万 token，输入 / 缓存命中 / 输出；缓存存储另计 ¥0.017/百万token/小时）

| 模型 | 输入 | 缓存命中 | 输出 |
|---|---|---|---|
| doubao-seed-2.1-pro（≤1024K 输入） | ¥6.00 | ¥1.20 | ¥30.00 |
| doubao-seed-2.1-turbo（≤256K） | ¥3.00 | ¥0.60 | ¥15.00 |
| doubao-seed-2.1-lite（≤1024K） | ¥0.80 | ¥0.16 | ¥2.70 |
| doubao-seed-2.0-pro（≤32K / 32-128K / 128-256K） | ¥3.2 / 4.8 / 9.6 | ¥0.64 / 0.96 / 1.92 | ¥16 / 24 / 48 |
| doubao-seed-2.0-lite（分段同上） | ¥0.6 / 0.9 / 1.8 | ¥0.12 / 0.18 / 0.36 | ¥3.6 / 5.4 / 10.8 |
| doubao-seed-2.0-mini（分段同上） | ¥0.2 / 0.4 / 0.8 | ¥0.04 / 0.08 / 0.16 | ¥2.0 / 4.0 / 8.0 |

- 另有 低延迟（2×价）、低优/批量（5 折价）档；Ark 上也托管 glm-5.3-flash（¥0.8/¥0.23/¥2.8）、deepseek-v4-pro 正式版（¥9/¥0.30/¥27）、deepseek-v4-flash 正式版（¥3/¥0.10/¥9）。
- **Coding Plan 个人版**（订阅）：Lite ¥40/月、Pro ¥200/月（同页官方价）；Agent Plan：Small ¥40 / Medium ¥200 / Large ¥500 / Max ¥1000 每月。

**一句话擅长**：官方定位全栈多模态（文本 seed + 视频 seedance + 生图 seedream），doubao-seed-2.1-pro 是旗舰推理/编码，lite/mini 极便宜适合海量在线业务。

---

## 9. OpenAI

- **来源**: https://developers.openai.com/api/docs/pricing （platform.openai.com/docs/pricing 301 跳转至此；openai.com/api/pricing 返回 403；抓取 2026-10-07）
- **置信度**: 官方一手（USD）

### Standard 档、短上下文（≤272K 输入）（USD / 1M tokens，输入 / 缓存输入 / 输出）

| 模型 | 输入 | 缓存输入 | 输出 |
|---|---|---|---|
| gpt-6-astra | $10.00 | $1.00 | $50.00 |
| gpt-6.1-sol | $2.00 | $0.10 | $10.00 |
| gpt-6-sol | $2.00 | $0.20 | $10.00 |
| gpt-6-luna | $0.10 | $0.01 | $0.50 |
| gpt-5.6-sol（促销价，至少到 2026-11-21） | $4.00 | $0.40 | $20.00 |
| gpt-5.6-terra | $2.00 | $0.20 | $12.00 |
| gpt-5.6-luna | $0.20 | $0.02 | $1.20 |
| gpt-5.5 | $5.00 | $0.50 | $30.00 |
| gpt-5.5-pro | $30.00 | — | $180.00 |
| gpt-5.4 | $2.50 | $0.25 | $15.00 |
| gpt-5.4-mini | $0.75 | $0.075 | $4.50 |
| gpt-5.4-nano | $0.20 | $0.02 | $1.25 |
| gpt-5.2 | $1.75 | $0.175 | $14.00 |
| gpt-5.1 / gpt-5 | $1.25 | $0.125 | $10.00 |
| gpt-5-mini | $0.25 | $0.025 | $2.00 |
| gpt-5-nano | $0.05 | $0.005 | $0.40 |

- 长上下文（>272K 输入）约 1.5–2×（例 gpt-5.5 长上下文 $10/$45）；Batch/Flex ≈5 折；Fast 档 2×；gpt-6-astra 另有 Ultrafast 档 $60/$6/$300。
- 2026-07-30 起 "Priority" 改名 "Fast"。

**一句话擅长**：gpt-5.6-sol/gpt-6.1-sol 是旗舰编码与 agent 通用主力；terra/luna 系是官方梯度里的中量/轻量低价档，适合分层派活。

---

## 10. Anthropic

- **来源**: https://claude.com/pricing （anthropic.com/pricing 301 跳转至此；抓取 2026-10-07）
- **置信度**: 官方一手（USD）

### API 价（USD / 1M tokens，缓存为 5 分钟 TTL）

| 模型 | 输入 | 输出 | 缓存写 | 缓存读 |
|---|---|---|---|---|
| Fable 5.1 | $10 | $50 | $12.50 | $0.25 |
| Opus 5.5 | $4 | $20 | $5.00 | $0.20 |
| Sonnet 5.5 | $2 | $10 | $2.50 | $0.20 |
| Haiku 4.5 | $1 | $5 | $1.25 | $0.10 |
| （旧）Opus 5 / 4.8–4.5 | $5 | $25 | $6.25 | $0.50 |
| （旧）Sonnet 5 / 4.6–4.5 | $2–3 | $10–15 | $2.50–3.75 | $0.20–0.30 |

- Batch 5 折；US-only 推理 1.1×；Opus 5.5 fast mode 2×。

**一句话擅长**：官方原话 Opus 5.5 是 "daily driver for agentic coding and enterprise work"——编码 agent 标杆；Sonnet 5.5 性价比主力，Haiku 4.5 轻量高频。

---

## 11. xAI（Grok）

- **来源**: https://docs.x.ai/docs/models （抓取 2026-10-07）
- **置信度**: 官方一手（USD）

### USD / 1M tokens（<200K 输入 / ≥200K 输入 两档）

| 模型 | 输入 | 缓存输入 | 输出 |
|---|---|---|---|
| grok-4.7 / grok-4.6（<200K） | $2.00 | $0.50 | $6.00 |
| grok-4.7 / grok-4.6（≥200K） | $4.00 | $1.00 | $12.00 |
| grok-4.5（<200K / ≥200K） | $2.00 / $4.00 | $0.30 / $0.60 | $6.00 / $12.00 |
| grok-4.3 及 grok-4.20-*（<200K / ≥200K） | $1.25 / $2.50 | $0.20 / $0.40 | $2.50 / $5.00 |
| grok-build-0.1（<200K / ≥200K） | $1.00 / $2.00 | $0.20 / $0.40 | $2.00 / $4.00 |

（≥200K 档在 prompt 达到 200K tokens 时对整单生效。）

**一句话擅长**：官方定位实时信息（X 数据）+ 长上下文推理；grok-4.7 旗舰，grok-build 是编码专用便宜档。

---

## 12. Google Gemini

- **来源**: https://ai.google.dev/gemini-api/docs/pricing （抓取 2026-10-07）
- **置信度**: 官方一手（USD，付费档 Standard）

### USD / 1M tokens（输入 / 输出 / 缓存输入）

| 模型 | 输入 | 输出 | 缓存 |
|---|---|---|---|
| Gemini 3.8 Flash（2027-01-01 起涨价） | $0.75 → $1.50 | $3.75 → $7.50 | $0.075 → $0.15 |
| Gemini 3.7 / 3.6 Flash | $0.75 → $1.50 | $3.75 → $7.50 | $0.075 → $0.15 |
| Gemini 3.5 Flash | $1.50 | $9.00 | $0.15 |
| Gemini 3.5 Flash-Lite | $0.30 | $2.50 | $0.03 |
| Gemini 3.1 Pro Preview | $2.00 | $12.00 | $0.20 |
| Gemini 3.1 Flash-Lite | $0.25 | $1.50 | $0.025 |
| Gemini 3 Flash Preview | $0.50 | $3.00 | $0.05 |
| （旧）2.5 Pro | $1.25 | $10.00 | $0.125 |
| （旧）2.5 Flash | $0.30 | $2.50 | $0.03 |
| （旧）2.5 Flash-Lite | $0.10 | $0.40 | $0.01 |

- Batch/Flex 5 折；Priority 1.8×；多数模型有免费档（free of charge，有速率限制）。

**一句话擅长**：官方定位多模态 + 超长上下文全家桶；3.8/3.7 Flash 是当下主推性价比主力，Flash-Lite 适合海量轻任务。

---

## 13. NVIDIA NIM（build.nvidia.com）

- **来源**: https://www.nvidia.com/en-us/ai-data-science/products/nim-microservices/ 、 https://build.nvidia.com/models 、 https://docs.api.nvidia.com/nim/reference/ （抓取 2026-10-07）
- **结论**：**未查到官方公开的 per-token 托管价**。官方口径：hosted API（API Catalog / build.nvidia.com）供 "development and testing 免费使用 / unlimited prototyping"，生产使用需 NVIDIA AI Enterprise 许可（联系销售询价）；模型目录页与 API 参考均无价格表。
- **置信度**: 官方一手（确认"无公开按量价"这一事实）。

**一句话擅长**：官方定位开源模型（llama/deepseek/qwen 等）的优化托管推理与私有化部署原型验证，不适合直接当按量生产 API 用。

---

## 14. Nous（Nous Research / Nous Portal）

- **来源**: https://portal.nousresearch.com （抓取 2026-10-07）；主站 https://nousresearch.com 无价格表
- **置信度**: 官方一手

Nous Portal 是订阅额度制网关（非自有模型单独 token 定价）：
- 订阅：Free $0（仅免费模型）；Plus $20/月（含 $22 额度）；Super $100/月（$110 额度）；Ultra $200/月（$220 额度）；可加 $10–$200 top-up。
- 300+ 代理模型按 token 从额度扣费（例：Claude Sonnet 4.5 $3/$15、GPT-5.2 $1.75/$14、DeepSeek V3.2 $0.21/$0.31）；部分模型 $0（如 Solar Mini 4、LongCat 2.0）。
- Hermes 为可下载 agent/模型，**官方无独立 per-token 公开价**（消耗共享额度）。

**一句话擅长**：Hermes 系开放模型 + 一个订阅吃多家模型的聚合门户，适合开源模型评测与轻量聚合调用。

---

## 15. AIHOT 榜单价（第三方聚合，2026-10-19 增补）

> **来源**：https://aihot.news/leaderboard 及模型详情页（2026-10-19 抓取；页面标注数据更新 10/20 09:12）。
> **置信度**：第三方聚合（非官方）。AIHOT 从厂商站点汇总价格，按 2026-10-19 汇率折成 CNY；与上文官方价可能因汇率、地区站点、促销不同而有差异。**账单价 / 合同价仍以厂商官方为准。**
> **价格单位**：CNY / 1M tokens；缓存列为命中价；不含缓存写入 / 存储、Batch / Fast、订阅套餐与税费。“未核实”表示 AIHOT 未从厂商页确认，**不等于免费**。

### 综合榜（30 个模型）

| # | 模型 | 厂商 | 缓存 ¥ | 输入 ¥ | 输出 ¥ | 分数（覆盖） |
|---|---|---|---|---|---|---|
| 01 | Claude Opus 5.5 | Anthropic | 1.34 | 26.72 | 133.61 | 73.8 (96%) |
| 02 | Gemini 4 Argon | Google | 1.34 | 26.72 | 133.61 | 73.0 (82%) |
| 03 | Claude Fable 5.1 | Anthropic | 1.67 | 66.81 | 334.03 | 72.2 (100%) |
| 04 | Claude Sonnet 5.5 | Anthropic | 1.34 | 13.36 | 66.81 | 71.3 (100%) |
| 05 | GPT-6 Astra | OpenAI | 6.68 | 66.81 | 334.03 | 71.1 (100%) |
| 06 | Muse Wonder Full | Meta | 未核实 | 未核实 | 未核实 | 70.3 (61%) |
| 07 | Claude Fable 5 | Anthropic | 6.68 | 66.81 | 334.03 | 69.9 (89%) |
| 08 | GPT-6.1 Sol | OpenAI | 0.67 | 13.36 | 66.81 | 68.8 (100%) |
| 09 | Claude Opus 5 | Anthropic | 3.34 | 33.40 | 167.02 | 68.8 (100%) |
| 10 | Muse Wonder | Meta | 未核实 | 未核实 | 未核实 | 67.9 (86%) |
| 11 | GPT-5.6 Sol | OpenAI | 2.67 | 26.72 | 133.61 | 65.9 (93%) |
| 12 | GPT-6 Sol | OpenAI | 1.34 | 13.36 | 66.81 | 65.6 (100%) |
| 13 | Muse Spark 1.3 | Meta | 1.00 | 8.35 | 28.39 | 65.4 (93%) |
| 14 | Gemini 3.8 Flash | Google | 0.50 | 5.01 | 25.05 | 64.6 (96%) |
| 15 | DeepSeek V4.1 Flash 1017 | DeepSeek | 0.02 | 1.00 | 4.00 | 63.8 (43%) |
| 16 | Claude Opus 4.8 | Anthropic | 3.34 | 33.40 | 167.02 | 63.1 (89%) |
| 17 | Kimi K3 | Moonshot AI | 2.00 | 20.00 | 100.00 | 63.1 (93%) |
| 18 | Gemini 3.7 Flash | Google | 0.50 | 5.01 | 25.05 | 62.9 (93%) |
| 19 | GPT-5.5 | OpenAI | 3.34 | 33.40 | 200.43 | 62.7 (86%) |
| 20 | GLM-5.3 | Z.ai | 1.74 | 9.35 | 29.40 | 62.6 (100%) |
| 21 | MiMo-V2.6-Pro | Xiaomi | 0.025 | 3.00 | 6.00 | 62.6 (71%) |
| 22 | Claude Opus 4.7 | Anthropic | 3.34 | 33.40 | 167.02 | 62.5 (64%) |
| 23 | GPT-5.6 Terra | OpenAI | 1.34 | 13.36 | 80.17 | 61.9 (96%) |
| 24 | Claude Haiku 5.5 | Anthropic | 未核实 | 未核实 | 未核实 | 61.6 (96%) |
| 25 | Grok 4.7 | xAI | 3.34 | 13.36 | 40.08 | 61.6 (96%) |
| 26 | Grok 4.6 | xAI | 3.34 | 13.36 | 40.08 | 61.3 (100%) |
| 27 | Muse Spark 1.2 | Meta | 1.00 | 8.35 | 28.39 | 60.8 (86%) |
| 28 | Step 5 Preview | StepFun | 未核实 | 未核实 | 未核实 | 60.5 (57%) |
| 29 | DeepSeek V4.1 Flash | DeepSeek | 0.04 | 2.00 | 8.02 | 60.3 (100%) |
| 30 | Claude Sonnet 5 | Anthropic | 1.34 | 13.36 | 66.81 | 59.1 (93%) |

**价格口径备注：**

- **DeepSeek V4.1 Flash 1017** 显示的是低谷价；北京时间工作日高峰时段，输入、输出与缓存命中价均翻倍。
- AIHOT 的 CNY 折算率约为 **6.68 CNY/USD**（例如 Claude Opus 5.5 的 $4/$20 → ¥26.72/¥133.61），与上文“1 USD ≈ 7.2 CNY”的粗换不同；**不要跨来源直接比较 CNY 数字**。
- **Step 5 Preview** 在 AIHOT 标为“未核实”，但上文第 6 节有官方 CNY 价（¥7 / ¥20）；以官方价为准。
- 榜单分数**不是正确率**：50 分 = 参照模型平均，约 15 分 ≈ 1 个标准差；相差不足 1 分接近并列；价格不影响排名。

### 暂不排名（评测覆盖不足）

| 模型 | 评测数 | 分数 | 原因 |
|---|---:|---:|---|
| Qwen3.8 Max 0902 | 15 | 61.2 | 编程评测少于 3 类 |
| ember-1 | 8 | 61.1 | 只有一家评测机构的结果 |
| GPT-5.4 | 7 | 60.6 | 编程评测少于 3 类 |
| Claude Opus 4.6 | 13 | 59.1 | 编程评测少于 3 类 |

### AIHOT 能说明什么、不能说明什么

- **有**：综合分、四类分（编程 40% / 科研 20% / 专业办公 20% / 知识问答 15% / 真人盲选 5%）、逐项 benchmark 原始值与折算分、评测覆盖比例、上下文窗口（模型详情页）、API 价格与厂商价格链接。
- **没有**：自然语言的能力 / 功能描述。详情页只有指标、分数和评测说明，没有“擅长什么 / 适合什么场景”的文字档案；写作、视觉、多语言等目前只作参考，不计入排名。
- **因此**：需要“这个模型擅长什么”的文字判断，继续看 [strengths-2026-10.md](./strengths-2026-10.md)（官方 / 社区信源）；AIHOT 适合做横向分数、上下文与价格参照，不适合当功能说明书。

## 16. Command Go 参考价（补缺，2026-10-20）

> **来源**：用户提供的 Command Go 价目表（未提供 URL；2026-10-20 录入）。
> **置信度**：用户提供，未逐项核对厂商官方页。价格 USD / 1M tokens；“Free”=$0；“未评分”=原表 not yet scored；“—”=原表未给。
> **范围**：只列 1–15 节没有覆盖的型号 / 变体；已有明确官方价或 AIHOT 价的型号不重复。AIHOT 标“未核实”或只有区间价的型号，在这里补参考价并注明。
> **智能列**：原表分数，量纲与 AIHOT 不同（例如 Claude Opus 5.5 在此为 57.6、AIHOT 为 73.8），不可直接比较。
> **脚注**：原表价格后的 `+1` / `+2` 未说明含义，已去掉；折扣型号按“现价（原价）”记录。

### 补缺型号

| 模型 | 上下文 | 智能 | $（输入 / 输出 / 缓存读 / 缓存写） | 备注 |
|---|---|---:|---|---|
| MiniMax M3.1 Flash（Free） | 1M | 未评分 | 0 / 0 / 0 / — | 免费档 |
| MiniMax M3.1 Flash | 1M | 未评分 | 0.15 / 0.60 / 0.015 / — | 付费档 |
| Beam 1.0 | 1M | 未评分 | 0 / 0 / 0 / — | 免费 |
| Muse Spark Open | 1M | 未评分 | 1.25 / 4.25 / 0.15 / — | — |
| Muse Wonder | 1M | 52.4 | 4.00 / 20.00 / 0.20 / — | AIHOT 价格未核实；此处为参考价 |
| Jev 1.14.0 / Jev | 32K | 未评分 | 0.042 / 0 / 0 / — | 决策模型；原表输出与缓存读为 $0 |
| Ling 3.1 Flash | 262K | 41.1 | 0.30 / 0.90 / 0.06 / — | — |
| Nemotron 3.5 Super VL | 262K | 未评分 | 0.20 / 0.50 / 0.04 / — | — |
| Nemotron 3 Ultra | 1M | 22.9 | 0.60 / 2.40 / 0.12 / — | — |
| Glyph Cluster | 256K | 未评分 | 0 / 0 / 0 / — | 免费 |
| Mistral Large 4 | 524K | 38.4 | 1.36 / 4.18 / 0.14 / — | — |
| Qwen 3.8 Max Prime | 1M | 未评分 | 4.00 / 12.00 / 0.50 / 5.00 | — |
| MiMo V2.6 Flash | 1M | 37.9 | 0.14 / 0.28 / 0.0028 / — | — |
| MiMo V2.6 Pro UltraSpeed | 1M | 未评分 | 4.35 / 8.70 / 0.036 / — | — |
| Qwen 3.8 Omni Flash | 1M | 未评分 | 0.15 / 0.47 / 0.016 / — | — |
| DeepSeek V4.1 Flash Fast (latest) | 1M | 未评分 | 0.16 / 0.58 / 0.016 / — | — |
| Qwen 3.8 Flash | 1M | 未评分 | 0.16 / 0.47 / 0.016 / — | — |
| DeepSeek V4 Flash Fast | 1M | 未评分 | 0.28 / 0.56 / 0.07 / — | — |
| DeepSeek V4 Flash Vision (exp) | 1M | 34.8 | 0.15 / 0.60 / 0.003 / — | — |
| Qwen 3.8 27B | 262K | 33.7 | 0.40 / 3.00 / 0.04 / — | — |
| Laguna S 2.1 | 256K | 未评分 | 0 / 0 / 0 / — | 免费 |
| Inkling Small | 1M | 27.8 | 0.50 / 1.20 / 0.10 / — | — |
| Inkling | 256K | 25.0 | 1.00 / 4.05 / 0.17 / — | — |
| Muse Spark 1.1 | 1M | 33.7 | 1.25 / 4.25 / 0.15 / — | — |
| Tencent Hy4 Preview | 1M | 未评分 | 0.834 / 2.501 / 0.042 / — | 原表小数保留 |
| Tencent Hy3 | 262K | 25.3 | 0.14 / 0.58 / 0.035 / — | — |
| LongCat 2.0 | 1M | 19.1 | 0.30 / 1.20 / 0.006 / — | — |
| GLM-5.2 Fast | 1M | 未评分 | 3.00 / 10.25 / 0.50 / — | — |
| Fugu Ultra | 1M | 未评分 | 5.00 / 30.00 / 0.50 / — | — |
| Kimi K2.5 | 256K | 23.5 | 0.60 / 3.00 / 0.10 / — | — |
| MiniMax M2.5 | 200K | 22.8 | 0.30 / 1.20 / 0.03 / — | — |
| Qwen 3.7 Max | 1M | 29.5 | 2.50 / 7.50 / 0.50 / 3.13 | — |
| Qwen 3.7 Plus | 1M | 25.2 | 0.40 / 1.60 / 0.08 / 0.50 | — |
| Qwen 3.7 Flash | 1M | 未评分 | 0.03 / 0.13 / 0.006 / 0.038 | 原表 +2 脚注 |
| Qwen 3.6 Max Preview | 200K | 28.4 | 1.30 / 7.80 / 0.26 / 1.63 | — |
| Qwen 3.6 Plus | 200K | 27.0 | 0.50 / 3.00 / 0.10 / — | — |
| Qwen 3.8 Max 0902 | 1M | 45.4 | 2.00 / 6.00 / 0.25 / — | AIHOT 暂不排名；此处补价 |
| Qwen 3.8 Max | 1M | 40.2 | 2.00 / 6.00 / 0.25 / 2.50 | — |
| Muse Spark 1.3 Contributor | 1M | 未评分 | 0.10 / 0.20 / 0.002 / — | — |
| Muse Spark 1.2 Contributor | 1M | 未评分 | 0.10 / 0.20 / 0.002 / — | — |
| Claude Haiku 5.5 | 1M | 43.4 | 0.10 / 0.50 / 0.01 / 0.125 | AIHOT 未核实；此处为参考价 |
| Claude Sonnet 4.6 | 1M | 30.1 | 3.00 / 15.00 / 0.30 / 3.75 | 上文只有旧版区间；此处为精确参考 |
| GPT-5.3 Codex | 400K | 32.5 | 2.00 / 8.00 / 0.50 / — | — |
| MiniMax M3（-50%） | 1M | 29.2 | 0.30 / 1.20 / 0.06 / — | 现价五折；原价 $0.60 / $2.40 / $0.12 |
| MiMo V2.5（-98%） | 1M | 25.2 | 0.14 / 0.28 / 0.0028 / — | 现价；原价 $0.80 / $4.00 / $0.16 |
| MiMo V2.5 Pro（-99%） | 1M | 26.0 | 0.435 / 0.87 / 0.0036 / — | 现价；原价 $2.00 / $6.00 / $0.40 |

### 两源差异（使用前先看）

| 模型 | 官方 / AIHOT | Command Go | 处理建议 |
|---|---|---|---|
| Gemini 4 Argon | AIHOT ¥26.72 / ¥133.61（≈$4 / $20） | $2 / $10 | 相差 2×；以 Google 官方页为准，未核实前不要用于成本核算 |
| Gemini 3.8 / 3.7 / 3.6 Flash | 官方当前 $0.75 / $3.75（2027-01-01 起 $1.50 / $7.50） | $1.50 / $7.50 | Command Go 显示的是涨价后价；今天按 $0.75 / $3.75 记账 |
| GPT-5.6 Sol | 官方促销 $4 / $20（至 2026-11-21） | $5 / $30 | 促销期内按官方价；促销结束后按 $5 / $30 |
| DeepSeek V4 Pro | 官方峰值 $1.32 / $3.96；低谷半价 | $0.66 / $1.98 | Command Go 是低谷价；按调用时段记账 |
| Step 5 Preview | 官方 ¥7 / ¥20（≈$0.97 / $2.78）；AIHOT 未核实 | $1 / $2.70 | 以官方 CNY 价为准 |
| MiMo V2.6 Pro | AIHOT ¥3 / ¥6（≈$0.45 / $0.90） | $0.435 / $0.87 | 接近；以厂商页为准 |
| Claude Haiku 5.5 | AIHOT 未核实 | $0.10 / $0.50 / $0.01 / $0.125 | 临时参考；接入前查 Anthropic 官方价 |

### 查询顺序

需要新模型时，先查 1–14 节官方价，再查 15 节 AIHOT 榜单价，最后查 16 节 Command Go 参考价。**不要用第 16 节覆盖官方价**；第 16 节只用于补缺和发现差异。

# 附：models.json 可用 JSON 块

> 价格为抓取日官网原文；`currency` 标明币种；`cached` = 缓存命中/缓存读输入价；`null` 表示官方未公布该项。
> CNY 条目如需 USD 可按 ÷7.2 粗换（估计）。
> 以下 JSON 仅含 1–14 节官方价；第 15–16 节第三方 / 用户提供数据未混入。

```json
{
  "models": [
    {"provider": "zhipu", "model": "glm-5.3", "input": 1.40, "output": 4.40, "cached": 0.26, "currency": "USD", "confidence": "official"},
    {"provider": "zhipu", "model": "glm-5.3-flash", "input": 0.15, "output": 0.50, "cached": 0.03, "currency": "USD", "confidence": "official"},
    {"provider": "zhipu", "model": "glm-4.7", "input": 0.60, "output": 2.20, "cached": 0.11, "currency": "USD", "confidence": "official"},
    {"provider": "zhipu", "model": "glm-4.6", "input": 0.60, "output": 2.20, "cached": 0.11, "currency": "USD", "confidence": "official"},
    {"provider": "zhipu", "model": "glm-4.5", "input": 0.60, "output": 2.20, "cached": 0.11, "currency": "USD", "confidence": "official"},
    {"provider": "zhipu", "model": "glm-4.5-air", "input": 0.20, "output": 1.10, "cached": 0.03, "currency": "USD", "confidence": "official"},
    {"provider": "zhipu", "model": "glm-4.5-flash", "input": 0, "output": 0, "cached": 0, "currency": "USD", "confidence": "official", "note": "free"},
    {"provider": "kimi", "model": "kimi-k3", "input": 20.00, "output": 100.00, "cached": 2.00, "currency": "CNY", "confidence": "official"},
    {"provider": "kimi", "model": "kimi-k2.7-code", "input": 6.50, "output": 27.00, "cached": 1.30, "currency": "CNY", "confidence": "official"},
    {"provider": "kimi", "model": "kimi-k2.7-code-highspeed", "input": 13.00, "output": 54.00, "cached": 2.60, "currency": "CNY", "confidence": "official"},
    {"provider": "kimi", "model": "kimi-k2.6", "input": 6.50, "output": 27.00, "cached": 1.10, "currency": "CNY", "confidence": "official"},
    {"provider": "deepseek", "model": "deepseek-flash", "input": 0.30, "output": 1.20, "cached": 0.006, "currency": "USD", "confidence": "official", "note": "peak; off-peak half"},
    {"provider": "deepseek", "model": "deepseek-v4-pro", "input": 1.32, "output": 3.96, "cached": 0.044, "currency": "USD", "confidence": "official", "note": "peak; off-peak half"},
    {"provider": "stepfun", "model": "step-5-preview", "input": 7.00, "output": 20.00, "cached": 0.35, "currency": "CNY", "confidence": "official"},
    {"provider": "stepfun", "model": "step-3.7-flash", "input": 1.35, "output": 8.10, "cached": 0.27, "currency": "CNY", "confidence": "official"},
    {"provider": "stepfun", "model": "step-3.5-flash", "input": 0.70, "output": 2.10, "cached": 0.14, "currency": "CNY", "confidence": "official"},
    {"provider": "minimax", "model": "minimax-m3", "input": 2.10, "output": 8.40, "cached": 0.42, "currency": "CNY", "confidence": "official", "note": "<=512k input"},
    {"provider": "minimax", "model": "minimax-m2.7", "input": 2.10, "output": 8.40, "cached": 0.42, "currency": "CNY", "confidence": "official"},
    {"provider": "minimax", "model": "minimax-m2.7-highspeed", "input": 4.20, "output": 16.80, "cached": 0.42, "currency": "CNY", "confidence": "official"},
    {"provider": "doubao", "model": "doubao-seed-2.1-pro", "input": 6.00, "output": 30.00, "cached": 1.20, "currency": "CNY", "confidence": "official"},
    {"provider": "doubao", "model": "doubao-seed-2.1-turbo", "input": 3.00, "output": 15.00, "cached": 0.60, "currency": "CNY", "confidence": "official"},
    {"provider": "doubao", "model": "doubao-seed-2.1-lite", "input": 0.80, "output": 2.70, "cached": 0.16, "currency": "CNY", "confidence": "official"},
    {"provider": "doubao", "model": "doubao-seed-2.0-pro", "input": 3.20, "output": 16.00, "cached": 0.64, "currency": "CNY", "confidence": "official", "note": "<=32k tier"},
    {"provider": "doubao", "model": "doubao-seed-2.0-lite", "input": 0.60, "output": 3.60, "cached": 0.12, "currency": "CNY", "confidence": "official", "note": "<=32k tier"},
    {"provider": "doubao", "model": "doubao-seed-2.0-mini", "input": 0.20, "output": 2.00, "cached": 0.04, "currency": "CNY", "confidence": "official", "note": "<=32k tier"},
    {"provider": "openai", "model": "gpt-6-astra", "input": 10.00, "output": 50.00, "cached": 1.00, "currency": "USD", "confidence": "official"},
    {"provider": "openai", "model": "gpt-6.1-sol", "input": 2.00, "output": 10.00, "cached": 0.10, "currency": "USD", "confidence": "official"},
    {"provider": "openai", "model": "gpt-5.6-sol", "input": 4.00, "output": 20.00, "cached": 0.40, "currency": "USD", "confidence": "official", "note": "promo thru 2026-11-21"},
    {"provider": "openai", "model": "gpt-5.6-terra", "input": 2.00, "output": 12.00, "cached": 0.20, "currency": "USD", "confidence": "official"},
    {"provider": "openai", "model": "gpt-5.6-luna", "input": 0.20, "output": 1.20, "cached": 0.02, "currency": "USD", "confidence": "official"},
    {"provider": "openai", "model": "gpt-5.5", "input": 5.00, "output": 30.00, "cached": 0.50, "currency": "USD", "confidence": "official"},
    {"provider": "openai", "model": "gpt-5", "input": 1.25, "output": 10.00, "cached": 0.125, "currency": "USD", "confidence": "official"},
    {"provider": "openai", "model": "gpt-5-mini", "input": 0.25, "output": 2.00, "cached": 0.025, "currency": "USD", "confidence": "official"},
    {"provider": "openai", "model": "gpt-5-nano", "input": 0.05, "output": 0.40, "cached": 0.005, "currency": "USD", "confidence": "official"},
    {"provider": "anthropic", "model": "claude-opus-5.5", "input": 4.00, "output": 20.00, "cached": 0.20, "cache_write": 5.00, "currency": "USD", "confidence": "official"},
    {"provider": "anthropic", "model": "claude-sonnet-5.5", "input": 2.00, "output": 10.00, "cached": 0.20, "cache_write": 2.50, "currency": "USD", "confidence": "official"},
    {"provider": "anthropic", "model": "claude-haiku-4.5", "input": 1.00, "output": 5.00, "cached": 0.10, "cache_write": 1.25, "currency": "USD", "confidence": "official"},
    {"provider": "xai", "model": "grok-4.7", "input": 2.00, "output": 6.00, "cached": 0.50, "currency": "USD", "confidence": "official", "note": "<200k tier"},
    {"provider": "xai", "model": "grok-4.3", "input": 1.25, "output": 2.50, "cached": 0.20, "currency": "USD", "confidence": "official", "note": "<200k tier"},
    {"provider": "google", "model": "gemini-3.8-flash", "input": 0.75, "output": 3.75, "cached": 0.075, "currency": "USD", "confidence": "official", "note": "rises to 1.50/7.50 on 2027-01-01"},
    {"provider": "google", "model": "gemini-3.1-pro-preview", "input": 2.00, "output": 12.00, "cached": 0.20, "currency": "USD", "confidence": "official"},
    {"provider": "google", "model": "gemini-3.5-flash-lite", "input": 0.30, "output": 2.50, "cached": 0.03, "currency": "USD", "confidence": "official"},
    {"provider": "google", "model": "gemini-2.5-pro", "input": 1.25, "output": 10.00, "cached": 0.125, "currency": "USD", "confidence": "official"},
    {"provider": "relay-688qzzio", "model": "gpt-6.1-sol", "input": null, "output": null, "cached": null, "currency": null, "confidence": "unavailable", "note": "中转站内部价, 官方渠道无公开定价; 上游官方价见 openai 条目"},
    {"provider": "relay-688qzzio", "model": "gpt-5.6-terra", "input": null, "output": null, "cached": null, "currency": null, "confidence": "unavailable"},
    {"provider": "relay-688qzzio", "model": "gpt-5.6-luna", "input": null, "output": null, "cached": null, "currency": null, "confidence": "unavailable"},
    {"provider": "relay-688qzzio", "model": "gpt-6-astra", "input": null, "output": null, "cached": null, "currency": null, "confidence": "unavailable"},
    {"provider": "nvidia-nim", "model": "(hosted open models)", "input": null, "output": null, "cached": null, "currency": null, "confidence": "unavailable", "note": "官方无公开 per-token 价; 开发测试免费, 生产走 AI Enterprise 询价"},
    {"provider": "nous", "model": "(portal gateway)", "input": null, "output": null, "cached": null, "currency": null, "confidence": "official-snapshot", "note": "订阅额度制 Plus $20/Super $100/Ultra $200 每月; Hermes 无独立 token 价"}
  ]
}
```
