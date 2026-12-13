import assert from 'node:assert/strict'
import { test,afterEach } from 'node:test'
import { api,ApiError } from '../src/types.ts'
const originalFetch=globalThis.fetch
afterEach(()=>{globalThis.fetch=originalFetch})

test('project change submits the stable request ID and expected revision',async()=>{
  let captured
  globalThis.fetch=async(url,options)=>{captured={url,body:JSON.parse(options.body)};return Response.json({turn_id:'turn',run_id:'run',revision:2})}
  const body={request_id:'retry-me',kind:'change',expected_revision:1,text:'Add CSV export'}
  const result=await api.projectTurn('project-id',body)
  assert.deepEqual(captured,{url:'/api/projects/project-id/turns',body})
  assert.equal(result.revision,2)
})

test('project question keeps its explicit readonly kind',async()=>{
  globalThis.fetch=async(url,options)=>{
    assert.equal(url,'/api/projects/project-id/turns')
    assert.equal(JSON.parse(options.body).kind,'question')
    return Response.json({kind:'question',run_id:null,revision:1})
  }
  assert.equal((await api.projectTurn('project-id',{request_id:'q',kind:'question',expected_revision:1,text:'Progress?'})).run_id,null)
})

test('project API preserves conflict status so the UI can retain and retry its draft',async()=>{
  globalThis.fetch=async()=>Response.json({detail:'Project revision changed'},{status:409})
  await assert.rejects(api.projectTurn('p',{request_id:'stale',kind:'change',expected_revision:1,text:'Change'}),
    e=>e instanceof ApiError && e.status===409 && e.message==='Project revision changed')
})

test('history is read from the current project response without a second source of truth',async()=>{
  const history=[{revision:1,attempts:[{run_id:'v1',acceptance:{status:'accepted'}}]}]
  globalThis.fetch=async(url,options)=>{
    assert.equal(url,'/api/projects/project-id');assert.equal(options.cache,'no-store')
    return Response.json({id:'project-id',revision:2,history})
  }
  assert.deepEqual((await api.project('project-id')).history,history)
})

test('project navigation round-trips a historical revision and preserves legacy run links',async()=>{
  const {parseNavigation,formatProjectHash}=await import('../src/navigation.ts')
  assert.deepEqual(parseNavigation(formatProjectHash('project-id',2)),{page:'project',projectId:'project-id',revision:2})
  assert.deepEqual(parseNavigation('#watch=run-1'),{page:'compose',runId:'run-1'})
  assert.deepEqual(parseNavigation('#project=project-id&revision=bad'),{page:'project',projectId:'project-id'})
  assert.deepEqual(parseNavigation(''),{page:'compose'})
})
