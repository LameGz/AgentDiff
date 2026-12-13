// Offline regression tests for the project API contract delta (work package A)
// and the project workspace data hook (work package B).
// No network: fetch is stubbed per test; all calls go through src/types.ts.
const assert = require('node:assert/strict')
const { test, afterEach } = require('node:test')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')

const originalFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = originalFetch })

async function loadApi() {
  const mod = await import('../src/types.ts')
  return { api: mod.api, ApiError: mod.ApiError }
}

function stubFetch(respond) {
  const captured = []
  globalThis.fetch = async (url, options) => {
    captured.push({ url, options })
    return respond(captured[captured.length - 1])
  }
  return captured
}

test('projectCreate forwards an optional request_id for idempotent creation', async () => {
  const { api } = await loadApi()
  const captured = stubFetch(() => Response.json({ id: 'p1', title: 'T' }))
  const result = await api.projectCreate({ requirement: 'Build it', request_id: 'create-1' })
  assert.equal(result.id, 'p1')
  assert.equal(captured[0].url, '/api/projects')
  assert.deepEqual(JSON.parse(captured[0].options.body), { requirement: 'Build it', request_id: 'create-1' })
})

test('projectRun accepts a request_id body while legacy callers keep an empty body', async () => {
  const { api } = await loadApi()
  const captured = stubFetch(() => Response.json({ project_id: 'p1', run_id: 'r1', revision: 1, status: 'planning' }))
  await api.projectRun('p1', { request_id: 'start-1' })
  assert.equal(captured[0].url, '/api/projects/p1/run')
  assert.deepEqual(JSON.parse(captured[0].options.body), { request_id: 'start-1' })
  await api.projectRun('p1')
  assert.deepEqual(JSON.parse(captured[1].options.body), {})
})

test('ApiError carries the numeric HTTP status on GET, text and POST failures with unchanged messages', async () => {
  const { api, ApiError } = await loadApi()
  stubFetch((req) => {
    if (req.url === '/api/projects/missing') return Response.json({ detail: 'No such project' }, { status: 404 })
    if (req.url === '/api/runs/missing/result') return new Response('Bad gateway', { status: 502 })
    return Response.json({ error: 'Revision conflict' }, { status: 409 })
  })
  await assert.rejects(api.project('missing'),
    (e) => e instanceof ApiError && e.status === 404 && e.message === 'No such project')
  await assert.rejects(api.result('missing'),
    (e) => e instanceof ApiError && e.status === 502 && e.message === 'GET /api/runs/missing/result 502')
  await assert.rejects(api.projectRun('p1'),
    (e) => e instanceof ApiError && e.status === 409 && e.message === 'Revision conflict')
})

// ── useProject hook lifecycle (vm harness, mirrors frontend-lifecycle patterns) ──

const tick = () => new Promise((resolve) => setImmediate(resolve))

function hookHarness(overrides = {}) {
  const cells = [], cleanups = [], pending = [], subscriptions = []
  let cursor = 0
  const changed = (a, b) => !a || !b || a.length !== b.length || a.some((v, i) => !Object.is(v, b[i]))
  const hooks = {
    useState(initial) {
      const i = cursor++
      if (!cells[i]) cells[i] = { value: typeof initial === 'function' ? initial() : initial }
      return [cells[i].value, (value) => { cells[i].value = typeof value === 'function' ? value(cells[i].value) : value }]
    },
    useRef(value) { const i = cursor++; if (!cells[i]) cells[i] = { current: value }; return cells[i] },
    useCallback(fn, deps) { const i = cursor++; if (!cells[i] || changed(cells[i].deps, deps)) cells[i] = { deps, fn }; return cells[i].fn },
    useMemo(fn, deps) { const i = cursor++; if (!cells[i] || changed(cells[i].deps, deps)) cells[i] = { deps, value: fn() }; return cells[i].value },
    useEffect(fn, deps) { const i = cursor++; if (!cells[i] || changed(cells[i].deps, deps)) { cells[i] = { deps }; pending.push(fn) } },
  }
  const api = { projects: async () => ({ projects: [] }), project: async () => ({ id: 'x' }), ...overrides }
  const subscribeEvents = (runId, onEvent, types, onError) => {
    const s = { runId, onEvent, onError, closed: false }
    subscriptions.push(s)
    return () => { s.closed = true }
  }
  const source = fs.readFileSync(path.join(__dirname, '../src/projects/useProject.ts'), 'utf8')
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
  const module = { exports: {} }
  vm.runInNewContext(compiled, {
    module, exports: module.exports, console,
    setTimeout: (fn) => setImmediate(fn), clearTimeout,
    require(name) {
      if (name === 'react') return hooks
      if (name === '../types') return { api, subscribeEvents }
      throw Error('Unexpected test import: ' + name)
    },
  }, { filename: 'useProject.ts' })
  const render = (...args) => { cursor = 0; return module.exports.useProject(...args) }
  const mount = () => { for (const fn of pending.splice(0)) { const cleanup = fn(); if (cleanup) cleanups.push(cleanup) } }
  const unmount = () => cleanups.splice(0).forEach((fn) => fn())
  return { render, mount, unmount, subscriptions }
}

