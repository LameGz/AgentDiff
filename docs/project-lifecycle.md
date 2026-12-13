# 项目工作流操作手册（docs/project-lifecycle.md）

> 本文档由 AgentDiff 项目工作流的编排流程生成，**是否通过验收以项目 API 的
> acceptance 字段为准**，请以该结论（`GET /api/projects/{id}` 的
> `acceptance.status`）为准；不在本文开头提前宣称通过。
> 文中的接口、字段与行为均以 `app/projects.py`（ProjectService/make_router）、
> `app/project_store.py`（ProjectStore）、`app/accounting.py`（UsageLedger）
> 和 `app/server.py` 的真实实现为准（2026-10 版本），未实现的能力不在此描述。
>
> 测试口径说明：库内的单元/集成测试是**零网络**的（FakeRouter/MiniRouter
> 仿真，见 `tests/`）；但本项目工作流这一轮的实际编排（规划→执行→审查→
> 验收）确实调用了真实供应商 API——本文档以及它的验收走的就是这套流程。

## 1. 定位

项目模式是 agentdiff 提供的**多轮编排工作流**：一条需求（或持续追加的修订）
→ API 主脑拆解为有界 DAG → CLI 执行器在固定工作区内顺序写盘 → API 审查员对照
全部需求验收。它不自带记忆、不做自主循环——这只是被调用方持有的数据
（事件流里的项目日志 `data/runs/project-<id>/events.jsonl` + 投影 API），
**租约、规划状态、验收证据全部先落盘再谈后续**，断电后重放即恢复。
(planner/reviewer 必须 API，worker 必须 CLI——写盘只允许 CLI 承担。)

交付方式说明：目前本模式只能**通过项目 API**（下表的五个端点）使用；前端
`web/src/types.ts` 里已有同源的 API 绑定，但**项目历史面板尚未接入**——
没有可操作的网页入口，网页只渲染既有 run。

## 2. API 一览

本机默认服务地址 `BASE=http://127.0.0.1:18101`；其他部署按服务启动日志里
打印的端口为准。

| 动作 | 方法与路径 | 成功返回 | 错误码 |
|---|---|---|---|
| 创建项目 | `POST /api/projects` | 项目投影字典 | 400(校验失败) |
| 列出项目 | `GET /api/projects` | `{"projects": [...]}` | — |
| 查询进度/状态 | `GET /api/projects/{id}` | 项目投影字典 | 404(不存在) |
| 追加需求并启动新一轮 | `POST /api/projects/{id}/messages` | `{project_id, run_id, revision, status}` | 400/404/409 |
| 不追加、直接再启动 | `POST /api/projects/{id}/run` | 同上 | 400/404/409 |

错误语义：`ValueError → 400`（需求/参数校验），`RuntimeError → 400`（缺
可用配置），`KeyError → 404`（项目 ID 未知或非法），`RunBusy → 409`（项目
租约被占：上轮仍在运行或有人正在编辑）。注意 HTTP 错误码只覆盖"提交那一刻"
的问题；运行期规划/执行/验收失败不产生 HTTP 错误——run 与项目只会在状态机里
落到 `failed`/`interrupted` 等终态，问题去事件流找（见 §8 排查一节）。

### 2.1 创建项目

`POST /api/projects` 请求体：

```json
{
  "requirement": "给校园二手书平台写一个 CSV 导出接口并配好 pytest",
  "title": "二手书平台迭代",
  "workspace": "D:/work/bookstore",
  "test_commands": [["pytest", "-q"], ["python", "-c", "import app; app.smoke()"]]
}
```

curl 示例（单行 JSON，避免在单引号里用反斜杠续行——`\` 在单引号内是字面量，
会把 JSON 弄坏导致调用端解析失败）：

```bash
BASE=http://127.0.0.1:18101
curl -s -X POST "$BASE/api/projects" -H "Content-Type: application/json" \
  -d '{"requirement": "给校园二手书平台写一个 CSV 导出接口并配好 pytest", "title": "二手书平台迭代", "workspace": "D:/work/bookstore", "test_commands": [["pytest", "-q"]]}'
