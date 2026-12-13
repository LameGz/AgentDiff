# Agent Tree 跨设备接续与任务影响分析 Implementation Plan

> **For agentic workers**　按 `executing-plans` 分批实施。检查框跟踪验收，未经确认的假设不得自动成为团队决定。

**Goal**　一个人用两台设备、三个智能体维护多个项目时，换工具能接得上，换项目不会读错记录。代码推进后，能指出具体需要复核的工作。

**Architecture**　保留插件架构和现有文件事件流。Git 提供代码版本，任务契约提供范围，原始任务依赖给出影响传播方向。交接时只传最小投影，接手时在本地计算影响。首版不依赖第三方模型或在线服务。

**Tech Stack**　Python 3.12、Git、pytest、stdio MCP。沿用既有依赖。

---

## 本轮交付与验证记录

**2026-12-12　首版已在本机实现。** [使用指南](../../task-handoff.md) · [样例计划](../../examples/gearlab-impact.json) · [Git 比较](../../../app/handoff_git.py) · [任务影响判断](../../../app/handoff_impact.py) · [交接入口](../../../app/handoff.py)

用临时 Git 仓库模拟两台设备。文件采用 GearLab 的路径，内容为测试占位文本。将交接目录拷到第二个位置，分别用 CLI 和 MCP 工具分发入口读取，两者在以下五种场景的输出一致。未修改 GearLab。

| 条件 | 实际结果 |
|---|---|
| 同来源、分支、任务、提交一致 | ready，取回下一步 |
| 改成另一个同名仓库的来源 | missing，无摘要和任务图 |
| 接收端有未提交修改 | review，target_dirty，不推断影响 |
| 仅提交相册实现变更 | 直接命中 album，沿依赖提示 resume 和 ui，windows 未命中 |
| 另加一个计划外文件 | 未覆盖计数为 1，windows 降为 unknown |

Windows / Python 3.12 完整后端测试 838 项通过，4 项因本机无法创建符号链接跳过，有 1 条 Starlette 弃用警告。额外核对个人 SSH 账户隔离、嵌套工作区、子模块、包含方括号的路径以及只有复用信息的计划。未做两台真实设备、真实小组或真实云同步试用。下一步先验证真实切换成本，再增加分析粒度。

## 1. 产品判断与试用场景

优先服务同时维护多个仓库、经常更换电脑或编程助手的个人开发者。先让开发者自己用得上，再推广到小组协作。[四项目审计](../../handoff-comparison.md) 已说明跨设备传递摘要本身有成熟方案。值得验证的是换机后开发者能否知道哪份约定、哪条验收仍适用。

- **工位收工。** 用一个主任务保存进度，可附现有运行的 `plan.json`。默认不收集聊天、代码、文件正文或绝对目录。
- **回家接手。** 换智能体，按仓库来源、分支、主任务匹配交接。若代码已推进，按计划生成复核清单。若切到同名的另一个项目，结果为 `missing`。
- **两边都有工作。** 保留同一历史的不同后继，冲突交给人核对。即使只改了一行，也不能把两份冲突记录按时间覆盖。
- **下一轮多人协作。** 平台成员修改相册接口，恢复逻辑和验收成员获得针对性提示。具体责任人、通知及双方确认留在后续版本，本期仅标出任务。

## 2. 首版验收样例

GearLab 的四个工作包可以有不同执行顺序。下面只画实际交付依赖。

```text
album    Android 相册状态 ──→ resume 续跑逻辑 ──→ ui 结果展示
windows  Windows 输出规则     （独立任务）
```

| 变化 | 应看到的判断 |
|---|---|
| 只改 Android 相册实现 | album 直接命中，resume、ui 沿依赖受影响，windows 在声明范围内未受影响 |
| 删除或重命名被跟踪的文件 | 新旧两端都参与计算，文件已删除也能命中 |
| 合约没声明路径，或存在无人声明的改动 | 无法证明独立的任务标为 unknown，列出未覆盖数量 |
| 历史分叉、缺少提交或源端有未提交工作 | 保持 review，不把旧摘要交给新智能体，给出不可分析原因 |
| 交接存在两个版本或切换了仓库 | 维持 conflict 或 missing，禁止读取其他候选的图 |
| 没有绑定计划的旧交接 | 原有结果不变 |

**成功边界**　分析输出只用于安排复核。`unaffected` 只表示声明范围内没有命中，不代表测试通过。跨提交的整份交接仍是 `review`。禁止凭路径分析自动触发修改、重试、放行或写回验收结论。

## 3. 技术设计