const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b }); return { promise, resolve, reject } }

test('hook: switching projects closes the old stream and stale detail responses cannot corrupt the new selection', async () => {
  const oldDetail = deferred()
  let projectCalls = 0
  const h = hookHarness({ project: () => { projectCalls++; return projectCalls === 1 ? oldDetail.promise : Promise.resolve({ id: 'p-new', revision: 2, runs: [] }) } })
  h.render('p-old', 'run-old'); h.mount()
  assert.equal(h.subscriptions.length, 1)
  h.render('p-new', 'run-new'); h.mount()
  assert.equal(h.subscriptions.length, 2, 'switching projects opens a new stream')
  assert.equal(h.subscriptions[0].closed, true, 'old SSE must be closed on project switch')
  assert.equal(h.subscriptions[1].runId, 'run-new')
  oldDetail.resolve({ id: 'p-old', revision: 1, runs: [] }); await tick()
  const state = h.render('p-new', 'run-new')
  assert.equal(state.project.id, 'p-new', 'stale detail response must not overwrite the new selection')
  h.unmount()
  assert.equal(h.subscriptions[1].closed, true, 'stream is closed on disposal')
})

test('hook: polling observes acceptance after run.completed and then stops within bounds', async () => {
  let calls = 0
  const h = hookHarness({
    project: async () => {
      calls++
      if (calls === 1) return { id: 'p1', revision: 1, runs: [{ run_id: 'r1', revision: 1, status: 'completed' }], acceptance: null }
      return { id: 'p1', revision: 1, runs: [{ run_id: 'r1', revision: 1, status: 'completed' }], acceptance: { status: 'accepted', run_id: 'r1' } }
    },
  })
  h.render('p1', 'r1'); h.mount(); await tick()
  let state = h.render('p1', 'r1')
  assert.equal(state.project.acceptance, null, 'first detail has no acceptance yet')
  assert.equal(state.polling, true, 'completed run without acceptance keeps polling')
  const callsAfterFirst = calls
  for (let i = 0; i < 20 && calls === callsAfterFirst; i++) await tick()
  state = h.render('p1', 'r1')
  assert.ok(state.project.acceptance, 'polling observes acceptance')
  assert.equal(state.polling, false, 'polling stops once acceptance is present')
  assert.equal(state.error, null)
  const stable = calls
  for (let i = 0; i < 10; i++) await tick()
  assert.equal(calls, stable, 'no polling continues after acceptance')
  h.unmount()
})

test('hook: read failures are surfaced and polling is bounded instead of looping forever', async () => {
  let calls = 0
  const h = hookHarness({ project: async () => { calls++; throw Error('read failed') } })
  h.render('p1', null); h.mount()
  for (let i = 0; i < 400 && calls < 61; i++) await tick()
  await tick()
  const state = h.render('p1', null)
  assert.ok(String(state.error).includes('read failed'), 'read errors are surfaced')
  assert.equal(calls, 61, 'exactly 1 initial load + 60 bounded retries, then polling stops')
  for (let i = 0; i < 20; i++) await tick()
  assert.equal(h.render('p1', null).polling, false)
  h.unmount()
})

test('hook: stream errors surface the reconnecting flag and the next event clears it', () => {
  const h = hookHarness({ project: async () => ({ id: 'p1', revision: 1, runs: [], acceptance: { status: 'accepted' } }) })
  h.render('p1', 'r1'); h.mount()
  const stream = h.subscriptions[0]
  stream.onError(new Event('error'))
  assert.equal(h.render('p1', 'r1').reconnecting, true, 'SSE interruption is surfaced')
  stream.onEvent({ run_id: 'r1', type: 'step.started', ts: 1, seq: 1 })
  const state = h.render('p1', 'r1')
  assert.equal(state.reconnecting, false, 'recovered stream clears the flag')
  assert.equal(state.events.length, 1)
  h.unmount()
})

