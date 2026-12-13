# 模型擅长领域速查(2026-10)

> 方法: 每个模型用两类信源交叉——①官方定位(官网/官方文档) ②社区/评测反馈(HN Algolia 故事库、OpenRouter 官方上架描述、LMArena 等)。
> 置信度: `official` = 官方页面已抓取到明确描述; `community` = 主要来自社区讨论; `estimated` = 公开描述缺失、按已知信息推测。
> 注: Anthropic 官方文档在本环境被区域封锁, Claude 系以社区信源为主; LMArena(arena.ai) 与 r/LocalLLaMA 均返回 403, 未能纳入。

---

## 1. 智谱 GLM 系

### glm-5.3
- 擅长标签: 代码生成、Agentic 长程任务、复杂推理、网络安全/漏洞挖掘、长上下文(1M)
- 人话总结: 智谱旗舰, 终端/仓库级编程与 Agent 任务开源最强档
- 置信度: official
- 来源: https://docs.z.ai/guides/llm/glm-5.3 | https://hn.algolia.com/api/v1/search?query=GLM-5.3 (HN 1171 点帖 "Frontier coding with emergent cyber capabilities")

### glm-5.3-flash
- 擅长标签: 代码生成、极速推理(200 tok/s+)、低成本通用、本地部署(GGUF)
- 人话总结: 又快又便宜的 Flash, 社区实测可顶替 GPT 干日常编程
- 置信度: community (官方公告页 https://z.ai/blog/glm-5.3-flash 存在但抓取为空)
- 来源: https://wagtail.org/blog/one-month-on-glm-53-flash/ | https://artificialanalysis.ai/models/glm-5-3-flash | HN "GLM-5.3-Flash" 1132 点

### glm-4.7
- 擅长标签: 代码生成(SWE-bench 73.8)、工具调用(τ²-Bench 开源 SOTA)、推理、前端审美/PPT、深度搜索
- 人话总结: 上代旗舰, 主打"交付完整可运行工程"而非单点补全
- 置信度: official
- 来源: https://docs.z.ai/guides/llm/glm-4.7 (社区信源未单独检索, 声量已被 5.3 覆盖)

### glm-4.6
- 擅长标签: 代码生成、长上下文(200K)、Agentic、写作、搜索
- 人话总结: Claude Code/Cline 生态里的老牌高性价比编程模型
- 置信度: official
- 来源: https://docs.z.ai/guides/llm/glm-4.6

### glm-4.5
- 擅长标签: Agentic 工具调用、混合推理、代码生成、低成本(0.2$/M 输入)
- 人话总结: 355B MoE 老旗舰, 工具调用可靠性曾是开源第一
- 置信度: official
- 来源: https://docs.z.ai/guides/llm/glm-4.5

### glm-4.5-air
- 擅长标签: 低成本通用、混合推理、轻量部署(106B/12B 激活)
- 人话总结: 4.5 的瘦身版, 便宜够用还能打 Gemini 2.5 Flash
- 置信度: official
- 来源: https://docs.z.ai/guides/llm/glm-4.5

### cogview-4(出图)
- 擅长标签: 文生图、中文文字渲染、开源(Apache 2.0)
- 人话总结: 开源出图模型, 招牌是画面里写汉字
- 置信度: estimated (GitHub/HF 页面本环境超时, 按发布时公开信息)
- 来源: https://github.com/THUDM/CogView4 (未抓取成功)

### glm-4.6v(视觉)
- 擅长标签: 多模态理解、GUI/前端复刻(像素级)、视频理解(1 小时)、原生函数调用、文档/OCR
- 人话总结: 看图写前端 + 看视频做分析, 视觉到行动的桥
- 置信度: official
- 来源: https://docs.z.ai/guides/vlm/glm-4.6v

---

## 2. Kimi

### kimi-for-coding
- 擅长标签: 代码生成、Claude Code 集成、订阅制编程(Kimi Code 会员)
- 人话总结: Kimi 编程订阅专用模型, 平替 Claude Code 日常开发
- 置信度: community
- 来源: https://hn.algolia.com/api/v1/search?query=kimi%20for%20coding | https://github.com/MoonshotAI/kimi-cli

### kimi-k3
- 擅长标签: 复杂推理(常开思考)、代码生成、Agentic 编程(1M 上下文)、开放权重、中文
- 人话总结: 开放权重前沿旗舰, 前端 Code Arena 一度登顶
- 置信度: official + community
- 来源: https://platform.kimi.ai/docs/guide/use-kimi-k2-thinking-model | HN "Kimi K3: Open Frontier Intelligence" 2107 点

### kimi-k2.7-code
- 擅长标签: 代码生成、编程 Agent、思考常开(256K)、高速变体
- 人话总结: 专为写代码/改代码/编程 Agent 调的 K2.7
- 置信度: official
- 来源: https://platform.kimi.ai/docs/guide/agent-support

---

## 3. DeepSeek

### deepseek-flash(V4.1-Flash)
- 擅长标签: 低成本通用、工具调用、多模态(视觉)、长上下文(1M)、FIM 补全、可自托管
- 人话总结: 白菜价全能选手, 社区说全面反超自家 Pro
- 置信度: official + community
- 来源: https://api-docs.deepseek.com/quick_start/pricing | https://hn.algolia.com/api/v1/search?query=deepseek%20v4

### deepseek-v4-pro(推理)
- 擅长标签: 复杂推理、高精度、Agentic/编程(Claude Code 式)、长上下文(1M)
- 人话总结: 精度压过 GPT-5.5 Pro 的推理旗舰, 价格约 Flash 四倍
- 置信度: official + community
- 来源: https://api-docs.deepseek.com/quick_start/pricing | HN "DeepSeek V4 Pro beats GPT-5.5 Pro on precision"

---

## 4. 中转站 688.qzz.io(上游 OpenAI 别名)

> 中转站本身 403/401 无法抓取, 以下按上游 OpenAI 官方定位写, 别名对应关系依提供商目录。

### gpt-6.1-sol(中转内部别名, 上游 OpenAI GPT-6.1 Sol)
- 擅长标签: 复杂推理、代码生成、性价比(2$/10$ 每 M)
- 人话总结: 接近 Astra 的能力, 便宜一截的主力干活模型
- 置信度: official(上游)
- 来源: https://developers.openai.com/api/docs/models

### gpt-5.6-terra(中转内部别名)
- 未找到上游公开定位描述(OpenAI 现行模型页无 gpt-5.6-terra), 按命名推测为 GPT-5.6 代中端档
- 置信度: estimated
- 来源: https://developers.openai.com/api/docs/models (未列出)

### gpt-5.6-luna(中转内部别名, 类推上游 GPT-6 Luna 定位)
- 擅长标签: 低成本通用、高批量任务
- 人话总结: OpenAI 系最省钱的走量档(0.10$/0.50$ 每 M)
- 置信度: estimated (上游官方有 GPT-6 Luna, 5.6-luna 未单独列出)
- 来源: https://developers.openai.com/api/docs/models

### gpt-6-astra(中转内部别名, 上游 OpenAI GPT-6 Astra)
- 擅长标签: 顶级复杂推理、代码生成、长上下文(1.05M)
- 人话总结: OpenAI 最强旗舰, 最贵也最能打(10$/50$ 每 M)
- 置信度: official(上游)
- 来源: https://developers.openai.com/api/docs/models

---

## 5. OpenRouter 常见免费/便宜档

### inclusionai/ling-3.1-flash
- 擅长标签: 混合推理 MoE(560B/25B)、免费、开放权重、本地部署
- 人话总结: 蚂蚁系开源 MoE, 免费档里的推理担当
- 置信度: official(OpenRouter 上架描述) + community
- 来源: https://openrouter.ai/models | https://hn.algolia.com/api/v1/search?query=inclusionAI%20Ling

### liquid/lfm-2.5
- 擅长标签: 端侧/边缘部署、小模型高效、工具调用 Agent(消费级硬件)、视觉变体
- 人话总结: 手机笔记本都能跑的小钢炮, 官方主打"Agent 遍地跑"
- 置信度: community (OpenRouter 现行列表未见 lfm-2.5, 仅 liquid/d1; 上游定位按 LFM2.5 发布信息)
- 来源: https://hn.algolia.com/api/v1/search?query=LFM2 | https://www.liquid.ai

### apodex-1.1-mini
- 擅长标签: 长程研究/预测、Agentic(文件+代码+工具)、免费
- 人话总结: 推理优先的小型研究 Agent 模型, 262K 上下文免费
- 置信度: official(OpenRouter 上架描述)
- 来源: https://openrouter.ai/models

### qwen3 系
- 擅长标签: 混合思考模式、多语言(119 种)、开放权重、代码/Agent、本地部署
- 人话总结: 开源全家桶, 想思考就思考, 本地部署甜蜜点
- 置信度: official + community
- 来源: https://qwenlm.github.io/blog/qwen3/ | https://hn.algolia.com/api/v1/search?query=qwen3

---

## 6. StepFun

### step-3.5 系(step-3.5-flash / 2603 / 3.7-flash)
- 擅长标签: 旗舰推理、Agent 工具调用、多模态(3.7 起原生图/视频)、Token 效率
- 人话总结: 阶跃旗舰推理线, 深度比肩闭源、响应快、Agent 优化
- 置信度: official
- 来源: https://platform.stepfun.com/docs/zh/guides/models/overview

### step-3(旧代)
- 擅长标签: 推理、低成本(推测)
- 人话总结: 上一代推理模型, 官方文档已被 3.5/3.7 取代
- 置信度: estimated
- 来源: https://platform.stepfun.com/docs/zh/guides/models/overview (未列出)

---

## 7. MiniMax

### minimax-m2
- 擅长标签: 代码生成、Agent 工作流、极致性价比(比 Claude 便宜 17-20 倍)、开放权重、长上下文
- 人话总结: 为编码和 Agent 而生的开源劳模, 便宜到离谱
- 置信度: official + community
- 来源: https://platform.minimax.cn/docs/guides/models-intro | https://hn.algolia.com/api/v1/search?query=minimax%20m2 (SWE-bench 80.2%)

### abab 系
- 擅长标签: 低成本中文通用(推测)
- 人话总结: MiniMax 早期对话模型系列, 已被 M 系取代
- 置信度: estimated (官方现行文档未列出 abab)
- 来源: https://platform.minimax.cn/docs/guides/models-intro

---

## 8. 豆包

### doubao-seed / doubao-1.6 系
- 擅长标签: 中文写作、自适应思考(深度/极速/关闭三档)、多模态理解、低成本走量(推测)
- 人话总结: 字节系走量模型, 中文场景与成本控制是主场
- 置信度: estimated — volcengine 官方文档在本环境抓取为空, seed.bytedance.com 现行页只列 Seed2.1 等更新型号, doubao-1.6/seed-1.6 公开定位页未找到
- 来源: https://www.volcengine.com/product/doubao (空) | https://seed.bytedance.com/en/

---

## 9. OpenAI

### gpt-5.5
- 擅长标签: 复杂推理、代码生成、Agentic(推测为 GPT-5 代旗舰加强版)
- 人话总结: 上一代 OpenAI 高端推理, 社区仍拿它当编程参照系
- 置信度: community + estimated (现行官方模型页已不列)
- 来源: https://hn.algolia.com/api/v1/search?query=deepseek%20v4 ("GPT 5.5 still leads" 编程对比) | https://developers.openai.com/api/docs/models

### gpt-5.6
- 擅长标签: 通用旗舰、创意/多媒体生成(GPT-5.6 音乐视频对比获胜帖)
- 人话总结: 5.x 末代综合旗舰, 现被 GPT-6 系接棒
- 置信度: community
- 来源: https://hn.algolia.com/api/v1/search?query=claude%20fable ("$100 AI Music Video" 对比帖)

### gpt-5
- 擅长标签: 统一推理旗舰、代码、Agentic(发布时定位)
- 人话总结: 2025 年的"一个模型统一切", 现已退居遗产档
- 置信度: estimated (官方现行页未列出)
- 来源: https://developers.openai.com/api/docs/models (legacy)

---

## 10. Anthropic(官方文档区域封锁, 以社区信源为主)

### claude-opus-5-5
- 擅长标签: Agentic 编程(长程自主)、复杂推理、代码审查、研究级任务
- 人话总结: 编程 Agent 天花板, 贵和话多是主要槽点
- 置信度: community (HN 1806 点发布帖 + StarSkirmish/CodeRabbit 实测)
- 来源: https://hn.algolia.com/api/v1/search?query=claude%20opus%205.5 | https://platform.claude.com/docs/en/about-claude/models/overview (被区域封锁)

### claude-sonnet-5-5
- 擅长标签: 代码生成、速度快(140 tok/s+)、高性价比、Token 效率高
- 人话总结: 智能榜第二、速度比上代快三成的日常主力
- 置信度: community
- 来源: https://hn.algolia.com/api/v1/search?query=claude%20sonnet%205.5 (simonw 引官方: "输出快 30%+")

### claude-haiku-4.5
- 擅长标签: 低成本通用、快速编码、安全抗越狱、内容审核/初筛
- 人话总结: 便宜耐造的前线小兵, 预算档里最难被攻破
- 置信度: community
- 来源: https://hn.algolia.com/api/v1/search?query=claude%20haiku%204.5 (ACE 基准: 越狱成本 $10.21 vs 对手 $1.15)

### claude-fable-5.1
- 擅长标签: 数学/研究级推理(雅可比猜想反例)、Agentic 编程、创意生成
- 人话总结:  relentlessly proactive 的数学怪物, 但"隐形护栏"有争议
- 置信度: community (HN 2626 点发布帖 + 1419 点 5.1 帖)
- 来源: https://hn.algolia.com/api/v1/search?query=claude%20fable

---

## 11. xAI

### grok-4.7
- 擅长标签: 代码生成、聊天(官方默认推荐)、实时搜索(需开工具)、性价比
- 人话总结: xAI 最聪明的一款, 官方钦定"代码+聊天"默认模型
- 置信度: official + community (编程口碑两极: 有人夸 $20/月超值, 有人骂 agentic 拉胯)
- 来源: https://docs.x.ai/docs/models | https://hn.algolia.com/api/v1/search?query=grok%204.7

### grok-4.6
- 擅长标签: 长上下文、通用对话(官方页仅列价格/规格)
- 人话总结: 4.7 的前一代, 官方没有单独能力描述
- 置信度: estimated
- 来源: https://docs.x.ai/docs/models

---

## 12. Gemini

### gemini-3-flash
- 擅长标签: 极速低成本、前沿级性能、终端编程 Agent(TerminalBench)、多模态
- 人话总结: 花小钱办大事, 前沿性能打到白菜价
- 置信度: official + community
- 来源: https://ai.google.dev/gemini-api/docs/models | https://hn.algolia.com/api/v1/search?query=gemini%203

### gemini-3-pro
- 擅长标签: 视觉/多模态(社区称"视觉 AI 前沿")、推理、长上下文
- 人话总结: 3 代 Pro, 视觉理解是招牌, 已被 3.1 Pro 接棒
- 置信度: community + official(列入历史型号)
- 来源: https://ai.google.dev/gemini-api/docs/models | HN "Gemini 3 Pro is the frontier of vision AI"

### gemini-3.1
- 擅长标签: 顶级推理、Agentic 编程(官方: 强大的智能体编码能力)、复杂任务求解
- 人话总结: 谷歌现役推理旗舰(预览), 难活重活都归它
- 置信度: official
- 来源: https://ai.google.dev/gemini-api/docs/models (gemini-3.1-pro-preview)

---

## 13. opencode zen 免费档(按上游模型官方定位)

### big-pickle
- 擅长标签: 未知(stealth 模型, 限免收集反馈)
- 人话总结: zen 的匿名 stealth 模型, 上游是谁、擅长什么都没公开
- 置信度: estimated — 未找到公开定位描述
- 来源: https://opencode.ai/docs/zen/

### nemotron-3-ultra-free(上游 NVIDIA Nemotron-3 Ultra)
- 擅长标签: Agentic 推理、开放权重、MoE 混合 Mamba-Transformer、高效推理
- 人话总结: 英伟达开源旗舰, 混合架构专为 Agent 推理设计
- 置信度: community(上游技术报告经 HN 传播)
- 来源: https://hn.algolia.com/api/v1/search?query=nemotron%203 | https://opencode.ai/docs/zen/ (试用端点, 勿传敏感数据)

### ling-3.1-flash-free(上游 inclusionAI Ling 3.1 Flash)
- 擅长标签: 混合推理 MoE、免费、开放权重
- 人话总结: 同 OpenRouter 的 Ling 3.1 Flash, zen 限免收集反馈
- 置信度: official(上游 OpenRouter 描述) + community
- 来源: https://openrouter.ai/models | https://opencode.ai/docs/zen/

---

## 14. 本地/开源常见

### qwen3
- 见第 5 节 qwen3 系(同一模型)

### llama-4
- 擅长标签: 原生多模态、开放权重、MoE(Scout/Maverick)、快速推理生态(Groq/Cerebras)
- 人话总结: Meta 多模态开源兽群, 但刷榜争议让口碑打折
- 置信度: community (官网 llama.com 本环境超时)
- 来源: https://hn.algolia.com/api/v1/search?query=llama%204 (1235 点发布帖 + "benchmarks were fudged" 争议)

### mistral-large
- 擅长标签: 前沿推理、代码生成、Agentic、多语言(欧洲系)、512K 上下文
- 人话总结: Mistral 旗舰(Large 4), 推理/编程/Agent 三线全能
- 置信度: official(经 OpenRouter 上架描述; docs.mistral.ai 本环境超时)
- 来源: https://openrouter.ai/models | https://docs.mistral.ai/getting-started/models/models_overview/ (未抓取成功)

---

## JSON(可直接并入 data/models.json)

```json
{
  "models": {
    "glm-5.3": {
      "strengths": ["代码生成", "Agentic长程任务", "复杂推理", "网络安全", "长上下文"],
      "summary": "智谱旗舰, 终端/仓库级编程与Agent任务开源最强档",
      "confidence": "official",
      "sources": ["https://docs.z.ai/guides/llm/glm-5.3", "https://hn.algolia.com/api/v1/search?query=GLM-5.3"]
    },
    "glm-5.3-flash": {
      "strengths": ["代码生成", "极速推理", "低成本通用", "本地部署"],
      "summary": "又快又便宜的Flash, 社区实测可顶替GPT干日常编程",
      "confidence": "community",
      "sources": ["https://z.ai/blog/glm-5.3-flash", "https://wagtail.org/blog/one-month-on-glm-53-flash/", "https://artificialanalysis.ai/models/glm-5-3-flash"]
    },
    "glm-4.7": {
      "strengths": ["代码生成", "工具调用", "推理", "前端审美", "深度搜索"],
      "summary": "上代旗舰, 主打交付完整可运行工程而非单点补全",
      "confidence": "official",
      "sources": ["https://docs.z.ai/guides/llm/glm-4.7"]
    },
    "glm-4.6": {
      "strengths": ["代码生成", "长上下文", "Agentic", "写作", "搜索"],
      "summary": "Claude Code/Cline生态里的老牌高性价比编程模型",
      "confidence": "official",
      "sources": ["https://docs.z.ai/guides/llm/glm-4.6"]
    },
    "glm-4.5": {
      "strengths": ["Agentic工具调用", "混合推理", "代码生成", "低成本"],
      "summary": "355B MoE老旗舰, 工具调用可靠性曾是开源第一",
      "confidence": "official",
      "sources": ["https://docs.z.ai/guides/llm/glm-4.5"]
    },
    "glm-4.5-air": {
      "strengths": ["低成本通用", "混合推理", "轻量部署"],
      "summary": "4.5的瘦身版, 便宜够用还能打Gemini 2.5 Flash",
      "confidence": "official",
      "sources": ["https://docs.z.ai/guides/llm/glm-4.5"]
    },
    "cogview-4": {
      "strengths": ["文生图", "中文文字渲染", "开源"],
      "summary": "开源出图模型, 招牌是画面里写汉字",
      "confidence": "estimated",
      "sources": ["https://github.com/THUDM/CogView4"]
    },
    "glm-4.6v": {
      "strengths": ["多模态理解", "GUI前端复刻", "视频理解", "工具调用", "文档OCR"],
      "summary": "看图写前端+看视频做分析, 视觉到行动的桥",
      "confidence": "official",
      "sources": ["https://docs.z.ai/guides/vlm/glm-4.6v"]
    },
    "kimi-for-coding": {
      "strengths": ["代码生成", "Claude Code集成", "订阅制编程"],
      "summary": "Kimi编程订阅专用模型, 平替Claude Code日常开发",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=kimi%20for%20coding", "https://github.com/MoonshotAI/kimi-cli"]
    },
    "kimi-k3": {
      "strengths": ["复杂推理", "代码生成", "Agentic编程", "开放权重", "中文"],
      "summary": "开放权重前沿旗舰, 前端Code Arena一度登顶",
      "confidence": "official",
      "sources": ["https://platform.kimi.ai/docs/guide/use-kimi-k2-thinking-model", "https://hn.algolia.com/api/v1/search?query=kimi%20k3"]
    },
    "kimi-k2.7-code": {
      "strengths": ["代码生成", "编程Agent", "思考常开"],
      "summary": "专为写代码/改代码/编程Agent调的K2.7",
      "confidence": "official",
      "sources": ["https://platform.kimi.ai/docs/guide/agent-support"]
    },
    "deepseek-flash": {
      "strengths": ["低成本通用", "工具调用", "多模态", "长上下文", "可自托管"],
      "summary": "白菜价全能选手, 社区说全面反超自家Pro",
      "confidence": "official",
      "sources": ["https://api-docs.deepseek.com/quick_start/pricing", "https://hn.algolia.com/api/v1/search?query=deepseek%20v4"]
    },
    "deepseek-v4-pro": {
      "strengths": ["复杂推理", "高精度", "Agentic编程", "长上下文"],
      "summary": "精度压过GPT-5.5 Pro的推理旗舰, 价格约Flash四倍",
      "confidence": "official",
      "sources": ["https://api-docs.deepseek.com/quick_start/pricing", "https://hn.algolia.com/api/v1/search?query=deepseek%20v4"]
    },
    "gpt-6.1-sol": {
      "strengths": ["复杂推理", "代码生成", "性价比"],
      "summary": "接近Astra的能力, 便宜一截的主力干活模型(中转别名)",
      "confidence": "official",
      "sources": ["https://developers.openai.com/api/docs/models"]
    },
    "gpt-5.6-terra": {
      "strengths": ["未找到公开定位描述"],
      "summary": "中转内部别名, 上游官方未单独列出, 推测为中端档",
      "confidence": "estimated",
      "sources": ["https://developers.openai.com/api/docs/models"]
    },
    "gpt-5.6-luna": {
      "strengths": ["低成本通用", "高批量任务"],
      "summary": "OpenAI系最省钱的走量档(中转别名, 类推GPT-6 Luna)",
      "confidence": "estimated",
      "sources": ["https://developers.openai.com/api/docs/models"]
    },
    "gpt-6-astra": {
      "strengths": ["顶级推理", "代码生成", "长上下文"],
      "summary": "OpenAI最强旗舰, 最贵也最能打(中转别名)",
      "confidence": "official",
      "sources": ["https://developers.openai.com/api/docs/models"]
    },
    "inclusionai/ling-3.1-flash": {
      "strengths": ["混合推理MoE", "免费", "开放权重", "本地部署"],
      "summary": "蚂蚁系开源MoE, 免费档里的推理担当",
      "confidence": "official",
      "sources": ["https://openrouter.ai/models", "https://hn.algolia.com/api/v1/search?query=inclusionAI%20Ling"]
    },
    "liquid/lfm-2.5": {
      "strengths": ["端侧部署", "小模型高效", "工具调用Agent", "视觉变体"],
      "summary": "手机笔记本都能跑的小钢炮, 主打Agent遍地跑",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=LFM2", "https://www.liquid.ai"]
    },
    "apodex-1.1-mini": {
      "strengths": ["长程研究预测", "Agentic", "免费"],
      "summary": "推理优先的小型研究Agent模型, 262K上下文免费",
      "confidence": "official",
      "sources": ["https://openrouter.ai/models"]
    },
    "qwen3": {
      "strengths": ["混合思考", "多语言", "开放权重", "代码Agent", "本地部署"],
      "summary": "开源全家桶, 想思考就思考, 本地部署甜蜜点",
      "confidence": "official",
      "sources": ["https://qwenlm.github.io/blog/qwen3/", "https://hn.algolia.com/api/v1/search?query=qwen3"]
    },
    "step-3.5": {
      "strengths": ["旗舰推理", "Agent工具调用", "多模态", "Token效率"],
      "summary": "阶跃旗舰推理线, 深度比肩闭源响应快",
      "confidence": "official",
      "sources": ["https://platform.stepfun.com/docs/zh/guides/models/overview"]
    },
    "step-3": {
      "strengths": ["推理", "低成本"],
      "summary": "上一代推理模型, 官方文档已被3.5/3.7取代",
      "confidence": "estimated",
      "sources": ["https://platform.stepfun.com/docs/zh/guides/models/overview"]
    },
    "minimax-m2": {
      "strengths": ["代码生成", "Agent工作流", "极致性价比", "开放权重", "长上下文"],
      "summary": "为编码和Agent而生的开源劳模, 便宜到离谱",
      "confidence": "official",
      "sources": ["https://platform.minimax.cn/docs/guides/models-intro", "https://hn.algolia.com/api/v1/search?query=minimax%20m2"]
    },
    "abab": {
      "strengths": ["低成本中文通用"],
      "summary": "MiniMax早期对话系列, 已被M系取代",
      "confidence": "estimated",
      "sources": ["https://platform.minimax.cn/docs/guides/models-intro"]
    },
    "doubao-seed": {
      "strengths": ["中文写作", "自适应思考", "多模态", "低成本走量"],
      "summary": "字节系走量模型, 中文场景与成本控制是主场",
      "confidence": "estimated",
      "sources": ["https://www.volcengine.com/product/doubao", "https://seed.bytedance.com/en/"]
    },
    "doubao-1.6": {
      "strengths": ["中文写作", "自适应思考", "多模态", "低成本走量"],
      "summary": "豆包1.6代, 官方公开定位页未抓取到, 按系列定位类推",
      "confidence": "estimated",
      "sources": ["https://www.volcengine.com/product/doubao"]
    },
    "gpt-5.5": {
      "strengths": ["复杂推理", "代码生成", "Agentic"],
      "summary": "上一代OpenAI高端推理, 社区仍拿它当编程参照系",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=deepseek%20v4", "https://developers.openai.com/api/docs/models"]
    },
    "gpt-5.6": {
      "strengths": ["通用旗舰", "创意生成"],
      "summary": "5.x末代综合旗舰, 现被GPT-6系接棒",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=claude%20fable"]
    },
    "gpt-5": {
      "strengths": ["统一推理", "代码生成", "Agentic"],
      "summary": "2025年的一个模型统一切, 现已退居遗产档",
      "confidence": "estimated",
      "sources": ["https://developers.openai.com/api/docs/models"]
    },
    "claude-opus-5-5": {
      "strengths": ["Agentic编程", "复杂推理", "代码审查", "研究级任务"],
      "summary": "编程Agent天花板, 贵和话多是主要槽点",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=claude%20opus%205.5", "https://platform.claude.com/docs/en/about-claude/models/overview"]
    },
    "claude-sonnet-5-5": {
      "strengths": ["代码生成", "速度快", "高性价比", "Token效率"],
      "summary": "智能榜第二、速度快三成的日常主力",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=claude%20sonnet%205.5"]
    },
    "claude-haiku-4.5": {
      "strengths": ["低成本通用", "快速编码", "安全抗越狱", "内容初筛"],
      "summary": "便宜耐造的前线小兵, 预算档里最难被攻破",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=claude%20haiku%204.5"]
    },
    "claude-fable-5.1": {
      "strengths": ["数学推理", "Agentic编程", "创意生成"],
      "summary": "relentlessly proactive的数学怪物, 隐形护栏有争议",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=claude%20fable"]
    },
    "grok-4.7": {
      "strengths": ["代码生成", "聊天", "实时搜索", "性价比"],
      "summary": "xAI最聪明的一款, 官方钦定代码+聊天默认模型",
      "confidence": "official",
      "sources": ["https://docs.x.ai/docs/models", "https://hn.algolia.com/api/v1/search?query=grok%204.7"]
    },
    "grok-4.6": {
      "strengths": ["长上下文", "通用对话"],
      "summary": "4.7的前一代, 官方没有单独能力描述",
      "confidence": "estimated",
      "sources": ["https://docs.x.ai/docs/models"]
    },
    "gemini-3-flash": {
      "strengths": ["极速低成本", "前沿级性能", "终端编程Agent", "多模态"],
      "summary": "花小钱办大事, 前沿性能打到白菜价",
      "confidence": "official",
      "sources": ["https://ai.google.dev/gemini-api/docs/models", "https://hn.algolia.com/api/v1/search?query=gemini%203"]
    },
    "gemini-3-pro": {
      "strengths": ["视觉多模态", "推理", "长上下文"],
      "summary": "3代Pro, 视觉理解是招牌, 已被3.1 Pro接棒",
      "confidence": "community",
      "sources": ["https://ai.google.dev/gemini-api/docs/models", "https://hn.algolia.com/api/v1/search?query=gemini%203"]
    },
    "gemini-3.1": {
      "strengths": ["顶级推理", "Agentic编程", "复杂任务求解"],
      "summary": "谷歌现役推理旗舰(预览), 难活重活都归它",
      "confidence": "official",
      "sources": ["https://ai.google.dev/gemini-api/docs/models"]
    },
    "big-pickle": {
      "strengths": ["未找到公开定位描述"],
      "summary": "zen匿名stealth模型, 上游与擅长方向均未公开",
      "confidence": "estimated",
      "sources": ["https://opencode.ai/docs/zen/"]
    },
    "nemotron-3-ultra-free": {
      "strengths": ["Agentic推理", "开放权重", "MoE混合架构", "高效推理"],
      "summary": "英伟达开源旗舰, 混合架构专为Agent推理设计",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=nemotron%203", "https://opencode.ai/docs/zen/"]
    },
    "ling-3.1-flash-free": {
      "strengths": ["混合推理MoE", "免费", "开放权重"],
      "summary": "同OpenRouter的Ling 3.1 Flash, zen限免收集反馈",
      "confidence": "official",
      "sources": ["https://openrouter.ai/models", "https://opencode.ai/docs/zen/"]
    },
    "llama-4": {
      "strengths": ["原生多模态", "开放权重", "MoE", "快速推理生态"],
      "summary": "Meta多模态开源兽群, 刷榜争议让口碑打折",
      "confidence": "community",
      "sources": ["https://hn.algolia.com/api/v1/search?query=llama%204", "https://www.llama.com/models/llama-4/"]
    },
    "mistral-large": {
      "strengths": ["前沿推理", "代码生成", "Agentic", "多语言", "512K上下文"],
      "summary": "Mistral旗舰Large 4, 推理/编程/Agent三线全能",
      "confidence": "official",
      "sources": ["https://openrouter.ai/models", "https://docs.mistral.ai/getting-started/models/models_overview/"]
    }
  }
}
```