```

字段：

- **requirement**（必填）：非空字符串，≤20000 字符，当前轮次的完整需求。
  会作为 `project.created` 事件落项目日志，**永不修改**——后续只能通过
  追加消息扩展，历史全量保留在 `requirements` 数组里。
- **title**（可选）：≤200 字符，展示名，缺省为空串。
- **workspace**（可选）：一个**必须已存在**的目录的绝对/相对路径。给定即固定为
  本项目唯一工作区；不给则自动创建 `data/projects/<id>/workspace`。创建后不可更换。
- **test_commands**（可选）：**非空的 argv 列表的列表**，如 `[["pytest","-q"]]`。
  每条 argv ≤64 段、每段为非空字符串、总体 ≤4000 字符；argv 拼接后含
  `sk-/ghp_/AKIA/JWT` 等疑似凭据会被 400 拒绝（元数据不带密钥）。
  不配置则验收最多只能到 `needs_acceptance`（见 §6）。

响应（完整字段，示意值）：

```json
{
  "id": "e5b1c2a4c0f84d7ea1b234567890abcd",
  "title": "二手书平台迭代",
  "workspace": "D:\\work\\bookstore",
  "revision": 1,
  "requirements": ["给校园二手书平台写一个 CSV 导出接口并配好 pytest"],
  "messages": [],
  "test_commands": [["pytest", "-q"]],
  "runs": [],
  "status": "draft",
  "acceptance": null
}
```

（响应体即完整投影字典；`id` 是 32 位 hex，后续所有路径都用它。）

### 2.2 启动（首次或重新运行一轮）

`POST /api/projects/{id}/run`（无 body，或 `{}`）：

```bash
PID=e5b1c2a4c0f84d7ea1b234567890abcd
curl -s -X POST "$BASE/api/projects/$PID/run"
```

立即返回（不等模型）：

```json
{"project_id": "e5b1c2a4c0f84d7ea1b234567890abcd", "run_id": "run-20261017-ab12cd34", "revision": 1, "status": "running"}
```

把返回里的 `run_id` 存进变量，后续轮询用：

```bash
RID=run-20261017-ab12cd34
```

要点：**run id 在任何模型 RPC 之前就预留并持久化关联**（`project.run.associated`
事件 + 工作区基线快照 `project.baseline.recorded` 落盘到 run 目录的
`baseline.json`），随后由监督线程交出——实时规划/执行/验收走 run 自己的
事件流，进度查询不需要轮询提交方。**同一项目同时只能有一轮 run**（项目租约
贯穿提交→运行→验收终局），并发提交会得到 409。

### 2.3 追加需求（下一轮迭代）

`POST /api/projects/{id}/messages`，body `{"text": "..."}`（text 必填非空，
首尾空白会被 strip）：

```bash
curl -s -X POST "$BASE/api/projects/$PID/messages" \
  -H "Content-Type: application/json" \
  -d '{"text": "增加库存阈值告警按钮"}'
