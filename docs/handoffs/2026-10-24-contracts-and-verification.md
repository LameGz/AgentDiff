# PR-C：任务契约与独立验收交接

日期：2026-10-24。基线：`408d8be885f7f2d229deced8447fc97757b0817b`，
功能分支已合并 PR #6（CLI 观测/计量基础），Ubuntu、Windows、web CI 全绿。
本批分支：`codex/prc-task-verification`。实现计划的 T4–T5，不启用 T8 成本策略。

## 当前能做什么

- 使用调用方注册的检查开启 v2 任务契约；计划不能提供 argv，只能引用检查 ID。
- 每轮冻结注册版本、命令、接口记录及受信脚本摘要，写入运行事件。
- 校验完整 contract、依赖、路径、版本、Token 整数边界、已注册检查和接口引用。
  未知任务家族保守记为 unclassified；contract 不会经旧解析器静默丢失。
- v2 必须有单 worker 的 direct，允许另外给 split；当前保守选择 direct，完整保存
  两种策略。拆分收益判断属于 T8。未配置注册的旧入口继续走原流程。
- worker 返回后先检查实际文件差异及节点检查，再允许 step.completed。
  PASS 文本不产生可靠样本；检查失败为 quality_fail，越出写路径为 scope_violation。
  后者也检查失败的执行尝试，不能靠接手把前次越界隐藏。
- 失败接手保留先前尝试，后来通过记 pass_after_repair，不回填首次通过。
  无可信检查或脚本被改写记 unverified / worker_self_test。
- 节点通过后仍需独立集成检查；集成失败拒绝项目交付。
- V1 验收后可以追加 V2，并保留 V1 自己的证据；no_change 只复核，不创建 worker。
- v2 来源的复用同时核对任务最后一次独立检查的文件台账及整项目已验收快照。
  旧来源继续仅有 run 级证明，不伪造旧任务的文件归属。

## 调用入口

先通过原 `POST /api/projects` 创建项目，再调用：

```http
PUT /api/projects/{project_id}/acceptance-registry
Content-Type: application/json

{
  "checks": {
    "unit-v1": {
      "argv": ["python", "tests/check_contract.py"],
      "cwd": ".",
      "timeout": 30,
      "scope": "node",
      "check_version": "1",
      "trusted_paths": ["tests/check_contract.py"]
    },
    "integration-v1": {
      "argv": ["python", "tests/check_delivery.py"],
      "scope": "integration",
      "check_version": "1",
      "trusted_paths": ["tests/check_delivery.py"]
    }
  },
  "context_refs": {
    "interface:public-v1": "调用方已经确定的接口内容"
  }
}
```

检查源文件需要由调用方预先放入工作区。`trusted_paths` 应覆盖检查程序及其可被
worker 修改的检查辅助文件，不要把待实现的产品代码列成不可变检查源。这里只验证
已声明源文件；不自动证明任意依赖树完整可信。不可变的 Python `-c` 检查代码直接
冻结在 argv 中；其他文件型检查未声明源文件时只算 unverified。

更新配置取得项目租约，每次递增版本并失效当前验收，历史不覆盖；运行中返回 409。
`GET /api/projects/{id}` 包含 acceptance_registry；原 `/run`、追加消息及 turns 不变。
旧 test_commands 在 v2 中转换为稳定的 integration ID，最终执行所有调用方配置的
integration 检查，模型不能通过少列检查 ID 绕开最终验收。

## 事件与模块

| 事件 | 事实 |
|---|---|
| project.acceptance_registry.updated | 项目检查配置的新版本 |
| project.acceptance_registry.frozen | 本轮不可变配置和源摘要 |
| project.contract.plan.validated | 合法策略、选用策略及注册摘要 |
| project.task.attempt.started | 尝试 ID、序号、契约摘要 |
| project.task.verified | 真实调用 ID、检查版本、文件归属、范围和结果 |
| project.integration.verified | 最终集成检查 |

`project_contracts.py` 校验工作包；`project_check_registry.py` 冻结调用方配置；
`project_verification.py` 做结果归因和检查；`project_check_process.py` 只负责受控检查
进程。复用 `_run_checks` 门面，检查前后验证源摘要、确定性风险闸与取消，独占进程组
终止本次检查。输出写临时文件，只将有界尾部读入内存和事件。

新增契约通过 `project_tree`、解析器、步骤构建和运行状态持久化保留；核心
`orchestrator.py` 未扩张。

## 验证与边界

新增四组离线测试：contract 校验、注册/冻结、独立结果分类、完整交付路径。
实际运行 Agent Tree 的规划→本地 CLI 写盘→节点检查→审查→集成→追加修改；
规划/审查模型响应为替身。真实供应商调用为 0。

验收命令：`python -m pytest tests -q --tb=short`。
Windows 本机结果：709 passed、3 skipped（另有既有依赖弃用提示 1 条）。
本轮最终测试结果和精确提交以 PR 描述、GitHub Actions 为准。
Windows 无符号链接权限时跳过两条链接用例；Ubuntu CI 负责运行它们。

这是后验差异检查，不是 OS 沙箱；快照仍有文件数/大小界限，并有构建目录排除规则。
覆盖不足不会产生节点独立通过标签。契约 Token 字段是声明及整数边界，尚未成为
模型通道的精确 tokenizer 限制；上下文包与通道窗口硬接线属于 T7。

尚待后续：T6 能力投影与校准、T7 上下文、T8 direct/split 成本策略、T9 统一生产
预算/恢复、T10 工作台证据、T11 四组冻结实验。当前没有新的真实节省费用结论。
