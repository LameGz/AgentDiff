# PR-D：能力证据与受控上下文

日期：2026-10-24。基线：`2f8237d9bd70a8184916dab38ed937f251133c3c`（已合并 PR-C）。
分支：`codex/prd-evidence-context`。对应既有实施计划 T6–T7。

## 能力证据

`project_evidence.py` 从 `project.task.verified` 生成可删除、可重建的投影。
来源仍为所有运行的 events.jsonl；缓存为数据根目录的 `capability-index-v1.json`。
缓存原子替换，包含 schema、cutoff、所有源流摘要、索引摘要。损坏或游标变化即重建；
源流不可读、含坏行或使用符号链接时明确 source_complete=false，不能获得自动派发资格。
旧事件没有版本归属时计为 unattributed_observations，不能凭空补成新证据。

分桶条件包括：

- provider、model/revision、executor kind/version、prompt version；
- task_family、输入规模及估算方法、耦合、声明写路径数、接口声明情况；
- check_versions 和冻结的检查定义摘要，防止同名“v1”检查已改内容却继承旧成绩；
- initial/repair、风险、experimental、prompt_only/tool_enforced 条件。

每次尝试写 task_fingerprint、真实调用 ID、注册/契约摘要、packet_id 和模型渠道元数据。
相同条件下重复 case 不增加独立案例数；同一 attempt 的重复上报只记一次。冲突记录
按保守结果合并，仍保留所有来源事件引用，不挑最好的一次算通过。

质量仅接受有真实调用归属、可信检查版本一致、覆盖完整的独立结果。worker 自评、
未知检查、取消不生成质量标签。限流、不可用、超时、工具错误、上下文不足、契约错误
及越界写入会影响已知交付结果，不能靠从质量分母排除就变成“可靠”。未知结果单列；
quality_rate 和 delivery_rate 均须连同各自分母及 unverified 数量阅读，不能当整项目准确率。

默认经验资格：至少 20 个不同质量案例、3 个项目/家族，首次通过率的单侧 Wilson
下界（z=1.645）至少 0.8，证据不超过 30 天，版本有明确固定声明，normal、initial、
非实验且来源完整。阈值是工程策略，不是模型成功率承诺。无样本显示 insufficient，
只有过期记录显示 stale；repair 与 experimental 可展示，不能冒充 initial 自动派发资格。

模型渠道版本默认 alias_unpinned；可通过 routing.json 的渠道配置声明固定条件：

```json
{
  "channels": {
    "my-worker": {
      "context_tokens": 32000,
      "max_output_tokens": 4000,
      "model_revision": "caller-verified-immutable-release",
      "executor_version": "caller-verified-executor-version",
      "revision_pinned": true
    }
  }
}
```

示例不代表任何供应商的实际窗口或型号。固定版本是调用方声明，来源标为
caller_explicit_pin；本批没有联网探测供应商真实解析版本。未确认固定版本时不要设置
revision_pinned，别名变动必须更新配置，不能继续使用旧版本资格。

官方/用户能力描述保留在 prior，本地验收统计放在 measured，互不代替。主脑模型池
最多提供 64 个模型、每模型最多 8 个条件桶摘要，明确 omitted_buckets。解释统计不新增
模型请求。`model.pool.snapshot` 保存证据 cutoff 和源游标；新资格尚未替代 legacy 派发，
T8–T9 才接确定性选择与预算。

新增 `GET /api/projects/{id}/evidence`：返回本机共享池证据索引及 project_summary。
这是本地单用户池的投影，未增加公开多租户服务；不含密钥和原始文件内容。

## 上下文包

v2 工作包由 `project_context.py` 重建输入，不向 worker 转发 Runner 拼接的全部串行前驱。

- 始终包含目标、输出契约、接口、不变量、公开检查 ID、原始任务指令和当前需求。
- 内容依赖只取 contract.input_from；needs 中为串行排序补的边不变成内容依赖。
- 必需 read_paths、已有写入目标的内容、注册引用、机器记录的返工意见进入 required。
  引用文件目前要求有界、可读的普通 UTF-8 文件，单引用最多 4MiB；不展开整目录。
- file: 引用必须在声明读/写范围，task: 引用必须在 input_from。敏感路径、链接、
  工作区逃逸、凭据内容不会进入发送包。缺必需引用时拒绝派发。
- 必需项超限不截断；可选项按确定顺序省略并给理由。用户钉选的技能包作为 required
  一并算预算，不允许在窗口检查后偷偷追加；隐式自动装备不在包后追加。
- 第一轮不重复塞两份同一需求。后续默认保留既有需求；调用方可注册明确的
  project:invariants 作为项目级约束，改用它加基线修订/检查 ID，避免反复携带全部历史。
  不自动调用模型压缩历史，也不猜测可以丢掉哪些接口。

候选必须有渠道声明的窗口，预留输出并校验输出上限；本来属于大模型的原生窗口
不能证明中转或 CLI 的实际窗口。小窗口装不下时，在同角色候选中寻找可完整接收的
更大窗口；所有候选都装不下则记录 project.context.rejected，不发送不完整工作包。
注册项目的所有 CLI 窗口都未知时，在创建 run、追加修订、调用规划模型之前同步拒绝，
避免先花规划费才发现无法执行。

包事件记录 required/optional 的 hash、bytes、估算、缺口、prompt/system hash、packet_id
和被排除候选，不记录文件正文。当前没有通用精确 tokenizer，默认使用
utf8_bytes_upper_bound，并明确估算类别及封装余量。

所有现有 CLI 均为 context_control=prompt_only。程序控制初始发送包，不能限制 CLI
后续自行读仓库或进行原生子调用；那些真实 Token 仍走已有观测。本批未声称实现工具
读取沙箱、精确总 Token 硬限额或 OS 沙箱。现有适配器没有结构化 needs_context 声明，
因此不从自由文本触发补充模型调用；未来只有显式适配协议才能使用有界补充。
最终项目审查继续读取真实交付证据，不受 worker 包裁剪影响。

## 验证与后续

测试覆盖无样本、版本/条件隔离、重复与冲突来源、服务失败、实验样本、过期、多样性、
缓存重建、敏感内容与链接、必需内容超限、候选窗口、钉选技能、真实执行路径输入、
完整交付及同项目追加修改。普通模型响应使用替身，真实供应商请求为 0。

验收：`python -m pytest tests -q --tb=short`，以及 PR 精确 HEAD 的 Ubuntu、Windows、web CI。
Windows 本机：745 passed、4 skipped，另有既有依赖弃用提示 1 条。
测试结果以本次实际命令和 PR 描述为准；Windows 缺链接权限时三条链接用例跳过。

下一批 T8–T9：让可解释资格与全交付估算进入 direct/split 比较，shadow 不增模型调用，
active 显式启用，再统一生产预留/结算/恢复。T10 展示和 T11 冻结四组实验仍在后续，
本批没有新的实际节费或准确率提升结论。
