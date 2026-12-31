# AgentDiff

**自动发现不同智能体对同一项目的理解分歧。**

<p align="center">
  <img src="docs/assets/agentdiff.svg" width="100%" alt="AgentDiff。相册回执丢失时，两个智能体一个打算暂停，一个准备重试。">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-18755F?style=flat-square" alt="MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.10%2B-245F93?style=flat-square" alt="Python 3.10+"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/dependencies-zero%20(stdlib)-0F766E?style=flat-square" alt="Zero runtime dependencies"></a>
  <a href="docs/team.md"><img src="https://img.shields.io/badge/local-CLI%20%2B%20stdio%20MCP-143A38?style=flat-square" alt="CLI and stdio MCP"></a>
  <a href="https://github.com/LameGz/AgentDiff/actions/workflows/test.yml"><img src="https://github.com/LameGz/AgentDiff/actions/workflows/test.yml/badge.svg?branch=main" alt="Tests and packaging"></a>
</p>

<p align="center">
  <b>一个人带几个 AI 写代码，或者小团队共同维护一个项目：</b><br>
  改完代码零配置看影响面、抓测试削弱与多 worktree 碰撞；让已验证的成果与 Spec 条目在源码变化后自动过期；<br>
  脏工作区也能一键换窗口 / 换 AI 接着干。需要多人对齐时，离线比对独立审计分歧并用 Git 协调分工与验收。<br>
  纯 Python 3.10+ 标准库，零外部依赖，本地 CLI + stdio MCP 开箱即用。
</p>

<p align="center">
  <a href="#日常三板斧零配置即用">日常三板斧</a> ·
  <a href="#为什么做它">为什么做它</a> ·
  <a href="#认知分歧自动发现">认知分歧自动发现</a> ·
  <a href="#跑一次五人协作">五人演示</a> ·
  <a href="#只有一个人装也能用吗">从一个人开始</a> ·
  <a href="docs/team.md">协作指南</a> ·
  <a href="README.en.md">English</a>
</p>

## 日常三板斧（零配置即用）

无需写 `plan.json`，无需启动后台服务，进入任意 Git 项目就能直接用：

```sh
# 1. AI 改完代码后立刻体检：反向影响面 + 未验证测试 + 删改断言告警 + 同机多 worktree 碰撞
agentdiff check

# 2. 跑通测试并记入可自动过期的本地验证账本（可选绑定 SPEC.md 验收行）
agentdiff verify --spec SPEC.md:18 -- pytest tests/test_audit_match.py

# 3. 写到一半（哪怕工作区是脏的）换窗口 / 换模型：保存现场或 10 秒接着干
agentdiff continue save --done "已修复分组漏报" --next "补全三报告回归测试"
agentdiff continue show
```

通过本地 stdio MCP（`agentdiff mcp`），宿主 AI 客户端可直接调用 `agentdiff_check`（只读）和 `agentdiff_continue`，做到改完自动体检、换窗口自动交接，同时保持 MCP 绝不执行任意 shell 命令的安全边界。

## 为什么做它

五个人坐在同一间办公室，拉了同一个提交，要做一个支持中断恢复的相册导出功能。林岚的智能体负责写入照片，陈默的智能体负责恢复队列。

**照片已经存好了，手机却没收到成功回执。重启以后，要不要再写一次？**

林岚担心重复保存，打算先暂停。陈默的智能体记得上个项目遇到超时就重试，准备照做。一个改 `album.py`，一个改 `resume.py`。Git 能顺利合并，用户的相册里却可能多出一张照片。

`git diff` 能看出代码改了什么。**AgentDiff 让你在动手前就看见，大家对同一份代码的理解差在哪。**

## 认知分歧自动发现

让每个智能体独立写一份 Markdown。用自己的话描述判断，尽量附上文件和行号。