test('hook: optimistic stream events reconcile with the polled detail and retired callbacks cannot append', async () => {
  let calls = 0
  const h = hookHarness({
    project: async (id) => {
      if (id !== 'p1') return { id, revision: 1, runs: [] }
      calls++
      if (calls === 1) return { id: 'p1', revision: 1, runs: [{ run_id: 'r1', revision: 1, status: 'completed' }], acceptance: null }
      return { id: 'p1', revision: 2, runs: [{ run_id: 'r1', revision: 2, status: 'completed' }], acceptance: { status: 'accepted', run_id: 'r1' } }
    },
  })
  h.render('p1', 'r1'); h.mount()
  const stream = h.subscriptions[0]
  stream.onEvent({ run_id: 'r1', type: 'step.started', ts: 1, seq: 1 })
  stream.onEvent({ run_id: 'other', type: 'step.started', ts: 2, seq: 2 })
  let state = h.render('p1', 'r1')
  assert.equal(state.events.length, 1, 'events from another run never enter the optimistic log')
  for (let i = 0; i < 40 && !(h.render('p1', 'r1').project?.acceptance); i++) await tick()
  state = h.render('p1', 'r1')
  assert.ok(state.project?.acceptance, 'polling observes acceptance')
  assert.equal(state.project.revision, 2)
  assert.equal(state.events.length, 1, 'the polled detail reconciles without duplicating or clearing stream events')
  h.render('p2', null); h.mount()
  stream.onEvent({ run_id: 'r1', type: 'run.completed', ts: 3, seq: 3 })
  assert.equal(h.render('p2', null).events.length, 0, 'a late callback from the retired generation cannot append')
  h.unmount()
})

// ── project workspace helpers (drafts / stable request ids / test_commands / run facts) ──

function loadHelpers() {
  const source = fs.readFileSync(path.join(__dirname, '../src/projects/helpers.ts'), 'utf8')
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
  const store = {}
  const window = {
    localStorage: {
      getItem: (k) => (k in store ? store[k] : null),
      setItem: (k, v) => { store[k] = String(v) },
      removeItem: (k) => { delete store[k] },
    },
  }
  const module = { exports: {} }
  let uuid = 0
  vm.runInNewContext(compiled, {
    module, exports: module.exports, window, console,
    globalThis: { crypto: { randomUUID: () => `uuid-${++uuid}` } },
    require: () => { throw Error('helpers must stay dependency-free') },
  }, { filename: 'helpers.ts' })
  return { helpers: module.exports, store }
}

test('helpers: unsent drafts persist per project and an empty text clears the stored draft', () => {
  const { helpers } = loadHelpers()
  helpers.saveDraft('p1', 'draft for one')
  helpers.saveDraft('p2', 'draft for two')
  assert.equal(helpers.loadDraft('p1'), 'draft for one')
  assert.equal(helpers.loadDraft('p2'), 'draft for two')
  helpers.saveDraft('p1', '')
  assert.equal(helpers.loadDraft('p1'), null, 'cleared draft must not resurrect on reload')
  assert.equal(helpers.loadDraft('p2'), 'draft for two', 'drafts are keyed per project')
})

test('helpers: stable request ids survive retries and are cleared only after success', () => {
  const { helpers } = loadHelpers()
  assert.equal(helpers.stableRequestId('p1-turn-r1-change'), helpers.stableRequestId('p1-turn-r1-change'),
    'a retry of the same logical submission must reuse the same request_id')
  assert.notEqual(helpers.stableRequestId('p1-turn-r1-change'), helpers.stableRequestId('p1-turn-r2-change'),
    'a new revision gets a fresh request_id')
  helpers.clearRequestId('p1-turn-r1-change')
  assert.match(helpers.stableRequestId('p1-turn-r1-change'), /^uuid-/, 'after success a fresh id is minted')
})