1. 项目和任务身份继续由规范化 `origin`、分支、主任务名确定。交接目录在代码库外。根目录标识、客户端权限和操作系统隔离是三个不同问题。
2. 首次用 CLI 的 `handoff save --plan <file>` 显式绑定已有计划。使用 `app/projects.py` 写出的 `plan.json.tasks`，通过 `project_tree.expand_tasks` 恢复原始顺序。绝不使用 `_build_steps` 追加的串行边。格式示例见 [GearLab 计划](../../examples/gearlab-impact.json)。
3. 每个节点仅传递任务 ID、直接依赖、经作用域摘要处理的相对路径。`read_paths` 和 `write_paths` 同等重要。路径支持文件或目录，按完整分段匹配。使用大小写折叠，宁可多提醒。摘要可被猜测，交换目录仍需私有。计划标题、交付正文、描述和源码不进入投影。
4. 在 `handoff.saved` 内使用带图的版本 2，继续读取版本 1。后续保存沿用同一图，显式传新计划可替换。冲突候选有不同图时必须人工提供统一计划。事件版本摘要覆盖图。只有 CLI 允许提供本地文件路径，MCP 读取现有投影。
5. 仅在唯一交接、两端 Git 干净、提交不同且历史可核对时，比较两次提交的净变化。直接命中优先，随后沿 `needs` 传播。未命中且范围不足或依赖不明的节点标为 `unknown`。每项显示触发原因，不同步改动文件名。
6. 此阶段保留已有的 `ready / missing / review / conflict` 外层协议。影响报告在读取时重算，无副作用。Git 状态无法确认时保守退回人工复核。可通过省略 `--plan` 对新主任务使用原流程。

## 4. 交付步骤与验证

### T1　Git 版本比较

- [x] 在 `tests/test_handoff_git.py` 先验证前进、分叉、缺历史、改名、删除和特殊文件名。尚无实现时应失败。
- [x] 在 `app/handoff_git.py` 提供 `changed_paths(root, before, after)` 并共用只读 Git 调用。用完整 SHA 和 NUL 分隔的路径，不执行外部差异程序。
- [x] 运行 `python -m pytest -q tests/test_handoff_git.py`。改名的断言为 `set(paths) == {old_name, new_name}`。

### T2　任务图与影响传播

- [x] 在 `tests/test_handoff_impact.py` 先写四节点用例，覆盖未声明范围、未覆盖路径、目录边界和不合法依赖。
- [x] 在 `app/handoff_impact.py` 实现 `project_tasks(plan, scope)` 和 `analyze(graph, scope, changes)`。把下面的状态断言变成回归测试。
- [x] 运行 `python -m pytest -q tests/test_handoff_impact.py`，同时确保交接图没有原始路径或任务说明。

```python
report = analyze(project_tasks(plan, scope), scope, ["flutter_app/lib/platform/android_app_platform.dart"])
assert {row["id"]: row["status"] for row in report["tasks"]} == {
    "album": "direct", "windows": "unaffected", "resume": "downstream", "ui": "downstream"
}
```

### T3　接入交接与客户端

- [x] 在 `tests/test_handoff.py` 建临时仓库，先保存再推进提交，断言 `status == "review"`、`"notes" not in result`、`"impact" in result`。
- [x] 修改 `app/main.py` 和 `app/handoff.py`，添加可选计划绑定和版本校验。检查旧版本兼容性、图继承、混合冲突、缺少历史与脏工作区。
- [x] 用 `agenttree_handoff` 的 `resume` 在同一个提交上与 CLI 对照。拒绝 MCP 传入任意文件路径。
- [x] 运行 `python -m pytest -q tests/test_handoff.py tests/test_extension_mcp.py tests/test_packaging.py`。

### T4　可试用的文档与交付

- [x] 更新 `README.md`、`docs/task-handoff.md` 和 `skills/agent-tree/SKILL.md`，加入最短复现实例与判断边界。不要用生产仓库制造变更。
- [x] 用临时仓库回放四节点场景，验证不同项目不会泄露任务图。
- [x] 在仓库根执行 `python -m pytest tests -q` 和 `git diff --check`，记录测试环境、跳过项与未验证的限制。

## 5. 后续路线与停止条件

| 阶段 | 交付物 | 进入下一阶段的证据 |
|---|---|---|
| 当前迭代 | 同一任务在两端可核对版本，定位工作包 | 本文验收矩阵通过，可由 CLI 与 MCP 重现 |
| 两项目真人试用 | 在真实设备切换 GearLab 和另一个项目，对照现有手工交接 | 提议每种流程各做 5 次。记录恢复到第一次有效修改的耗时、漏报和误报。出现任何跨项目正文泄露，优先修隔离 |
| 有针对性的记忆与验收 | 将任务、约定、验收例逐项绑定，按证据标记过期 | 用同一批变更比较路径规则和符号依赖。仅在实测减少误报且不增加漏报时接入 CodeGraph。已确认决策才考虑写入 Synapse |
| 多环境与小组 | 独立工作目录、按项目授权的工具和运行环境、成员认领与确认 | 验证两个并行任务互不覆盖，换机后不会双写。单独测试文件、进程、凭据边界，工作树本身不提供完整沙箱 |

若真实痛点主要是文件传输，先复用现有同步工具。若维护任务范围的时间超过减少的重复解释和返工，暂停扩张，改进自动提取和轻量交接。暂缓增加模型路由、云端记忆服务和通用任务看板。