| 林岚的报告 | 陈默的报告 | AgentDiff 找到了什么 |
| --- | --- | --- |
| 没收到回执时，队列先暂停，等待人工确认 | 响应丢失时会自动重试 | **分歧** · 回执未知时是否自动重试。涉及相册和恢复队列，下游是界面 |
| 默认超时为 3 秒 | Timeout is 3000 ms | **共识** · 换算后是同一个值 |
| `MAX_JOBS=4` | `MAX_JOBS=7` | **分歧** · 两人都引用了同一行，只有 4 与该行常量一致 |

许宁只写了界面行为。她在以上三个问题上都显示为**未表态**。报告保留原话、来源和缺少的证据。两个人说法一致，也要通过验收才能确认。

默认规则离线覆盖常见中英文陈述（条件重试、重启恢复、持久化、数值/时间单位、返回值、范围开关等），并自动提示共同引用位置。需要跨表述同义归并时，可让现有智能体提出 `interpretation`（逐条校验原话与快照）或显式指定 `--provider`。

安装后，在有 Git 提交的目标项目里运行。两份报告可以放在项目外。

```sh
agentdiff team compare ../lin.md ../chen.md --format html --output ../audit.html
```

默认离线，不启服务，不读私人聊天。没有计划也能比较。有共享计划时，把报告放进 `TEAM/audits/`，运行 `agentdiff team brief` 就能看到分歧、相关负责人和下游任务。团队确认后，再把结论写进[五人计划](docs/examples/team-five.json)或更新记录。

[报告写法、证据校验和可选语义分析](docs/audit-comparison.md) · [三份模拟报告](examples/audit_demo.py)

## 跑一次五人协作

准备 Git 和 Python 3.10+，零第三方运行时依赖即可直接安装运行。先打开 `audit.html` 查看上表的原始分歧，再打开 `team.html` 走一遍[五人协作的五个阶段](examples/team_demo.py)。

```sh
git clone https://github.com/LameGz/AgentDiff.git
cd AgentDiff
python -m pip install -e .
python examples/audit_demo.py --html audit.html
python examples/team_demo.py --html team.html
```

| 团队做了什么 | 谁可以继续 |
| --- | --- |
| 林岚先在自己电脑上整理五个人的计划 | 相册和恢复队列对回执有分歧。周航和叶青可以先做各自的任务 |
| 团队约定暂停。陈默没装工具，提交一份 Markdown 表示同意 | 林岚可以开工，陈默等相册验收 |
| 林岚跑完检查并提交证据 | 相册进入待验收，恢复队列继续等 |
| 叶青独立重跑检查并验收 | 陈默可以做恢复队列，许宁等恢复队列 |
| 许宁只用 Git 把相册回执从 `unknown` 改成 `pending` | 林岚直接复核，陈默和许宁检查下游。周航和叶青的任务仍可推进 |

演示在临时仓库模拟五位开发者，实际运行 Git 和 Python 检查。它不调用模型，也不访问真实相册。[查看演示断言](tests/test_team_walkthrough.py) · [两条分支同时认领同一任务的测试](tests/test_team_git_merge.py)

## 只有一个人装也能用吗

| 谁在用 | 怎么协作 |
| --- | --- |
| 只有我 | 在本地比较收到的报告。也能自己设定关注的路径，拉取队友的普通提交后查看影响 |
| 队友在用，我没装 | 打开 HTML 或 `TEAM/README.md`。照常提交代码，在 `TEAM/audits/` 写独立审计或在 `TEAM/updates/` 记录进展 |
| 大家都用 | 各自的智能体通过只读 MCP `agentdiff_team` 读取同一份共享计划。按负责人查任务，分别提交更新，独立验收 |

在已有提交的目标仓库里试一下。把路径换成自己负责的文件或目录。

```sh
agentdiff team init --goal "恢复导出时不重复写入" --watch src/album.py --owner 林岚
agentdiff team brief
```

多人项目可用 `team init --plan <计划文件>` 代替上面的单任务初始化。默认计划留在当前工作区的 Git 目录。检查计划内容后，用 `team share` 在工作树生成 `TEAM/`，再按原有 Git 流程提交。**私人更新不会随计划一起复制。** 尚未共享的讨论、队友本地的修改、未明确说出的假设，工具都看不到。

