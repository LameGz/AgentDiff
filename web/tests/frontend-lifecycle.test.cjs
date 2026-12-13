// Deterministic lifecycle checks against the real hook/component source; no network or DOM.
const assert = require('node:assert/strict')
const { test } = require('node:test')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')

const tick = () => new Promise(resolve => setImmediate(resolve))
const deferred = () => { let resolve, reject; const promise = new Promise((a,b) => { resolve=a; reject=b }); return {promise,resolve,reject} }

function harness(filename, overrides = {}, storage = {}) {
  const cells = [], cleanups = [], pending = [], subscriptions = [], liveRuns = []
  let cursor = 0
  const changed = (a,b) => !a || !b || a.length!==b.length || a.some((v,i)=>!Object.is(v,b[i]))
  const hooks = {
    useState(initial) {
      const i=cursor++
      if (!cells[i]) cells[i]={value:typeof initial==='function'?initial():initial}
      return [cells[i].value, value => { cells[i].value=typeof value==='function'?value(cells[i].value):value }]
    },
    useRef(value) { const i=cursor++; if(!cells[i])cells[i]={current:value}; return cells[i] },
    useCallback(fn,deps) { const i=cursor++; if(!cells[i]||changed(cells[i].deps,deps))cells[i]={deps,fn}; return cells[i].fn },
    useMemo(fn,deps) { const i=cursor++; if(!cells[i]||changed(cells[i].deps,deps))cells[i]={deps,value:fn()}; return cells[i].value },
    useEffect(fn,deps) { const i=cursor++; if(!cells[i]||changed(cells[i].deps,deps)){ cells[i]={deps}; pending.push(fn) } },
  }
  const api = {
    skills:async()=>({cats:[]}),providers:async()=>({providers:[]}),agents:async()=>({agents:[]}),
    runs:async()=>({runs:[]}),eventsAll:async()=>[],run:async()=>({run_id:'new-run'}),...overrides,
  }
  const subscribeEvents = (runId,onEvent,types=[]) => {
    const s={runId,onEvent,types,closed:false}; subscriptions.push(s)
    return ()=>{s.closed=true}
  }
  const localStorage = {getItem:key=>storage[key]??null,setItem:(key,value)=>{storage[key]=value}}
  const window = {location:new URL('http://127.0.0.1:18102/'),localStorage,addEventListener(){},removeEventListener(){}}
  window.history = {state:null,replaceState(_state,_title,url){window.location.href=new URL(url,window.location).href},
    pushState(_state,_title,url){window.location.href=new URL(url,window.location).href}}
  const jsx=(type,props)=>({type,props})
  const module={exports:{}}
  const source=fs.readFileSync(path.join(__dirname,'../src',filename),'utf8')
  const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2022}}).outputText
  vm.runInNewContext(compiled,{
    module,exports:module.exports,window,localStorage,history:window.history,URL,console,
    setInterval:()=>1,clearInterval(){},setTimeout,clearTimeout,
    require(name){
      if(name==='react')return hooks
      if(name==='react/jsx-runtime')return {jsx,jsxs:jsx,Fragment:'Fragment'}
      if(name==='./types')return {api,subscribeEvents}
      if(name==='lucide-react')return {Bot:'Bot'}
      if(name==='./TermLog')return {TermLog:'QA.TermLog'}
      if(name==='./RichInput')return {RichInput:'QA.RichInput'}
      throw Error('Unexpected test import: '+name)
    },
  },{filename})
  function render(){cursor=0; return filename==='state.ts'?module.exports.useApp():module.exports.LivePage({liveRun:null,setLiveRun:id=>liveRuns.push(id),dark:false})}
  function mount(){for(const fn of pending.splice(0)){const cleanup=fn();if(cleanup)cleanups.push(cleanup)}}
  const unmount=()=>cleanups.splice(0).forEach(fn=>fn())
  return {render,mount,unmount,subscriptions,liveRuns,window}
}

function find(node,type){
  if(!node||typeof node!=='object')return null
  if(Array.isArray(node)){for(const v of node){const hit=find(v,type);if(hit)return hit}return null}
  if(node.type===type)return node
  return find(node.props?.children,type)
}
const input=tree=>{const result=find(tree,'QA.RichInput');assert.ok(result,'LIVE input exists');return result.props}
const event=run_id=>({run_id,type:'step.completed',step:'build',ts:1,seq:1,provider:'test',chars:3})
const mounted=h=>{h.render();h.mount();return h}

test('state: real SSE subscriptions include adaptive role and handoff facts',()=>{
  const h=mounted(harness('state.ts'));h.render().watch('r')
  const subscription=h.subscriptions[0]
  for(const type of ['model.routing.decision','model.pool.snapshot','project.execution.handoff','project.budget.exhausted']) assert.ok(subscription.types.includes(type),type)
  subscription.onEvent({run_id:'r',type:'model.routing.decision',step:'t-lead',role:'coordinator',ts:1,seq:1})
  assert.equal(Object.values(h.render().events)[0].role,'coordinator')
})

