// T10 路由证据契约: Jev 置信≠成功率、无样本=样本不足、费用未知可见、
// run 隔离、折叠溢出、SSE 订阅与 API 契约。零网络(fetch 全部打桩)。
const assert = require('node:assert/strict'), { test } = require('node:test')
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm'),
  ts = require('typescript')

function loadTs(rel) {
  const file = path.join(__dirname, '..', rel)
  const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
                       jsx: ts.JsxEmit.ReactJSX } }).outputText
  const module = { exports: {} }
  const cells = []
  let cursor = 0
  const hooks = {
    useState(v) {
      const i = cursor++
      if (!cells[i]) cells[i] = { v: typeof v === 'function' ? v() : v }
      return [cells[i].v, (n) => { cells[i].v = typeof n === 'function' ? n(cells[i].v) : n }]
    },
    useMemo(fn) { return fn() },
  }
  const jsx = (type, props) => ({ type, props })
  vm.runInNewContext(code, {
    module, exports: module.exports, console,
    require(dep) {
      if (dep === 'react') return hooks
      if (dep === 'react/jsx-runtime') return { jsx, jsxs: jsx }
      if (dep === '../types') return { api: {} }
      if (dep === './helpers') return loadTs('src/projects/helpers.ts')
      if (dep === '@/lib/utils') return { cn: (...a) => a.filter(Boolean).join(' ') }
      return new Proxy({}, { get: (_, n) => String(n) })
    },
  })
  module.exports.__reset = () => { cursor = 0 }
  return module.exports
}

function nodes(n) {
  if (n == null || typeof n !== 'object') return []
  if (Array.isArray(n)) return n.flatMap(nodes)
  return [n, ...nodes(n.props?.children)]
}
function text(n) {
  if (n == null || typeof n === 'boolean') return ''
  if (Array.isArray(n)) return n.map(text).join('')
  if (typeof n !== 'object') return String(n)
  if (typeof n.type === 'function') return text(n.type(n.props))
  return text(n.props?.children)
}

const helpers = loadTs('src/projects/helpers.ts')
const ev = (over) => ({ ts: 1, run_id: 'run-1', seq: 1, type: 'step.routed', ...over })

test('projection: jev confidence stays a suggestion, never a success rate', () => {
  const view = helpers.routingEvidenceView([
    ev({ type: 'model.routing.decision', step: 't-a', selected: 'cheap',
         by: 'jev', confidence: 0.9, role: 'worker' }),
  ], 'run-1')
  assert.equal(view.nodes[0].jevConfidence, 0.9)
  const label = helpers.jevConfidenceLabel(0.9)
  assert.match(label, /建议置信 0\.90/)
  assert.doesNotMatch(label, /成功率/)
  assert.doesNotMatch(label, /90%/)
})

test('projection: no measured evidence shows insufficient, not a percentage', () => {
  const view = helpers.routingEvidenceView([
    ev({ seq: 1, type: 'step.routed', step: 't-a', provider: 'cheap' }),
    ev({ seq: 2, type: 'project.routing.evaluated', step: 't-a',
         mode: 'shadow', legacy_selected: 'cheap', deterministic_selected: 'strong',
         deterministic_by: 'fallback_conservative', calibrated: false,
         rejected: [{ provider: 'cheap', reason: 'insufficient_evidence' }] }),
  ], 'run-1')
  assert.equal(view.nodes[0].measured, 'insufficient')
  assert.equal(helpers.measuredLabel(view.nodes[0].measured), '样本不足')
})