```

**一次调用同时做两件事**（原子地，在项目租约内）：1) 追加 `text` 到需求历史
（`project.message.appended`，revision 自增），2) 立即以新修订启动一轮 run，
返回结构与 2.2 相同。所以**HTTP 层没有独立的"只追加不运行"端点**——
「只改需求、稍后再跑」只能经 Python 层直接调 `ProjectStore.append_message`
（同样会在 revision 前进时作废旧验收），或干脆把追加留到下次 `/run` 前。
若当前已有 accepted 验收，追加本身会把它标记为
`project.acceptance.invalidated`（revision 前进即作废）。

### 2.4 查询进度

两个层级：

1. **项目层**：`GET /api/projects/{id}`（这就是隐性进度查询，顺便触发 §7 的
   重启恢复）：

   ```bash
   curl -s "$BASE/api/projects/$PID" | python -X utf8 -m json.tool
   ```

   重点字段：
   - `status`：见 §6 状态机。
   - `runs`：`[{run_id, revision, status}]`，status 现读每个 run 的
     `state.json`（`planning → running → completed/failed/cancelled/interrupted`），
     不养内存态。
   - `acceptance`：`{status, run_id, revision, ts, checks, files, changed,
     removed, baseline_digest, reason}`，见 §6。
   - `requirements` / `messages` / `revision`：需求历史。
2. **run 层**：拿着上一步返回的 `RID`：

   ```bash
   curl -s "$BASE/api/runs/$RID"
   curl -s "$BASE/api/runs/$RID/result"
   curl -s "$BASE/api/events/$RID/all"
   ```

   `/api/runs/{run_id}` 给单轮状态与产物路径，`/api/runs/{run_id}/result` 给
   最终交付包 markdown，`/api/events/{run_id}/all` 给事件流细节
   （step.started / step.routed / step.completed / step.tests / run.completed 等）。
   规划产物在 run 目录磁盘文件 `plan.md` / `plan.json`（无独立 HTTP 端点，
   看 `/api/runs/{run_id}` 返回的产物路径）。

### 2.5 纯标准库 Python 客户端示例（urllib.request）

不打 curl 也可以只用标准库走完同一套端点。下面这段示例仅作为用法参考
随本文档保存，**本流程不会实际执行它**（不创建任何项目、不发真实请求），
每个部署把 `BASE` 换成自己的服务地址即可编译运行：

```python
# 仅用标准库, 无第三方依赖; 每步都显式处理 HTTP 错误(400/404/409 等)。
import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:18101"  # 其他部署按服务启动日志端口


def call(method, path, body=None):
    data = None if body is None else json.dumps(
        body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "replace")
        raise RuntimeError(f"{method} {path} -> HTTP {err.code}: {detail}") from err


def wait_settled(pid):
    # 项目租约同一时刻只允许一轮 run(见 2.2/7.3): 上一轮还在
    # planning/running/pending 时提交下一轮会直接 409。
    # 先轮询 GET 项目投影, 等末次 run 落到终态(accepted/failed/
    # needs_acceptance/completed/cancelled/interrupted 均算)再继续。
    while True:
        snapshot = call("GET", f"/api/projects/{pid}")
        if snapshot["status"] not in ("planning", "running", "pending"):
            return snapshot
        time.sleep(2)


# 1) 创建项目(字段语义见 2.1; 本示例仅为用法参考, 本流程不会实际执行)
project = call("POST", "/api/projects", {
    "requirement": "给校园二手书平台写一个 CSV 导出接口并配好 pytest",
    "title": "二手书平台迭代",
    "workspace": "D:/work/bookstore",
    "test_commands": [["pytest", "-q"]],
})
pid = project["id"]

# 2) 启动第一轮: 返回 {project_id, run_id, revision, status}
started = call("POST", f"/api/projects/{pid}/run", {})
rid = started["run_id"]

# 3) 等第一轮落定, 读它的状态与验收
snapshot = wait_settled(pid)
print(rid, snapshot["status"], (snapshot.get("acceptance") or {}).get("status"))

# 4) 追加需求(原子: 追加消息并立即开新一轮); run_id 换成新返回的
followup = call("POST", f"/api/projects/{pid}/messages",
                {"text": "增加库存阈值告警按钮"})
rid = followup["run_id"]

# 5) 等新 run 落定后查询最新进度与新 run 细节
snapshot = wait_settled(pid)
run_detail = call("GET", f"/api/runs/{rid}")
print(snapshot["status"],
      (snapshot.get("acceptance") or {}).get("status") or "-",
      run_detail.get("status") or "-")
