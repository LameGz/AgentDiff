import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { api, ApiError } from '../src/types.ts'

const originalFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = originalFetch })

test('result returns a Markdown delivery package as text', async () => {
  const markdown = '# Delivery\n\nA complete result.\n'
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/runs/example/result')
    assert.equal(options.cache, 'no-store')
    return new Response(markdown, { headers: { 'Content-Type': 'text/markdown' } })
  }
  assert.equal(await api.result('example'), markdown)
})

test('result preserves text that happens to be valid JSON', async () => {
  globalThis.fetch = async () => new Response('{"artifact": true}')
  assert.equal(await api.result('example'), '{"artifact": true}')
})

test('result rejects structured API errors instead of returning error text', async () => {
  globalThis.fetch = async () => Response.json({ detail: { message: 'Run not found' } }, { status: 404 })
  await assert.rejects(api.result('missing'), (error) =>
    error instanceof ApiError && error.message === 'Run not found')
})

test('result uses an actionable fallback for non-JSON error responses', async () => {
  globalThis.fetch = async () => new Response('Bad gateway', { status: 502 })
  await assert.rejects(api.result('example'), (error) =>
    error instanceof ApiError && error.message === 'GET /api/runs/example/result 502')
})

function captureRunRequest() {
  let request
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/run')
    assert.equal(options.method, 'POST')
    assert.equal(options.headers['Content-Type'], 'application/json')
    request = JSON.parse(options.body)
    return Response.json({ run_id: 'created' })
  }
  return () => request
}

test('auto runs serialize preferences independently from pinned packs and flow', async () => {
  const request = captureRunRequest()
  assert.deepEqual(await api.run('', 'Build a report', ['pinned-pack'], ['preferred-skill']), { run_id: 'created' })
  assert.deepEqual(request(), {
    requirement: 'Build a report', flow: [], packs: ['pinned-pack'], preferences: ['preferred-skill'],
  })
})

test('template runs send the template, pins and preferences without an explicit flow', async () => {
  const request = captureRunRequest()
  await api.run('report', 'Build a report', ['pinned-pack'], ['preferred-skill'])
  assert.deepEqual(request(), {
    template: 'report', requirement: 'Build a report', packs: ['pinned-pack'], preferences: ['preferred-skill'],
  })
})

test('existing three-argument callers keep the third argument as packs', async () => {
  const request = captureRunRequest()
  await api.run('', 'Build a report', ['legacy-pack'])
  assert.deepEqual(request(), {
    requirement: 'Build a report', flow: [], packs: ['legacy-pack'], preferences: [],
  })
})
