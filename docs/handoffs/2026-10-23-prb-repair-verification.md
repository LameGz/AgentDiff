# PR-B 修复与验证交接

日期：2026-10-23。修复起点：zCode 的 `b17ead6bb491b3cba0f7d2a068f25d77c1ebb28f`。
集成基线：功能分支 `d35ab4a774908f129c10633925ecfb5f40ab3d95`（已合并 PR #5）。
工作分支：`codex/prb-review-fixes`。保留 zCode 原分支和所有原提交，未强推。

## 修复结果

1. CLI 输出泵使用 `read1` 及时处理已 flush 的小块错误，避免等到 600 秒总超时。
   stdout/stderr 共用有界行扫描，EOF 最后一行也采集；超过 64KiB 的观测行整行
   跳过，不把残片当新事件。stdout 交付结果仍完整保存。适配器版本为 `cli_observation/2`。
2. 项目调用通过 `ContextVar` 绑定 Jev 事件出口，覆盖路由与懒加载风险客户端。
   不再影子替换 Runner 方法或改写客户端 `on_event`，原 observer 保持不变。
   嵌套、异常、取消时恢复上一层；共享客户端的并发线程分别归属自己的步骤。
   该保证针对计量归属，不代表共享项目目录已经支持并发写入。新建线程需在自身
   调用入口绑定上下文，不能假设 ContextVar 自动传播到任意线程。
3. 按 token 定价必须同时具有合法的输入和输出计数；只有总数或只有一侧均为
   `usage_incomplete`。Jev 观测也保留缺失值，不在进入计价前把缺失侧补成零。
   供应商实报完整金额、有来源的明确免费声明仍按既有优先级处理。
4. 缓存创建字段 `cache_creation_input_tokens` 归一为 `cache_write_tokens`；
   原生缓存读取字段 `cache_read_input_tokens` 也可直接计价。
   新费率字段为 `cache_write_per_mtok` 和 `cache_write_included_in_input`。
   存在缓存写入时，缺费率或未明确包含关系分别记为
   `cache_write_price_missing` / `cache_write_semantics_missing`，金额保持未知。
   输入已含缓存时，扣除读/写部分再各自计费；两项合计不得超过输入。

缓存口径由适配器及费率快照明确声明：Anthropic 原生 input 不含 cache read/creation，
归一为总输入后才可使用 inclusive 口径。不能按模型名猜包含关系、缓存 TTL 或价格倍数。
兼容旧记录：未提供可选组件时保留原有缺省语义，明确报了非法/空计数则标为未知。

## 离线验证

修复前：第二轮原 7 条复现全部失败；扩展到 EOF、双缓存计费、并发归属和 Jev
缺失用量后共 15 条全部失败，确认检查捕获真实缺陷。

修复后，在修复工作区执行：

```text
python -m pytest tests -q --tb=short
674 passed, 1 skipped（既有 Starlette/httpx 弃用提示 1 条）
```

新文件 `tests/test_prb_review_regressions.py` 收编 19 条用例，包括原 7 条。
上轮独立 `codex_prb_regressions.py` 使用修复工作区的 app 包执行，11 passed。
相关 CLI/费用/项目执行模块定向测试在扩展最后 4 条前为 74 passed。
`git diff --check` 通过。

真实模型调用：0；未使用供应商凭据，未消费付费或免费模型配额。
跨平台与 web 检查以本 PR 精确 HEAD 的 GitHub Actions 为准，不能把本机通过
替代远端 CI 结果。

## 交付边界与下一批

本批交付：CLI 失败观测、调用归属、费用纯函数基础、风险请求观测接线。
`price_call`、`project_cost_summary`、`budget_decision` 的新口径尚未成为生产预算闸；
生产预留/结算发射、统一预算与恢复接线仍属于 T9。真实通道复测留 T11，不能据离线
通过声称旧先导“20 请求/14 事件”的真实通道缺口已实测闭环。

本批稳定后，按既有设计进入 PR-C（T4–T5）：版本化任务契约、调用方注册的可信
检查、独立节点验证与文件归属。再接证据校准和能力拆包，不把 Jev 自报置信度当
任务成功率；legacy 仍为默认，不能提前宣传节省费用或质量提升。
