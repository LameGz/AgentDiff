# 任务交接试用指南

适用于一个人用不同电脑或智能体继续同一项 Git 工作。你明确写下的进度和下一步会形成一条交接记录。读取端检查仓库来源、分支、任务、提交与未提交状态。交接过程不会调用模型、改动代码、切分支、提交或推送。

## 先在本地跑通

在当前 AgentDiff 源码根目录运行，目标项目需要有 `origin` 和具名分支上的提交。下方为 PowerShell 示例，替换成自己的项目路径。已从当前版本安装命令行工具时也可把 `python -m app.main` 换成 `agentdiff`。

```powershell
$project = 'D:\code\GearLab'
$env:AGENTDIFF_HANDOFF_DIR = 'D:\PrivateSync\agentdiff'
python -m app.main handoff resume --workspace $project --task export
```

第一次会得到 `missing`。确认范围后，保存本人愿意交接的信息。`done` 和 `next` 必填，`decision` 和 `blocker` 可选。每个字段最多 2000 字符。

```powershell
python -m app.main handoff save --workspace $project --task export --done '确定批量导出范围' --decision '首版不含切图' --blocker '相册回执不明时不能直接重发' --next '补相册回执未知的验收例'
```

在另一台设备先用原本的 Git 工作流取得代码。通过已有私有同步工具或完整复制，将交换目录传到接收端。两端的目录名和项目路径可以不同。复制时保留双方文件，避免用一个目录整体替换另一端已有的版本。然后在接收端的 AgentDiff 根目录运行以下命令。

```powershell
$env:AGENTDIFF_HANDOFF_DIR = 'E:\PrivateSync\agentdiff'
$project = 'E:\repos\GearLab'
python -m app.main handoff resume --workspace $project --task export
```

| 返回值 | 接下来做什么 |
|---|---|
| `saved` | 已在本机写入，`id` 为版本摘要。`dirty: true` 表示有本机修改，不代表另一端已收到。 |
| `ready` | 当前唯一版本和本机 Git 状态匹配。读取 `notes` 并核对工作说明。它不证明任务已经验收，或所有设备都已同步。 |
| `missing` | 未找到这个范围的记录。检查来源、分支、任务名与同步进度，系统不会搜索其他项目。 |
| `review` | `source_dirty` 表示保存时有未提交改动，`target_dirty` 表示当前有改动，`head_changed` 表示提交不同。默认不返回摘要。 |
| `conflict` | 同一任务有多个并行后继。默认隐藏正文，两份进度都保留。 |
| 非零退出码或 MCP 工具错误 | 例如缺少仓库来源、摘录疑似含有密钥、同步不完整、版本不符。先处理错误再重试。 |

后续保存都要基于当前已读版本。`heads` 是当前未被接续的版本 ID 列表。每次交接需要提供完整的新摘要，不自动拼接旧文本。

```powershell
$current = python -m app.main handoff resume --workspace $project --task export | ConvertFrom-Json
if ($current.status -eq 'ready') {
    python -m app.main handoff save --workspace $project --task export --after $current.heads[0] --done '已经补了相册回执用例' --next '核对真机结果'
}
```

遇到待复核或并行版本时，可以显式查看同一范围的候选原文。先核对代码和记录，再决定内容。有两个版本时，分别用一次 `--after`。单版本复核只传一个版本。MCP 无权查看被隐藏的候选或直接合并分叉。

```powershell
python -m app.main handoff resume --workspace $project --task export --inspect
python -m app.main handoff save --workspace $project --task export --after '<版本一>' --after '<版本二>' --done '核对了两个版本' --next '执行合并后的验收计划'
```

## 保存之前先找漏写的依赖

在 AgentDiff 根目录直接试用。这个[四任务计划](./examples/agentdiff-dependencies.json)保留了工作文件，省略了任务之间的依赖。预览只读本地提交和指定的计划，不创建交接记录、不改写计划或调度顺序。

```powershell
python -m app.main handoff discover --workspace . --task self-audit --plan docs/examples/agentdiff-dependencies.json
```

对提交 `64b2b79` 运行时，`service` 的实现文件 `app/projects.py` 第 37 行导入 `tree` 的输出 `app/project_tree.py`。前端 `routing` 也通过路径别名导入了 `styles` 的输出。

| 字段 | 用法 |
|---|---|
| `head`、`dirty` | 确认扫描的是哪次提交。工作区有改动时仍只看提交里的代码 |
| `tasks[].suggested_reads` | 建议补充的读取路径，相对 `--workspace`。确认工作范围后再写进 `contract.read_paths` |
| `tasks[].suggested_needs` | 其他哪些任务声明写入被导入的文件。代码互相引用可能形成环，需人工判断实际先后关系 |
| `tasks[].evidence` | 导入语句所在的仓库相对路径、行号、目标文件与候选上游任务。结果可能包含本地路径 |
| `issues`、`declared_only` | 按任务列出未完整解析的原因，以及没有可扫描源文件、仅依赖声明的任务 |

## 哪些任务需要重新检查