```

对照说明：`call("POST", ...)` 分别对应 `POST /api/projects`（创建）、
`POST /api/projects/{id}/run`（启动）、`POST /api/projects/{id}/messages`
（追加并开下一轮）；`wait_settled` 对应"`GET /api/projects/{id}` 轮询到
终态再进行下一次提交"——跳过它在上轮 `planning`/`running`/`pending` 时
提交会撞 409（见 §2 错误表与 §6 状态机）；`GET /api/runs/{run_id}` 每次
都用**最新一轮**返回的 `run_id`。`urllib.error.HTTPError` 捕到的状态码
语义见 §2 的错误码表。

## 3. 关键字段语义

- **requirement**：每一轮的原始文本；进入主脑上下文时带 `[需求 i/n]` 编号，
  最新一轮标 `[最新追加]`，并附上轮验收摘要（status、变更文件数、checks
  通过数、reason 截断）与 `[调用方配置的验收命令 argv，不可修改]` 行。
- **workspace**：见 §2.1，一个项目一个，全程固定。执行器与审查员都以此为 cwd/根。
- **test_commands**：验收的**唯一硬证据**——模型说通过不算验收，必须恰有
  这些 argv 在 workspace 内 exit 0。每条超时 120 秒、输出截尾 400 字符落
  `acceptance.checks`（检查证据同时以 `step.tests` 事件落 run 事件流）。
  可以执行业务 smoke 脚本，不只限 pytest。
- **revision**：需求版本计数 = `len(requirements)`，从 1 开始单调不减。
  每个 run 携带发起时的 revision；验收必须 revision 与当前值一致，否则判
  `needs_acceptance`（旧 run 禁止拿"当前"工作区当自己那轮的证据）。

## 4. 流水线（提交后自动发生）

1. 配置前置校验：没有可用的 API planner / API reviewer / CLI worker → 400，
   不留半启动状态（CLI 只承担 worker，planner/reviewer 不许兜底落到 CLI 通道）。
2. 主脑（API planner）把全部需求拆成 1–8 个有界任务（id/title/task/needs，
   无环、无重复、无悬空；服务端另有 ≤12 任务数的上限硬校验）。**无效计划在
   CLI 执行前硬停**：`project.plan.rejected` 落日志，run 置失败，不会静默
   换成大杂烩任务兜底。
3. 每个实际写盘任务单独路由 CLI worker（Jev 高置信直选或默认候选，证据逐
   任务落 `project.worker.routed`），按拓扑序串成链在 workspace 顺序执行，
   末尾追加 API 审查步（`max_rework: 2`）。配置了 test_commands 时，最后一
   个执行任务的任务书会追加"完成后运行调用方配置的验收命令；不得修改验收
   脚本"并内嵌这些 argv 与超时/重试参数。
4. 审查输出契约从宽解析、从严判定：结论必须显式——没有明确的通过结论就不算
   通过；要求返工的标记或含糊措辞一律判不过（具体正则以 `app/projects.py`
   顶部的审查判定常量为准，本文不复述以免被误当作输出示例）。审查可行必做
   "读真实文件"：改动产物全文（有预算上限、敏感文件只留指纹并记为不完整）
   会注入审查上下文，落 `project.review.evidence`。

`POST /api/run`（单次运行端点，与项目 API 不同源）不属于本文描述的项目
工作流；用项目模式编排请走上表端点。

## 5. 模型说通过不算验收——验收证据

`acceptance.status` 的判定是**纯确定性代码 + 用户配置的硬检查**：

- `accepted`：全部满足 ①验收步显式通过；②test_commands 存在且全部 ok；③
  相对提交时基线有真实变更（`changed` 或 `removed` 非空——no-op 不验收）；
  ④revision 未漂移；⑤审查证据完整可读（敏感文件只留指纹或非文本/超预算
  文件就把证据记为不完整，会降级为 needs_acceptance 而非 accepted）。
- `failed`：上述硬性条件任一失败——checks 退出码非 0（`reason: "checks"`）、
  审查判定失败（`reason: "review: no explicit passing verdict"` 一类）、
  run 自身落在 completed 之外（`reason: "run <status>"`）、相对基线无变更。
- `needs_acceptance`：**事件成立但硬证据不足，需要人补一把**——没配置
  test_commands（`reason: "no configured checks"`，验收最多到这级别，
  **不是 accepted**）；审查证据读取不完整；历史基线未知；旧 revision 的
  迟到 run 对当前工作区结算（stale revision）。后果一致：保持
  needs_acceptance，追加/重跑一轮即可重新走完整闭环。
- `invalidated`：验收被新事件作废（新 run 启动、revision 前进），原证据保留
  在日志，`stale_reason` 说明作废原因；不能被后来的旧证据覆盖。
- `interrupted`：GET 时恢复逻辑判定执行进程已死（见 §7.6），项目透出该状态。

## 6. 项目状态机（`status` 投影，与 acceptance 分开）

- `draft`：从未有 run。
- `planning` / `running` / `pending` / `completed` / `cancelled`：末次 run
  的 state.json 状态原样透出（运行侧动态）。
- `accepted` / `failed`：末次 run completed 且验收落定。
- `needs_acceptance`：末次 run completed 但验收未通过/未结算。
- `interrupted`：末次 run 被恢复逻辑判死。
- 状态间流转由 `project.*` 事件驱动，事件流是唯一事实记录，接口只是投影。

## 7. 限制与边界（重要）

1. **工作区固定**：workspace 在 `project.created` 中定死，之后任何 API
   都不能改；传新路径只对新建项目生效。执行器会在不干净的现有目录上
   按需继续写（基线记录的是提交时刻的指纹）。
2. **需求历史不可删改**：`requirements` 只追加；`messages` 是追加记录
   （含 revision/ts）。没有 HTTP 删除/编辑需求的端点。
3. **运行关联线性**：一个项目任一时刻最多一轮活跃 run；新 run 一启动，
   旧 acceptance 立即 invalidated——同修订重跑也不会继承旧的 accepted。
   验收永远只对齐"最新 run + 当前 revision"。
4. **验收不能跳级**：没有 test_commands 的项目**永远到不了 accepted**，
   最高 needs_acceptance——这是契约，不是 bug。
5. **审计读、不是数据库**：`GET /api/projects` 每个项目一次事件流重放 +
   一次 state.json 读取，项目多、事件长时该端点较慢；列表页不要当仪表盘轮询。
6. **重启恢复是读时恢复**：`GET /api/projects/{id}` 进入恢复裁决——
   已 completed 且无验收记录的 run 就地结算（用落盘的 baseline.json 作为
   历史基线，基线未知则判 needs_acceptance——不凭现存文件凭空编造证据）；
   执行锁空闲但 state 声称 planning/running/pending 的 run 判为
   `interrupted`（执行进程崩溃过），执行锁被占的一律不动（那是活现场）。
   注意：**没有任何 API 主动"重启"被打断的 run**，恢复手段只有追加消息或
   再 `POST /run` 开新一轮。
7. **敏感信息前置拦截**：requirement/title/test_commands 里出现
   `sk-…/ghp_…/AKIA…/JWT/…` 一律 400，元数据不落仓库。

## 8. 用量与计价（API 与 CLI 内部用量分开）

编排层用量记账全部以事件流为准：每次 API 模型调用落一条 `model.call` 事件
（token 用量恒带），`UsageLedger` 从事件流回放重建累计账本；run 收尾落
`run.completed` 时**usage 恒带，cost_usd 只在真的算得出来时才出现**
（0 不冒充账单）。成本来源两种：供应商响应自报（事件标
`cost_source: "provider"`），或按主机配置的模型价目（每 100 万 token 的
输入/输出/缓存单价）折算。

两个容易误读的点：

- **未报价/价格未知不等于免费**。价目字段为 0 的含义是"未标价"：
  token 照记，本地账本不报 cost——这不代表供应商不收费，也不代表零成本。
  接入新通道前先在配置里确认并填正确价目，否则编排账本静默按 0 记。
- **API 与 CLI 内部用量分开**。CLI 执行器的用量事件只标 `usage: {"kind":
  "cli"}`——它自己会话内部的 token/子调用消耗对编排层**不可见、也不计入
  本账本**；本账本只覆盖编排层直接发起的 API 调用（规划/审查/常规 prompt
  步）。CLI 渠道的真实费用要看该 CLI 供应方自己的账单，别拿 runs 的
  cost_usd 当全量账单。

## 9. 失败后的完整排查与重试例子

验收或运行失败（`failed`）不是死局，**排查全看落盘证据，重试靠追加消息**。
完整序列（所有 JSON 均严格可解析）：

```bash
BASE=http://127.0.0.1:18101
PID=e5b1c2a4c0f84d7ea1b234567890abcd
RID=run-20261017-ab12cd34