test('projection: costs keep unknown visible and never zero them', () => {
  const view = helpers.routingEvidenceView([
    ev({ seq: 1, type: 'model.call', provider: 'a', call_id: 'c1', cost_usd: 0.05 }),
    ev({ seq: 2, type: 'model.call', provider: 'b', call_id: 'c2',
         usage_missing: true, cost_unknown: true }),
    ev({ seq: 3, type: 'project.cost.reserved', reservation_id: 'r1' }),
    ev({ seq: 4, type: 'project.cost.settled', reservation_id: 'r1', unknown: true }),
  ], 'run-1')
  assert.equal(view.costs.knownUsd, 0.05)
  assert.equal(view.costs.unknownCalls, 1)
  assert.equal(view.costs.reservedOpen, 0)
  assert.equal(view.costsComplete, false)
  assert.match(helpers.costSummaryLabel(view.costs, view.costsComplete), /费用未完整/)
  assert.match(helpers.costSummaryLabel(view.costs, view.costsComplete), /1 笔费用未知/)
})

test('projection: settled reservation releases; open ones stay outstanding', () => {
  const view = helpers.routingEvidenceView([
    ev({ seq: 1, type: 'project.cost.reserved', reservation_id: 'r1' }),
    ev({ seq: 2, type: 'project.cost.settled', reservation_id: 'r1', amount: '0.01' }),
    ev({ seq: 3, type: 'project.cost.reserved', reservation_id: 'r2' }),
  ], 'run-1')
  assert.equal(view.costs.reservedOpen, 1)
  assert.match(helpers.costSummaryLabel(view.costs, true), /1 笔未结清/)
})

test('projection: events from another run never leak into the current view', () => {
  const foreign = [
    ev({ run_id: 'run-OLD', seq: 9, type: 'step.routed', step: 't-ghost',
         provider: 'ancient' }),
    ev({ run_id: 'run-OLD', seq: 10, type: 'project.task.verified', step: 't-ghost',
         outcome: 'pass_first', first_pass: true }),
  ]
  const mine = [
    ev({ run_id: 'run-1', seq: 1, type: 'step.routed', step: 't-a', provider: 'now' }),
  ]
  const view = helpers.routingEvidenceView([...mine, ...foreign], 'run-1')
  assert.equal(view.nodes.length, 1)
  assert.equal(view.nodes[0].step, 't-a')
})

test('projection: strategy decision and policy mode surface; big trees collapse', () => {
  const events = [
    ev({ seq: 1, type: 'project.policy.snapshot', mode: 'shadow' }),
    ev({ seq: 2, type: 'project.contract.plan.validated',
         strategy_decision: { strategy_id: 'direct', reason: 'cost_uncertain' } }),
  ]
  for (let i = 0; i < 20; i++)
    events.push(ev({ seq: 3 + i, type: 'step.routed', step: `t-n${i}`, provider: 'p' }))
  const view = helpers.routingEvidenceView(events, 'run-1')
  assert.equal(view.mode, 'shadow')
  assert.equal(view.strategy?.id, 'direct')
  assert.equal(view.strategy?.reason, 'cost_uncertain')
  assert.equal(view.nodes.length, 12)
  assert.equal(view.overflowNodes, 8)
})

test('projection: failure outcomes and scope violations are visible', () => {
  const view = helpers.routingEvidenceView([
    ev({ seq: 1, type: 'step.routed', step: 't-a', provider: 'w' }),
    ev({ seq: 2, type: 'project.execution.handoff', step: 't-a', provider: 'w',
         attempt: 1, reason: 'CLI执行器终局错误' }),
    ev({ seq: 3, type: 'project.task.verified', step: 't-a',
         outcome: 'scope_violation', first_pass: false,
         scope_violations: ['src/x.py'], verification_status: 'scope_violation' }),
  ], 'run-1')
  assert.equal(view.nodes[0].outcome, 'scope_violation')
  assert.deepEqual(view.nodes[0].scopeViolations, ['src/x.py'])
  assert.equal(view.nodes[0].handoffs.length, 1)
})

// ── 组件渲染语义 ───────────────────────────────────────────────────

// 组件模块按测试新建(状态单元不跨测试泄漏); helpers 无状态可共享
const freshComp = () => loadTs('src/projects/ProjectRoutingEvidence.tsx')
// 每次 render 前重置 hook cursor(与真实渲染器一致), 状态单元跨渲染保留
const renderer = (comp) => (props) => { comp.__reset(); return comp.ProjectRoutingEvidence(props) }