[从个人试用到团队验收](docs/team.md) · [现有开源项目的启发与取舍](docs/team-research.md)

## 一项任务交给另一个智能体

同一个人换设备，或者队友接手一半的任务时，还可以单独使用 [Git 任务交接](docs/task-handoff.md)。执行 `python examples/handoff_demo.py`，可以观察接手时怎么安排复核顺序。

示例里，两个智能体分别维护 `cart.py` 和 `invoice.py`。它们都从 `billing.py` 导入函数。我们保持交接计划不变，只换一次修改的位置。

| 接手时看到的情况 | AgentDiff 的判断 | 接下来做什么 |
| --- | --- | --- |
| 换了目录，还是同一个提交 | `ready` | 读取上次确认的进度和下一步 |
| 目录同名，实际来自另一个项目 | `missing` | 不返回原项目的任务记录 |
| 只改了 `price()` 的函数体 | `review` | 先查购物车，再查发票 |
| 只改了 `receipt()` 的函数体 | `review` | 先查发票，再查购物车 |

两次改动都会触发复核。**后查的任务仍在清单里。** 你可以查看[示例的自动化断言](tests/test_handoff_walkthrough.py)，或加上 `--json` 读取完整分组。

<details>
<summary>哪些情况下能分到函数这一层？</summary>

当 Python 模块只有可识别的顶层函数体发生变化，且使用方通过明确的 `from … import …` 引用了函数，AgentDiff 会比较新旧语法树，追踪模块内可能受影响的调用者。别名按原名核对。接口签名变化、类定义、装饰器、通配导入、动态访问或其他证据不足的情况保留文件级判断。显式任务依赖、其他命中和未覆盖的改动也会影响复核顺序。

[`review_first` 和 `review_later` 的实现](app/handoff_priority.py) · [函数分析用例](tests/test_handoff_symbols.py)
</details>

## 它怎么找到漏掉的任务

拿 AgentDiff 自己试一次。我们写了一份[四任务计划](docs/examples/agentdiff-dependencies.json)，只填每个任务负责的文件，故意把上游任务留空。

```sh
python -m app.main handoff discover --workspace . --task self-audit --plan docs/examples/agentdiff-dependencies.json
```

运行这条命令只会读取计划和 Git 提交里的代码。你可以对着源码核实两条建议。

| 哪个任务 | 在哪里发现依赖 | 建议补上谁 |
| --- | --- | --- |
| 审计来源核验 `sources` | [audit_sources.py](app/audit_sources.py) 导入了共享摘要、路径与凭据过滤工具 | 维护 [core_utils.py](app/core_utils.py) 的 `utils` |
| 审计视图渲染 `audit-view` | [audit_render.py](app/audit_render.py) 导入了 HTML/Markdown 转义函数 | 维护 [team_render.py](app/team_render.py) 的 `render` |

`suggested_reads` 列出可能漏填的读取路径，`suggested_needs` 列出候选上游，`evidence` 给出文件和行号。导入关系有时是双向的，实际分工仍由团队确认。

### 漏了一层中间文件，能找到吗？

在一次 GearLab 导出功能的离线实验里，我们用 46 个 Dart 源文件模拟换机，只在定义处重命名 `MotionPhotoData`。计划只写了续跑任务会读模型文件。按声明看，修改的文件已经有人负责，未匹配文件数为零。

实际还有一条容易漏掉的路径。

```text
Windows 导出实现
  └─ 第 9 行导入平台接口
       └─ 第 5 行导入 models.dart
            └─ 这里定义了 MotionPhotoData
```

| 工作包 | 只看手填计划 | 加入静态引用 |
| --- | --- | --- |
| Android 相册 | 未命中 | 直接复核 |
| Windows 导出 | 未命中 | 下游复核，经过两次导入 |
| 导出续跑 | 直接复核 | 直接复核 |
| 导出界面 | 下游复核 | 直接复核 |