test('helpers: stable request scopes bind to the exact payload', () => {
  const { helpers } = loadHelpers()
  assert.equal(helpers.turnScope('p1', 1, 'change', 'Add CSV export'), helpers.turnScope('p1', 1, 'change', 'Add CSV export'),
    'an identical retry of the same payload reuses the same logical request id')
  assert.notEqual(helpers.turnScope('p1', 1, 'change', 'Add CSV export'), helpers.turnScope('p1', 1, 'change', 'Add CSV export v2'),
    'editing a failed submission mints a new logical request id')
  assert.notEqual(helpers.turnScope('p1', 1, 'change', 'x'), helpers.turnScope('p1', 1, 'question', 'x'),
    'kind is part of the payload binding')
  assert.notEqual(helpers.turnScope('p1', 1, 'change', 'x'), helpers.turnScope('p2', 1, 'change', 'x'),
    'project is part of the payload binding')
  const base = { title: 't', requirement: 'r', workspace: 'w', testCommandsRaw: '' }
  assert.equal(helpers.createScope(base), helpers.createScope({ ...base }),
    'an identical create retry reuses the same logical request id')
  assert.notEqual(helpers.createScope(base), helpers.createScope({ ...base, requirement: 'r2' }),
    'editing the create form binds a new logical request id')
})

test('helpers: parseTestCommands accepts JSON argv arrays and rejects malformed configuration', () => {
  const { helpers } = loadHelpers()
  assert.equal(helpers.parseTestCommands('').length, 0)
  assert.equal(helpers.parseTestCommands('  ').length, 0)
  assert.equal(JSON.stringify(helpers.parseTestCommands('[["npm","test"],["python","-m","pytest","-q"]]')),
    '[["npm","test"],["python","-m","pytest","-q"]]')
  assert.throws(() => helpers.parseTestCommands('{bad json'), /JSON/)
  assert.throws(() => helpers.parseTestCommands('["npm","test"]'), /argv/)
  assert.throws(() => helpers.parseTestCommands('[["npm",42]]'), /argv/)
  assert.throws(() => helpers.parseTestCommands('[[]]'), /argv/)
})

test('helpers: latestActiveRun follows the newest executable attempt and settles to null', () => {
  const { helpers } = loadHelpers()
  assert.equal(helpers.latestActiveRun(null), null)
  const project = (statuses) => ({ id: 'p', revision: 1, runs: statuses.map((s, i) => ({ run_id: `r${i}`, revision: 1, status: s })) })
  assert.equal(helpers.latestActiveRun(project(['completed', 'running'])), 'r1')
  assert.equal(helpers.latestActiveRun(project(['completed', 'failed'])), null,
    'no run may be followed once every attempt is terminal')
  assert.equal(helpers.latestActiveRun(project(['failed'])), null)
})

test('helpers: lastRunId keeps the newest run available for replay after all attempts settle', () => {
  const { helpers } = loadHelpers()
  assert.equal(helpers.lastRunId(null), null)
  assert.equal(helpers.lastRunId({ id: 'p', revision: 1, runs: [] }), null)
  const project = (statuses) => ({ id: 'p', revision: 1, runs: statuses.map((s, i) => ({ run_id: `r${i}`, revision: 1, status: s })) })
  assert.equal(helpers.lastRunId(project(['completed', 'running'])), 'r1')
  assert.equal(helpers.lastRunId(project(['failed'])), 'r0',
    'terminal runs remain addressable so SSE replay can rebuild progress after a reload')
})

test('hook: changing only the followed run keeps the loaded project and rebuilds the stream', async () => {
  let calls = 0
  const detail = { id: 'p1', revision: 1, runs: [{ run_id: 'r1', revision: 1, status: 'running' }], acceptance: null }
  const h = hookHarness({ project: async () => { calls++; return detail } })
  h.render('p1', null); h.mount(); await tick()
  const first = h.render('p1', null)
  assert.ok(first.project, 'detail loads even before any run is followed')
  // 模拟自动跟随生效: 同一项目, 订阅目标从 null 变为活跃 run
  h.render('p1', 'r1'); h.mount()
  assert.equal(h.subscriptions.length, 1, 'runId change opens the stream')
  assert.equal(h.subscriptions[0].runId, 'r1')
  h.subscriptions[0].onEvent({ run_id: 'r1', type: 'step.started', ts: 1, seq: 1 })
  const state = h.render('p1', 'r1')
  assert.equal(state.project.id, 'p1', 'run-only change must not wipe the loaded project facts')
  assert.equal(state.events.length, 1, 'replayed events rebuild the progress log for the followed run')
  h.unmount()
  assert.equal(h.subscriptions[0].closed, true)
})