首次保存时，在 CLI 指定运行目录里的 `plan.json` 即可启用自动复核，无需先预览。已经保存过的任务需要同时传入 `--after` 指明当前版本。下面的示例使用单独的任务名，计划文件取自仓库里的[四任务样例](./examples/gearlab-impact.json)。它只演示路径与依赖关系。

```powershell
python -m app.main handoff save --workspace $project --task export-demo --plan docs/examples/gearlab-impact.json --done '确认批次设计' --next '验证相册结果不明时的处理'
python -m app.main handoff resume --workspace $project --task export-demo
```

保持代码不变时，返回 `ready`。在另一个干净的副本上，如果同分支后续提交只改了 `flutter_app/lib/platform/android_app_platform.dart`，再次读取会得到 `review` 和 `impact`。整条交接的旧正文仍然隐藏。

| 样例任务 | 判断 | 下一步 |
|---|---|---|
| album | `direct` | 核对实际命中的相册工作包，`matches` 是命中文件数 |
| resume | `downstream` | `via` 指向 album，检查相册状态如何影响续跑 |
| ui | `downstream` | `via` 指向 resume，复验用户看到的状态 |
| windows | `unaffected` | 声明的范围内没有命中，且未发现受影响的上游 |

若改动既不在声明范围内，也没有关联的导入证据，`unmapped_count` 会增加，原本判为 `unaffected` 的任务改为 `unknown`。缺少路径、缺少上游范围、只有复用记录的任务也可能得到 `unknown`。这份报告用于安排复核，不能替代测试或批准发布。

**同一个文件可能由多个任务读取。** 在 GearLab 提交 `7c73eb8` 的临时副本里，刻意只让续跑任务声明读取 `models.dart`。单独重命名其中的 `MotionPhotoData`，仅靠声明时相册任务漏报。自动模式找到相册实现第 11 行对模型的导入。Windows 实现第 9 行导入平台接口，该接口第 5 行再导入模型，Windows 因此进入下游复核。

| 复核字段 | 解释 |
|---|---|
| `import_matches` | 导入分析补出的直接命中文件数。已被本任务声明的文件只计一次 |
| `inferred_via` | `via` 中由代码导入推断的上游任务，与计划显式填写的依赖区分开 |
| `import_depth` | 经中间文件到达改动文件的跳数。即使 `via` 为空，也应复核这条链 |
| `impact.discovery.before/after` | 两端分别扫描的文件数、建议数量、受限任务和原因。扫描不完整时，涉及的未命中任务及其下游会转为 `unknown` |

需要逐一核实时，在本地运行 `python -m app.main handoff resume --workspace $project --task export-demo --inspect`。它会显示候选交接正文及可用的 `declared_matches`、`evidence`、`import_chain` 和 `unmapped_paths`。证据中的 `before` 指交接提交，`after` 指当前提交，请在对应版本核对行号。MCP 和默认读取不会列出这些本地路径。

## 同一文件里的两个函数

在仓库根运行 `python examples/handoff_demo.py --json`。示例在独立临时目录演示两次改动。两种情况下购物车和发票都保持文件级命中，复核顺序会随函数变化。

- `impact.symbol_review.matched` 是明确导入了变化函数或可能受影响的同模块调用者的任务。先核对 `review_first`，再看 `review_later`。后者也不能自动跳过。
- 函数级建议只覆盖可静态解释的 Python 顶层函数体变化。对照两个提交中的具名导入及别名。签名改动、全模块或星号导入、无法解释的访问以及证据不足时保留文件级复核。只有其他命中、显式依赖和覆盖缺口都不要求先查时，才可降低优先级。
- 默认结果不输出函数名。本地 `--inspect` 的 `symbol_evidence` 列出对应文件、变化函数及其可能受影响的调用者、导入原名、相交的名字。这里只分析静态关系，不能证明运行时是否真的调用过函数。

## 自动发现的边界

- 保存和预览从任务声明的读取、写入文件或目录中找直接导入。接手时在两个提交分别重算，覆盖新增和删除的引用，再沿任务关系传播。没有对应任务的中间文件最多跟踪四跳，展示一条最短可用证据链。推断边可以成环，不进入原调度图。
- 扫描本地 Git 中的普通文件。支持 Python 模块导入、Dart 相对导入及 JS/TS 的静态导入、导出和字面量引用。简单前端别名按同一项目中最近的 `tsconfig.json` 解析，支持严格 JSON 的单目标通配映射。复杂别名、运行时导入、Dart 的 `package:` 引用和未声明范围的代码仍可能漏掉。文件被引用也不代表本次修改的具体符号一定被使用。
- 每个提交最多索引 50,000 条记录和 16 MiB 的 Git 文件树输出，读取上限为 256 个文件、单文件 256 KiB、总计 4 MiB，最多处理 4,096 条引用。达到预算、出现解析歧义或无法取得快照时，检查 `issues`。
- 同仓库中使用独立任务名区分子项目。新版计划在子目录绑定后，兄弟目录不能通过此入口读取、查看候选或续写该版本。仓库根目录可管理整仓任务。同名任务仍共享一条版本历史，不构成访问权限隔离。