这是一次受控改动。Dart 在这里按文件引用判断，不能据此断言四处都发生了故障。仓库内有[同类的间接引用回归测试](tests/test_handoff_discovery.py)，覆盖中间文件、循环引用和文件删除。

## 在自己的项目里交接单个任务

安装后进入目标 Git 仓库。需要有 `origin`、具名分支和至少一次提交。挑一个两端都认识的任务名，保存你愿意交接的内容。

```sh
agentdiff handoff save --task export --done "批量导出已能断点继续" --next "核对相册回执未知时会不会重复写入"
```

如果有任务计划，在保存时追加 `--plan <plan.json>`，接手时才能定位到具体工作包。计划可以参考[这个样例](docs/examples/gearlab-impact.json)。只写进度也能交接。

**换电脑时，代码和记录分开传。** 用原来的 Git 流程同步代码。用可信的私有同步工具完整复制交接目录，两端的 `AGENTDIFF_HANDOFF_DIR` 可以指向不同的本地路径。换智能体但仍在同一台机器时，可以共用同一个目录。

```sh
agentdiff handoff resume --task export
```

- **`ready`** 才返回可接续的摘要。继续保存时，用 `--after` 指明刚读到的版本。
- **`review`** 表示提交不同或工作区不干净。先看 `impact`，需要路径和行号时在本地追加 `--inspect`。该选项也会显示候选正文。
- **`conflict`** 表示两端各自推进过。两份记录都会留下，核对后再合并。
- **`missing`** 表示当前范围没有交接。检查任务名、分支和同步进度。

<details>
<summary>让另一个智能体通过本地 MCP 接手</summary>

在目标仓库启动 `agentdiff mcp`，或显式配置 `AGENTDIFF_WORKSPACE`。纯本地 stdio 进程，不启动 HTTP 服务，仅提供 `agentdiff_team`（只读）和 `agentdiff_handoff` 两个工具。

```json
{"action":"resume","task":"export"}
```

MCP 只在启动时绑定的工作区内操作。计划路径、候选原文查看和可选模型调用留在本地 CLI。[客户端配置与冲突处理](docs/task-handoff.md)
</details>

## 个人交接记录放在哪里

交接目录默认位于 Windows 的 `%APPDATA%/agentdiff/handoffs`，其他系统的 `~/.agentdiff/handoffs`。摘要以明文保存，别写入密钥。交接事件保存提交标识和任务范围摘要，代码、完整对话和本地文件路径不会由扫描器写入事件。它不会替你上传或同步文件。

多项目隔离靠仓库、分支和任务匹配。工具不能替代系统沙箱，也无法清除智能体已经读过的内容。改用其他客户端前，请核对绑定目录。不同子项目建议使用独立任务名。

## 文档

| 你想做什么 | 从这里开始 |
| --- | --- |
| 对比多份审计、发现分歧、核实证据 | [审计指南](docs/audit-comparison.md) · [离线演示](examples/audit_demo.py) |
| 同项目协作、处理并行更新、独立验收 | [团队指南](docs/team.md) · [五人计划](docs/examples/team-five.json) |
| 配置交接、排查冲突、升级旧记录 | [操作指南](docs/task-handoff.md) |
| 接入自己的编程助手（CLI 与纯本地 MCP） | [Agent 接入协议](skills/agentdiff/SKILL.md) |
| 从旧版升级，保留原来的命令和记录 | [迁移指南](docs/migration.md) |
| 了解本地隔离和其他方案的取舍 | [四个项目对照](docs/handoff-comparison.md) |
| 看最新变化或提交问题 | [更新日志](CHANGELOG.md) · [Issues](https://github.com/LameGz/AgentDiff/issues) |

## 致谢

感谢 [Synapse](https://github.com/LameGz/synapse-graph-skills) 用可复现实验讲清工程经验的写法。[MIT 许可证](LICENSE)