test('helpers: only revisions older than the current one count as historical', () => {
  const { helpers } = loadHelpers()
  const p = { id: 'p', revision: 3, runs: [] }
  assert.equal(helpers.isHistoricalSelection(p, 2), true)
  assert.equal(helpers.isHistoricalSelection(p, 3), false, 'the current revision is not history')
  assert.equal(helpers.isHistoricalSelection(p, 4), false)
  assert.equal(helpers.isHistoricalSelection(p, null), false)
  assert.equal(helpers.isHistoricalSelection(null, 1), false)
})

test('helpers: completed execution with a failed acceptance is restartable at the same revision', () => {
  const { helpers } = loadHelpers()
  const p = (runs, acceptance) => ({ id: 'p', revision: 1, runs, acceptance })
  assert.equal(helpers.canRestartAttempt(p([{ run_id: 'r1', revision: 1, status: 'completed' }], { status: 'failed', run_id: 'r1' })),
    true, 'a completed execution rejected by acceptance must offer a same-revision restart')
  assert.equal(helpers.canRestartAttempt(p([{ run_id: 'r1', revision: 1, status: 'completed' }], { status: 'accepted', run_id: 'r1' })),
    false, 'an accepted execution must not offer a restart')
  assert.equal(helpers.canRestartAttempt(p([{ run_id: 'r1', revision: 1, status: 'completed' }], { status: 'failed', run_id: 'r0' })),
    false, 'a failed acceptance from an older run does not restart the newest one')
  assert.equal(helpers.canRestartAttempt(p([{ run_id: 'r1', revision: 1, status: 'running' }], null)), false)
  assert.equal(helpers.canRestartAttempt(p([{ run_id: 'r1', revision: 1, status: 'failed' }], null)), true)
  assert.equal(helpers.canRestartAttempt(p([], null)), true,
    'a draft project with no runs must remain startable')
  assert.equal(helpers.canRestartAttempt(null), false)
})

test('hook: switching to a newly launched run refetches fresh detail and restarts bounded sync while retaining the cached settled project', async () => {
  let calls = 0
  const h = hookHarness({
    project: async () => {
      calls++
      return calls === 1
        ? { id: 'p1', revision: 1, runs: [{ run_id: 'old', revision: 1, status: 'failed' }], acceptance: { status: 'failed', run_id: 'old' } }
        : { id: 'p1', revision: 1, runs: [{ run_id: 'new', revision: 1, status: 'running' }], acceptance: null }
    },
  })
  h.render('p1', 'old'); h.mount(); await tick()
  assert.equal(h.render('p1', 'old').project.runs[0].run_id, 'old')
  h.render('p1', 'new'); h.mount(); await tick()
  const state = h.render('p1', 'new')
  assert.ok(calls >= 2, 'run-only change must fetch fresh detail even when the old poll chain settled')
  assert.equal(state.project.runs[0].run_id, 'new', 'the cached settled project is replaced by the fresh detail')
  assert.equal(state.polling, true, 'bounded synchronization restarts while the new run is active')
  h.unmount()
})

test('hook: manual refresh rebuilds the stream and stale detail responses cannot survive it', async () => {
  let calls = 0
  const gate = deferred()
  const h = hookHarness({
    project: async () => {
      calls++
      return calls <= 2 ? gate.promise : { id: 'p1', revision: 1, runs: [], acceptance: { status: 'accepted' } }
    },
  })
  h.render('p1', 'r1'); h.mount()
  const firstStream = h.subscriptions[0]
  h.render('p1', 'r1').refresh(); await tick()
  h.render('p1', 'r1'); h.mount()
  assert.equal(firstStream.closed, true, 'refresh closes the previous stream')
  gate.resolve({ id: 'p1', revision: 1, runs: [{ run_id: 'r1', revision: 1, status: 'running' }] }); await tick()
  assert.ok(calls >= 2, 'refresh issued its own detail request beyond the initial gated load')
  for (let i = 0; i < 20 && !(h.render('p1', 'r1').project?.acceptance); i++) await tick()
  const state = h.render('p1', 'r1')
  assert.ok(state.project?.acceptance, 'refreshed selection settles on the fresh detail')
  assert.equal(state.project.id, 'p1')
  assert.equal(h.subscriptions[1].runId, 'r1', 'refresh rebuilt the stream for the same run')
  h.unmount()
  assert.equal(h.subscriptions[1].closed, true)
})