test('state: a retired run callback cannot contaminate the selected run',()=>{
  const h=mounted(harness('state.ts'));h.render().watch('old');const old=h.subscriptions[0]
  h.render().watch('new');h.subscriptions[1].onEvent(event('new'));old.onEvent(event('old'))
  assert.deepEqual(Object.values(h.render().events).map(e=>e.run_id),['new'])
})
test('state: rewatching the same run retires the previous subscription generation',()=>{
  const h=mounted(harness('state.ts'));h.render().watch('same');const old=h.subscriptions[0]
  h.render().watch('same');old.onEvent(event('same'))
  assert.equal(Object.keys(h.render().events).length,0)
})
test('state: unwatch retires queued stream callbacks and clears its deep link',()=>{
  const h=mounted(harness('state.ts'));h.render().watch('old');const old=h.subscriptions[0]
  h.render().unwatch();old.onEvent(event('old'))
  assert.equal(Object.keys(h.render().events).length,0)
  assert.equal(h.window.location.hash,'')
})
test('state: selecting a run persists the supported deep link for reload',()=>{
  const h=mounted(harness('state.ts'));h.render().watch('run-123')
  assert.equal(h.window.location.hash,'#watch=run-123')
})
test('state: malformed persisted preferences cannot crash skill rendering',()=>{
  for(const raw of ['{}','null','12','"oops"']){
    const h=harness('state.ts',{}, {'at-flow6':raw,'at-pins':raw});const app=h.render()
    assert.ok(Array.isArray(app.prefs)&&Array.isArray(app.pins),'preferences/pins must remain arrays: '+raw)
    assert.equal(app.prefs.length,0)
  }
})
test('LIVE: a failed launch removes the mounting indicator and displays the error',async()=>{
  const h=mounted(harness('LivePage.tsx',{run:async()=>{throw Error('offline-test-error')}}))
  input(h.render()).onSend('bounded test');await tick()
  const tree=h.render()
  assert.ok(JSON.stringify(find(tree,'QA.TermLog').props.lines).includes('offline-test-error'))
  assert.ok(!JSON.stringify(tree).includes('正在后台挂载编排工作流'),'failed request left a permanent spinner')
})
test('LIVE: late initial replay cannot replace a newly launched run',async()=>{
  const old=deferred();const h=harness('LivePage.tsx',{runs:()=>old.promise})
  h.render();h.mount();input(h.render()).onSend('new request');await tick()
  old.resolve({runs:[{run_id:'old-run',status:'completed'}]});await tick()
  assert.equal(h.liveRuns.at(-1),'new-run')
  assert.ok(!JSON.stringify(h.render()).includes('[回放] 最近编排 old-run'))
  h.unmount()
})
test('LIVE: two immediate sends cannot launch overlapping requests',async()=>{
  const launch=deferred();let calls=0
  const h=mounted(harness('LivePage.tsx',{run:()=>{calls++;return launch.promise}}))
  const send=input(h.render()).onSend;send('first');send('duplicate')
  assert.equal(calls,1,'duplicate request may duplicate model work and spending')
  launch.resolve({run_id:'new-run'});await tick()
})
test('LIVE: unmounted launch cannot open a stream or update the host',async()=>{
  const launch=deferred();const h=harness('LivePage.tsx',{run:()=>launch.promise})
  h.render();h.mount();input(h.render()).onSend('pending request');h.unmount()
  launch.resolve({run_id:'new-run'});await tick()
  assert.equal(h.subscriptions.length,0)
  assert.equal(h.liveRuns.length,0)
})

test('auditor: disposed root state cannot accept a queued stream callback',()=>{
  const h=mounted(harness('state.ts'));h.render().watch('old');const old=h.subscriptions[0]
  h.unmount();old.onEvent(event('old'))
  assert.equal(Object.keys(h.render().events).length,0)
})
test('auditor: a late replay body cannot append old lines after a new launch',async()=>{
  const body=deferred()
  const h=harness('LivePage.tsx',{runs:async()=>({runs:[{run_id:'old-run',status:'completed'}]}),eventsAll:()=>body.promise})
  h.render();h.mount();await tick();input(h.render()).onSend('new request');await tick()
  body.resolve([{...event('old-run'),type:'step.failed',error:'AUDITOR_OLD_REPLAY'}]);await tick()
  assert.ok(!JSON.stringify(h.render()).includes('AUDITOR_OLD_REPLAY'))
  assert.equal(h.liveRuns.at(-1),'new-run')
  h.unmount()
})
test('auditor: retired stream cannot change a newer pending launch state',async()=>{
  const next=deferred();let n=0
  const h=harness('LivePage.tsx',{run:async()=>++n===1?{run_id:'first'}:await next.promise})
  h.render();h.mount();input(h.render()).onSend('first');await tick()
  const old=h.subscriptions[0];old.onEvent({...event('first'),type:'run.started'})
  input(h.render()).onSend('second')
  old.onEvent({...event('first'),type:'step.failed',error:'AUDITOR_OLD_STREAM'})
  const tree=h.render()
  assert.ok(JSON.stringify(tree).includes('正在后台挂载编排工作流'))
  assert.ok(!JSON.stringify(tree).includes('AUDITOR_OLD_STREAM'))
  next.resolve({run_id:'second'});await tick();h.unmount()
})