# 1) 项目层看失败原因与检查证据
curl -s "$BASE/api/projects/$PID"
# 示意返回(节选, 严格 JSON):
# {"id": "e5b1c2a4c0f84d7ea1b234567890abcd", "status": "failed",
#  "acceptance": {"status": "failed", "run_id": "run-20261017-ab12cd34",
#   "revision": 2, "reason": "checks",
#   "checks": [{"argv": ["pytest", "-q"], "ok": false, "returncode": 1,
#               "output": "FAILED tests/test_export.py::test_csv_encoding"}]}}

# 2) run 层看规划与事件细节
curl -s "$BASE/api/runs/$RID"
curl -s "$BASE/api/events/$RID/all"
curl -s "$BASE/api/runs/$RID/result"
```

按 `acceptance.reason` 分诊：

- `checks`：读 `checks[].output`（每条截尾 400 字符）对准失败的断言；
  run 事件流里也有 `step.tests` 证据。
- `review:*`：问题在审查判定或审查证据链（如证据读取不完整被记为
  needs_acceptance 之前先被审查打回的情况）；结合审查意见继续。
- `run <status>`：run 本体失败（规划被拒/执行工人异常），看
  `run.failed` 事件的 error 与 run 目录的 `plan.md`/`plan.json`。
- `no changed files vs baseline`：这轮没动工作区，等于没交付证据。

重试不是重开项目，也**不要人工改验收脚本**（验收命令对执行工人是"不可
修改"的上下文约束）。把失败原因与修复方向写成一条新的追加需求，让下一轮
重新走完整闭环；上一轮的验收摘要（status/变更文件数/checks 通过数/reason）
会自动注入新一轮的规划上下文，帮主脑对准问题：

```bash
curl -s -X POST "$BASE/api/projects/$PID/messages" \
  -H "Content-Type: application/json" \
  -d '{"text": "上一轮验收 failed, reason=checks, pytest 的 test_csv_encoding 失败; 请排查 CSV 导出的编码处理并补修复, 同时保持之前全部需求有效"}'