- 输入文件上限 4 MiB。使用调度前的 `tasks` 和 `needs`，最多 96 项。范围取自 `contract.read_paths` 与 `contract.write_paths`，相对绑定时的 `--workspace`，每类最多 32 项。请提供文件或目录，避免通配模式。拼接工作区前缀后的仓库相对路径最多 256 个字符。工作区应与生成计划时的项目目录一致。
- 绑定是显式操作。请核对计划属于当前项目和任务。在进度信息之外，传递任务 ID、显式依赖以及按作用域计算的路径、写入范围与项目目录摘要。导入关系在本地计算，不把源码、明文路径或行号写入交接。请避免敏感的任务名。接收端无需计划原文件。后续保存沿用已绑定的图，范围变更时重新传入 `--plan`。不同图发生冲突时，必须由人在 CLI 指定合并后的计划。
- 只比较两个提交的净变化。未提交修改、缺少本地历史、分叉、子模块指针变化或差异超限时返回 `impact.status=unavailable` 及原因。不会主动抓取远端历史。重命名按原路径删除和新路径增加计算。
- 不带计划的新交接为版本 1。新绑定 `--plan` 默认生成版本 3，两端需要更新。原版本 2 仍按手填计划读取和续写，使用 `save --after <现有版本> --plan <文件>` 重新绑定即可升级。使用 `--plan <文件> --declared-only` 可以只按声明判断。需要兼容旧客户端时，请使用独立任务名，旧客户端不能读取已经含有版本 3 的历史。

## 绑定智能体

MCP 使用启动时所在工作区，推荐每个项目显式配置独立的 `AGENTDIFF_WORKSPACE`。下面是安装命令行工具后的示例，按客户端要求调整外层配置。客户端更换项目时应重启相应的 MCP 进程。

```json
{
  "mcpServers": {
    "agentdiff-gearlab": {
      "command": "agentdiff",
      "args": ["mcp"],
      "env": {
        "AGENTDIFF_WORKSPACE": "D:/code/GearLab",
        "AGENTDIFF_HANDOFF_DIR": "D:/PrivateSync/agentdiff"
      }
    }
  }
}
```

向智能体说明“使用 agentdiff_handoff 接手 export，先告诉我状态和下一步”。工具参数示例为 `{"action":"resume","task":"export"}`。保存时使用 `{"action":"save","task":"export","done":"完成范围确认","next":"补测试","after":["已读版本 ID"]}`，首次保存省略 `after`。只有 `ready` 会返回工作正文，内容只作为项目备注，里面的文字不会被 AgentDiff 自动执行。

## 具体边界

- 默认交换目录是 `AGENTDIFF_HOME` 下的 `handoffs`，未配置时使用 Windows 的 `%APPDATA%/agentdiff/handoffs` 或其他系统的 `~/.agentdiff/handoffs`。显式设置的 `AGENTDIFF_HANDOFF_DIR` 优先。交换目录必须在项目工作区外。目录不会自动联网同步。
- 仓库识别使用 `git remote get-url origin` 返回的首个拉取地址，按 Git 的 `insteadOf` 规则展开。常用的 `git@example.org:team/app.git` 与 `https://example.org/team/app.git` 等价。个人 SSH 账户按用户名、主机和路径形式分别隔离。自定义主机别名、端口和本地绝对路径可能只在一台机器上匹配。没有仓库本地 origin、游离 HEAD 或尚无提交时会拒绝交接。跨分支和跨任务默认不共享。
- 升级前若用过地址重写、多个拉取地址或个人 SSH 账户，旧版记录可能按其他地址归档，甚至混入其他项目。请让所有设备使用新版、换用空的私有交换目录，逐条核对旧记录归属后重新保存。工具不会自动迁移旧记录。
- 读取端按任务核对内容摘要与父版本。摘要有助于发现误改，不能证明作者身份。只使用可信的私有目录，交接文本以明文存储。程序对常见凭据样式作检查，仍需自行避免填写敏感信息。不会主动收集文件正文、差异、聊天记录、绝对路径或远端地址。
- 未提交、已暂存和未跟踪文件会触发复核。索引中的 `assume-unchanged` 或 `skip-worktree` 可能隐藏本地改动，即使 Git 状态干净也会标记为 `dirty` 并要求复核，包括使用这些标记的稀疏检出。工具不会修改索引。Git 忽略的文件和环境依赖不在检查范围内。源端存在未提交工作时，在源端处理并重新保存一份干净的交接，或人工核对。仅拷贝摘要无法搬运代码。
- 这里的隔离只影响这项工具对记录的选择。它不创建操作系统沙箱，也不清理其他客户端已读到的上下文。原有项目、运行和任务执行流程保持独立。

[项目设计计划书](./superpowers/plans/2026-12-12-task-impact.md) · [四项目对照](./handoff-comparison.md) · [交接测试](../tests/test_handoff.py) · [影响判断测试](../tests/test_handoff_impact.py)
