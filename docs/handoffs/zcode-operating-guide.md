# zCode × Codex 协作注意手册

配套：[2026-10-20 项目交接](2026-10-20-zcode.md)。此手册给协作者执行工作时使用，不包含供应商密钥。

## 1. 分工与认领

建议 zCode 负责已认领范围的实现、离线回归和证据整理，Codex 负责需求边界、独立审计和集成复核；用户决定产品优先级。此为建议分工，尚不代表 zCode 已收到任务或开始工作。

开工先写一条认领记录：任务、基线 commit、允许改动路径、接口变化、验收方式、是否有真实调用和本轮预算。在 PR 描述或双方共享的任务记录里保持最新；不要记录任何密钥。

并行协作使用独立分支和独立 checkout/worktree。不要两位协作者同时写同一个目录中的同一批文件，尤其 `app/projects.py`、`app/router.py`、README 和前端事件契约。发现交叉先协调文件归属，再继续其他独立工作。提交只包含自己认领的改动。

## 2. 拉取与启动

已验证开发环境为 Python 3.12、Node.js 22、Git；包元数据最低 Python 为 3.10，未把所有版本都作为本轮测试矩阵。

新机器示例（先确保私有仓库权限）：

```bash
git clone https://github.com/LameGz/agent-tree.git
cd agent-tree
git fetch origin
git status --short
git log -5 --oneline
```