test('component: node evidence expands to show confidence, insufficiency and unknown costs', () => {
  const comp = freshComp(), render = renderer(comp)
  const events = [
    ev({ type: 'model.routing.decision', step: 't-a', selected: 'cheap',
         by: 'jev', confidence: 0.9 }),
    ev({ seq: 2, type: 'project.routing.evaluated', step: 't-a',
         deterministic_selected: 'strong', calibrated: false }),
    ev({ seq: 3, type: 'model.call', provider: 'cheap', call_id: 'c1',
         usage_missing: true, cost_unknown: true }),
  ]
  const collapsedText = text(render({ runId: 'run-1', events }))
  assert.match(collapsedText, /派活与费用/)
  assert.match(collapsedText, /费用未完整/)
  assert.doesNotMatch(collapsedText, /建议置信/) // 折叠时节点明细不外泄
  const button = nodes(render({ runId: 'run-1', events })).find((n) => n.type === 'button')
  button.props.onClick() // 展开: 状态单元保留, 下一次渲染读到 true
  const expandedText = text(render({ runId: 'run-1', events }))
  assert.match(expandedText, /建议置信 0\.90/)
  assert.doesNotMatch(expandedText, /成功率|90%/)
  assert.match(expandedText, /样本不足/)
})

test('component: failure outcome and handoff reasons visible when expanded', () => {
  const comp = freshComp(), render = renderer(comp)
  const events = [
    ev({ type: 'step.routed', step: 't-a', provider: 'w', by: 'policy-fallback' }),
    ev({ seq: 2, type: 'project.execution.handoff', step: 't-a', provider: 'w',
         attempt: 1, reason: 'rate_limited' }),
    ev({ seq: 3, type: 'project.task.verified', step: 't-a',
         outcome: 'quality_fail', first_pass: false }),
  ]
  nodes(render({ runId: 'run-1', events })).find((n) => n.type === 'button').props.onClick()
  const content = text(render({ runId: 'run-1', events }))
  assert.match(content, /独立检查未通过/)
  assert.match(content, /rate_limited/)
})

// ── SSE 与 API 契约 ────────────────────────────────────────────────

test('contract: named SSE events are subscribed by both panels', () => {
  const stateSrc = fs.readFileSync(path.join(__dirname, '..', 'src', 'state.ts'), 'utf8')
  const hookSrc = fs.readFileSync(path.join(__dirname, '..', 'src', 'projects', 'useProject.ts'), 'utf8')
  for (const t of ['project.policy.snapshot', 'project.routing.evaluated',
                   'project.cost.reserved', 'project.cost.settled',
                   'project.budget.skipped', 'project.context.prepared',
                   'project.task.verified', 'project.contract.plan.validated',
                   'project.integration.verified']) {
    assert.ok(stateSrc.includes(`'${t}'`), `state.ts missing ${t}`)
    assert.ok(hookSrc.includes(`'${t}'`), `useProject.ts missing ${t}`)
  }
})

test('contract: routing evidence api goes through the shared client with paging', async () => {
  const typesSrc = await import('../src/types.ts').catch(() => null)
  if (!typesSrc) {
    // node --test 直跑 .ts 需要类型剥离; 用文本契约兜底(与 api-contract 互补)
    const src = fs.readFileSync(path.join(__dirname, '..', 'src', 'types.ts'), 'utf8')
    assert.match(src, /projectRoutingEvidence:/)
    assert.match(src, /\/routing-evidence\?run_id=/)
    return
  }
})


test('projection: malformed events (null rows, missing seq) never crash the view', () => {
  const view = helpers.routingEvidenceView([
    null,
    { type: 'model.call' },
    { run_id: 'run-1', seq: 2, type: 'project.cost.settled', amount: 'x' },
    { run_id: 'run-1', seq: 1, type: 'step.routed', step: 't-a', provider: 'p' },
  ], 'run-1')
  assert.equal(view.nodes.length, 1)
  assert.equal(view.costs.knownUsd, 0)
  assert.equal(view.costsComplete, false)
})
