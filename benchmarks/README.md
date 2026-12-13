# Real-provider project benchmark

这是显式启动、会消耗供应商额度的实验，不属于普通 CI。所有执行都经过本仓库的 `Runner` 或 `ProjectService`，外层脚本只准备任务、采集用量和独立评分。

## 对照设计

| 组别 | 实际流程 |
| --- | --- |
| single | 一个 GLM-5.3 OpenCode worker 完成项目，有公开 smoke 检查及最多两次自测修复 |
| pooled | 项目服务选择 API 主脑 → 拆解最多三个包 → Jev 在免费 Flash、低价 Flash、Command Haiku 和强模型 CLI 中选择 → API 审查 → 相同 smoke 检查 |

三项任务为精确对账、跨模块 SQLite 库存、基于同一库存项目的追加修改。第三项使用各组自己的第二项产物，并在迭代前通过调用方创建真实 V1 数据库，迭代后检验迁移。上一轮未成功交付时，这一轮必须标为恢复后继续修改，不能计作正常增量；不能单独选择 revision。

需求定义在 `cases.py`；`smoke.py` 对双方可见。`grade.py` 的独立检查不出现在模型提示词或工作区中。每项每组仅一次；执行顺序交替；所有失败、返工和默认回退均保留。两组修复过程不同，这是完整工作流对照，不是隔离某一个变量的消融实验。

## 运行

从仓库根目录执行，需要 Python 3.12、项目依赖、已安装 OpenCode，以及环境变量：

```text
ZAI_API_KEY          BigModel key
OPENCODE_API_KEY     OpenCode key，用于免费模型和 Jev
COMMANDCODE_API_KEY  CommandCode key，用于候选 Haiku 通道
OPENCODE_BIN        OpenCode 可执行文件的绝对路径
```

不要把密钥写进命令行、需求或报告。随后：

```bash
python -m benchmarks.run --run-live --output /absolute/path/benchmark-output
```

输出必须是新的独立目录。默认每轮900秒触发取消并短暂等待清理；单次原生执行器480秒或整轮剩余时间耗尽时终止自己创建的进程树。在途API可能晚于取消返回。`--max-reference-usd 2.5` 仅在轮次之间检查已知价格的估算小计，是软停止，不能约束未知通道的账单或在途调用；不是供应商账户扣费上限。

GLM-5.3 与 Flash 使用固定模型 ID；原生 CLI 的 title、summary、compaction 辅助 agent 被禁用，避免隐式辅助调用。Jev 使用 OpenCode 官方标注的限时免费 `jev-1.13-free`。供应商端模型和免费活动仍可能变化。

## 计量与限制

- API / Jev 的真实 HTTP 响应 usage 与原生 CLI 的 `step_finish.tokens` 合并；CLI 的占位 `model.call` 不再重复计数。
- 新脚本另存Jev原始输入、问题和回答，便于复核默认回退；本轮旧脚本未捕获原始概率，事后复测不能冒充原请求证据。
- API 计量针对本轮实际使用的 urllib 路径；不是通用网络流量监控，也不能拦截其他 HTTP 客户端。原生 CLI 单独依靠其 finish 日志计量。
- API 的 completion 已包含 reasoning，不再加一次；OpenCode 将 reasoning、cache 单列，按其字段合并。缓存读取计入总输入，另列缓存量。
- 无 usage 的请求以及没有 finish 记录的 CLI 调用明确计数；不能把缺失当成零消耗。CLI 内未出现在 finish 中的辅助调用无法从这些记录观测。
- API 错误和输出截断尝试保留；轮次超时停止后续工作。
- BigModel 的估算采用 Z.AI 国际公开价格作参考，不冒充国内账户实扣；CommandCode 的实际内部倍率未确认时标为未知。
- 免费模型费用为零需要供应商明确免费声明；CLI 返回 cost=0 本身不算免费证据。
- 每项只有一次配对实验，没有显著性、通用成功率或普遍节省率结论。
- 独立检查对异常使用精确类型匹配；自定义异常子类在本轮会判失败。导入失败只记录入口失败，不能把不同检查数直接加总成通用准确率。
- 这不是操作系统级沙箱；CLI 权限是运行配置，运行生成代码前应自行选择隔离环境。

完整输出包含需求、评分、事件、路由、原生执行器 trace 与使用的价格来源。只有 complete=true 才能称全套执行结束；状态 failed 仍不代表交付成功。发布结果时需移除本机绝对路径与任何敏感信息，并保留失败与计量限制。

本轮报告：[2026-10-19](../docs/benchmarks/2026-10-19.md)。

## 四组能力消融实验(T11, 2026-10-24)

`python -m benchmarks.capability_run` — 独立于旧 runner, 不改动任何冻结结果。

- **默认只 dry-run**(离线替身, 零出站模型调用): 走真实
  Runner/ProjectService 编排, 事件与报告落 `--output` 目录;
  `python -m benchmarks.capability_report` 由事件重放生成 report.json/md。
- **manifest 冻结**: 四组定义(A direct 强模型 / B 冻结拆法全强模型 /
  C 同 B 拆法仅 worker 混合路由 / D 按能力记录重拆)、计划与注册检查
  哈希(B 与 C 逐字节同计划)、种子化执行顺序、代码 SHA、重复数、
  缓存条件(cold)。同种子必得同顺序。
- **V1→V2 链**: `revision` 以 `warehouse` 的已验收 V1 为前提; V1 未过
  的组其 V2 标 `blocked_by_baseline`, 不混入正常成功率。
- **`--run-live` 硬门**: 必须同时给 `--manifest`(冻结清单)+
  `--budget-currency`+`--max-known-cost`(正数), 缺一即拒; 当前代码只
  交付 dry-run 实现与清单/报告机制, 未实跑付费实验 — 无新预算授权。
- 配对双成功样本成本单列并标注幸存偏差; 未知费用只计数不归零。