检查 [PR #4](https://github.com/LameGz/agent-tree/pull/4) 是否已合并。若尚未合并且功能分支存在，可从该分支建自己的工作分支；以下 `zcode/fix-incremental-reuse` 是建议的新分支名，不是已存在分支：

```bash
git switch -c zcode/fix-incremental-reuse origin/feat/jev-adaptive-pool
python -m venv .venv
```

Windows PowerShell：`.venv\Scripts\Activate.ps1`；macOS/Linux：`source .venv/bin/activate`。然后：

```bash
python -m pip install -e . pytest httpx
cd web
npm ci
npm run build
cd ..
python -m app.main serve --no-browser --port 18096
```

浏览器访问 http://127.0.0.1:18096/ ，配置检查为 http://127.0.0.1:18096/api/setup 。端口占用时选空闲端口，不中断已有服务。旧聊天中的 `18112` 是另一轮本地实例端口，不能当作长期在线地址或公开部署。

只有 Python 服务时可能看到内置简版界面；完整工作台需要前端构建。项目模式还需要可用 API 规划/审查通道与 CLI 实现通道，OpenCode 需要单独安装和配置。新克隆不会包含用户本机模型池、运行数据和供应商授权。

安装态可通过 `AGENT_TREE_HOME`、`AGENT_TREE_DATA`、`AGENT_TREE_CONFIG` 指向专用环境。先读 [README](../../README.md) 和相关实现，测试时不要无意指向用户正在使用的生产目录。

## 3. 必须遵守的实现边界

- 先读根 [AGENTS.md](../../AGENTS.md) 和所改区域指南/模块 docstring；前端还读 [web/AGENTS.md](../../web/AGENTS.md)。
- 先写事件事实，再做 UI 投影。以运行事件和最终 `project.acceptance.recorded` 判断交付，不依赖短暂内存状态、worker 的 PASS 或一次轮询。
- 新机制放在聚焦模块、执行器或插件；避免继续扩大核心 `app/orchestrator.py`。
- API 规划/协调/审查，CLI 实现。不得为了跑通而开启可写审查兜底。
- Jev 故障按既定规则回退并记录来源；fail-open 不得绕过确定性风险拦截。Jev 不能把 blocked 放松。
- 取消后不派发新尝试。没有工作区隔离前，项目共享目录保持串行写入。
- 增量复用先验证已验收来源、版本、路径和当前哈希；不因模型生成错误而放宽安全条件。禁止把被拒计划改一下后覆盖原始失败证据。
- 前端事件走 `types.ts` 契约，网络走 `api.ts`；新增事件还要检查 SSE 命名事件订阅、重连和旧 run 隔离。

## 4. 密钥、供应商和费用

供应商密钥只使用用户授权的本地凭据或环境变量；常见配置名包括 `ZAI_API_KEY`、`COMMANDCODE_API_KEY`、`OPENROUTER_API_KEY`、`OPENCODE_API_KEY`、`JEVMODEL_API_KEY`、`JEV_BASE_URL`、`JEV_MODEL`，以实际通道配置为准。变量名称不代表该机器已配置或该账户有权限。

| 服务 | 接口参考；接手时核对账户及协议 |
|---|---|
| BigModel 国内 | `https://open.bigmodel.cn/api/paas/v4` |
| Command Go / Command Code | `https://api.commandcode.ai/provider/v1/chat/completions`；另有 `/responses`、`/messages`、`/models`、`/systemone`，这些路径同属 `/provider/v1` |
| OpenRouter | `https://openrouter.ai/api/v1` |
| OpenCode | 本地 CLI 执行层；所选 provider/model 和原生认证单独配置，不能把 CLI 名当作一种模型 |

禁止把密钥写入代码、文档、测试 fixture、命令行参数、给模型的任务文本、截图和公开日志。不要整份打印环境、配置或凭据文件；确认“字段存在/配置可用”即可。提交前检查显式暂存文件，别用 `git add .` 顺带提交本地材料。

官方生成模型能力、代理渠道能力、账户权限、额度和价格分别验证。目录有 Haiku 不代表该账户可用；曾有真实 `MODEL_NOT_IN_PLAN`，不要自行升级套餐。

费率是通道级事实，必须有日期、币种、每百万 Token 单位、缓存及阶梯条件。价目页、第三方榜单和实际账单分列。未知价不算免费，缺失用量不补零，免费声明也不表示无限配额或永久活动。

当前路由已知费用字段只处理 USD；先导实验用固定除数 7 把 CNY 作内部比较，**不是实时汇率，不能当生产美元费率**。原始报告直接按 CNY 重算。正式跨币种需要显式费率/汇率设计，不能从实验临时配置复制。

已批准的 ¥10 先导轮已经结束，不是后续无限调用授权。新付费实验先明确新一轮预算与停止条件；有免费且可用的通道时优先。不要重放整轮实验只为验证一个离线可复现的解析问题。

## 5. 验证与证据

离线增量修复的建议检查：

```bash
python -m pytest tests/test_project_incremental.py tests/test_journey_incremental_acceptance.py tests/test_project_delivery.py tests/test_project_history.py -q
python -m pytest tests -q
```

修改路由/执行还应覆盖 `test_project_pool_routing.py`、`test_project_pool_execution.py`、`test_project_tree.py`、`test_project_hierarchy_integration.py`、CLI 权限与取消用例。测试应使用 FakeRouter/MiniRouter 或模拟执行器，CI 不调用付费模型。

涉及前端或事件契约时：

```bash
cd web
npm run lint
npm run test:contracts
npx tsc --noEmit
npm run build
```

检查定义以 [.github/workflows/test.yml](../../.github/workflows/test.yml) 为准；改完受影响代码后重新验证，不沿用旧测试数字。文档提交核对链接、敏感内容和 diff，不需要为它启动供应商调用。真实浏览器验收和模型调用另附证据，不能用源码契约测试代替。

真实实验必须记录：代码 SHA、完整池与策略快照、精确型号/通道、价格来源和日期、主脑与 Jev 决策、节点尝试/接手、原始用量和未知项、耗时边界、工件哈希、独立检查、最终验收事件、失败原因。

复用实验脚本先核对适用范围：仓库早期 `benchmarks/` runner 有固定分包和 USD 参考假设；六轮先导的本机适配脚本没有全部纳入 Git。公共证据可审计，不代表新机器有一条命令能原样重跑。若整理可复用 runner，作为独立交付，不拷贝私有凭据和完整日志。

## 6. Git 与交回格式

开工和交回都检查 `git status`、当前分支、HEAD 和远端变化。不要 `reset --hard`、force push 或删除别人的未提交文件。分支发生重叠时先看差异，小范围集成；保留 main 新价格文档和 README 排版，不能用旧版本整文件覆盖。

原始失败报告、run 和用户数据要保留；新实跑使用新记录并引用原证据。清理只针对本次创建、已核实归属的临时目录或进程，不按模糊名称批量删除/终止。

每次交回用下面格式，让另一位协作者能复核：

```text
任务 / 负责人：
基线 commit → 交付 commit / 分支 / PR：
改动文件及接口：
原问题复现与根因：
验证命令、退出码和结果：
真实调用：未运行 / 项目id、run id、事件位置、已知费用和未知项：
剩余问题 / 兼容与迁移影响：
需要 Codex 独立复核的点：
```

模型自述完成、测试数量增加或最终审查 PASS 均不能单独证明需求已交付。展示省钱、Token 或准确率改善时，必须注明同一任务、独立门槛、重复次数和失败是否纳入；当前先导不支持普遍性宣传结论。