```

返回仍是 `{project_id, run_id, revision, status}`（新 run_id，revision+1）。
同时旧的 acceptance 变成 `invalidated`（`stale_reason` 记作废原因），新
evidence 从 revision 3 起（此例中）重新积累。轮询看结果：

```bash
curl -s "$BASE/api/projects/$PID" | python -X utf8 -m json.tool
```

`needs_acceptance` 的处理一致：**追加**（补/d补强 test_commands 说明）
或**直接重跑**一轮，让它重新结算。

## 10. 一个完整闭环的 curl 序列

```bash
# 各部署 BASE 不同: 本机 http://127.0.0.1:18101, 其余看启动日志端口
BASE=http://127.0.0.1:18101

# 1. 创建(单行 JSON; 单引号内不要用反斜杠续行, 否则会把 "\" 带进 payload)
PID=$(curl -s -X POST "$BASE/api/projects" -H "Content-Type: application/json" \
  -d '{"requirement": "实现导出", "workspace": "D:/work/ws", "test_commands": [["pytest", "-q"]]}' \
  | python -X utf8 -c "import sys,json;print(json.load(sys.stdin)['id'])")

# 2. 启动, 记下 run_id
RESULT=$(curl -s -X POST "$BASE/api/projects/$PID/run")
RID=$(python -X utf8 -c "import json,sys;print(json.loads(sys.argv[1])['run_id'])" "$RESULT")

# 3. while 轮询上一轮到终态再追加(planning/running/pending 时提交下一轮会 409)
while :; do
  STATUS=$(curl -s "$BASE/api/projects/$PID" | python -X utf8 -c "import sys,json;print(json.load(sys.stdin)['status'])")
  case "$STATUS" in
    planning|running|pending) sleep 2 ;;
    *) echo "settled: $STATUS"; break ;;
  esac
done

# 4. 追加需求(即自动开新一轮, 每个 -d 的 payload 都是单行严格 JSON)
MSG=$(curl -s -X POST "$BASE/api/projects/$PID/messages" \
  -H "Content-Type: application/json" \
  -d '{"text": "再补单元测试"}')
# 从 messages 响应刷新 RID —— 下一轮查询必须用新 run_id, 不能沿用上一轮的
RID=$(python -X utf8 -c "import json,sys;print(json.loads(sys.argv[1])['run_id'])" "$MSG")

# 5. 轮询进度(项目层 + run 层), 占位符一律用变量, 不要出现未加引号的标记
curl -s "$BASE/api/projects/$PID" | python -X utf8 -m json.tool
curl -s "$BASE/api/events/$RID/all"
```

## 11. 项目进度与历史如何衔接

一个项目的全部历史都挂在同一个 `project_id` 上，四类记录的衔接关系如下：

- **requirements / revision**：`requirements` 数组按 `project.created`
  （第 1 条）与每次 `project.message.appended`（追加，结构见 §2.3）顺序排列，
  永不压缩；`revision = len(requirements)`，单调不减。每条 `messages[i]`
  自带 `revision` 与 `ts`，指向它生效时的版本号。
- **runs**：每次 `POST /run` 或 `/messages` 触发的运行都会落一条
  `project.run.associated`，`runs[]` 里每个条目带上**它发起时的
  `revision`**；一次追加 → revision+1 → 一条新 run 记录，线性有序。
- **acceptance.run_id**：验收证据（§5）只认"最新 run + 当前 revision"，
  它的 `run_id` 字段直接指向产生证据的那轮运行。新 run 一启动或 revision
  一前进，旧 acceptance 就变 `invalidated`（`stale_reason` 说明原因）——
  **最新追加需求会使上一轮验收失效**，历史证据保留在项目日志里但不生效。
- 想追"第 N 轮当时发生了什么"：从 `messages`/`runs` 的 revision 定位对应
  run_id，再去读该 run 自己的事件流。

**GET /api/projects/{id} 与事件事实记录的关系**：项目日志
`data/runs/project-<id>/events.jsonl` 是唯一事实记录，`status`、`runs`、
`acceptance`、`requirements` 等接口字段都是这次请求时对日志的**现场投影**
（顺带现读各 run 的 `state.json`），不养内存态、没有单独的数据库。
即"接口返回的是此刻重放的结果"——两次 GET 之间若有新事件，投影就会变；
而 run 细节（step.started / model.call / step.tests 等）只落 run 自己的
事件流，项目投影不重复展开，所以深挖仍须按 §2.4 查 run 层端点。


声明：本手册由本轮 AgentDiff 项目工作流生成；是否通过验收不由本文自证，
以项目 API 落盘的 `acceptance` 为准。若实施与本文有出入，以
`app/projects.py` / `app/project_store.py` / `app/accounting.py` 的
docstring 与 `tests/test_projects*.py` 为准。
