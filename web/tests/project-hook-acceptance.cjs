const assert=require('node:assert/strict')
const {test}=require('node:test')
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm')
let ts
try{ts=require('typescript')}catch{ts=require(path.resolve(__dirname,'../../agent-tree/web/node_modules/typescript'))}
const webRoot=fs.existsSync(path.resolve(__dirname,'../src/projects/useProject.ts'))?path.resolve(__dirname,'..'):path.resolve(__dirname,'../ui-repo/web')
const hookFile=path.join(webRoot,'src/projects/useProject.ts')
const tick=()=>new Promise(resolve=>setImmediate(resolve))
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b});return {promise,resolve,reject}}

function harness(overrides={}){
 const cells=[],effects=[],subs=[],timers=new Map();let cursor=0,nextTimer=0
 const same=(a,b)=>a&&b&&a.length===b.length&&a.every((v,i)=>Object.is(v,b[i]))
 const hooks={
  useState(value){const i=cursor++;if(!cells[i])cells[i]={value:typeof value==='function'?value():value};return[cells[i].value,v=>{cells[i].value=typeof v==='function'?v(cells[i].value):v}]},
  useRef(value){const i=cursor++;if(!cells[i])cells[i]={current:value};return cells[i]},
  useCallback(fn,deps){const i=cursor++;if(!cells[i]||!same(cells[i].deps,deps))cells[i]={deps,fn};return cells[i].fn},
  useEffect(fn,deps){const i=cursor++;if(!cells[i]||!same(cells[i].deps,deps)){const previous=cells[i]?.cleanup;cells[i]={deps};effects.push(()=>{previous?.();cells[i].cleanup=fn()})}},
 }
 const api={project:async id=>({id,revision:1,runs:[],acceptance:null}),projects:async()=>({projects:[]}),...overrides}
 const module={exports:{}}
 const code=ts.transpileModule(fs.readFileSync(hookFile,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText
 vm.runInNewContext(code,{module,exports:module.exports,console,
  setTimeout(fn){const id=++nextTimer;timers.set(id,fn);return id},clearTimeout(id){timers.delete(id)},
  require(name){if(name==='react')return hooks;if(name==='../types')return {api,subscribeEvents:(run,onEvent,types,onError)=>{const s={run,onEvent,onError,closed:false};subs.push(s);return()=>{s.closed=true}}};throw Error('Unexpected hook import '+name)},
 })
 function render(id='p',run='r',list=false){cursor=0;return list?module.exports.useProjectList():module.exports.useProject(id,run)}
 return {render,subs,timers,exports:module.exports,mount(){for(const fn of effects.splice(0))fn()},unmount(){for(const c of cells)c?.cleanup?.()},async advance(){const work=[...timers.values()];timers.clear();for(const fn of work)fn();await tick()}}
}

test('project holdout: invalidated acceptance must keep settlement synchronization alive',()=>{
 const h=harness()
 assert.equal(h.exports.needsDetailPoll({revision:2,runs:[{run_id:'new',status:'completed'}],acceptance:{status:'invalidated',run_id:'old',revision:1}}),true)
 assert.equal(h.exports.needsDetailPoll({revision:2,runs:[{run_id:'new',status:'completed'}],acceptance:{status:'accepted',run_id:'old',revision:1}}),true)
})

test('project holdout: queued stream callbacks after disposal cannot add events',async()=>{
 const h=harness();h.render();h.mount();await tick();h.unmount()
 h.subs[0].onEvent({run_id:'r',seq:1,ts:1,type:'step.completed'})
 assert.equal(h.render().events.length,0)
})

test('project holdout: late detail after disposal cannot update the selected project',async()=>{
 const d=deferred();const h=harness({project:()=>d.promise});h.render();h.mount();h.unmount()
 d.resolve({id:'retired',revision:1,runs:[]});await tick()
 assert.equal(h.render().project,null)
})

test('project holdout: SSE replay duplicates are rendered once',async()=>{
 const h=harness();h.render();h.mount();await tick()
 const e={run_id:'r',seq:5,ts:1,type:'step.completed',step:'build'}
 h.subs[0].onEvent(e);h.subs[0].onEvent({...e})
 assert.equal(h.render().events.length,1)
 h.unmount()
})

test('project holdout: older project reply cannot overwrite a newer selection',async()=>{
 const a=deferred(),b=deferred();const h=harness({project:id=>id==='a'?a.promise:b.promise})
 h.render('a','ra');h.mount();h.render('b','rb');h.mount()
 b.resolve({id:'b',revision:1,runs:[]});await tick();a.resolve({id:'a',revision:1,runs:[]});await tick()
 assert.equal(h.render('b','rb').project.id,'b');h.unmount()
})

test('project holdout: disposed project list cannot accept an old request',async()=>{
 const d=deferred();const h=harness({projects:()=>d.promise});h.render(null,null,true);h.mount();h.unmount()
 d.resolve({projects:[{id:'retired'}]});await tick()
 assert.equal(h.render(null,null,true).projects.length,0)
})

test('project holdout: completion after polling budget still requests final acceptance',async()=>{
 let calls=0
 const h=harness({project:async()=>{calls++;return {id:'p',revision:1,runs:[{run_id:'r',status:'running'}],acceptance:null}}})
 h.render();h.mount();await tick()
 for(let i=0;i<65;i++)await h.advance()
 const before=calls
 h.subs[0].onEvent({run_id:'r',seq:100,ts:100,type:'run.completed'});await tick()
 assert.ok(calls>before,'terminal SSE must trigger a fresh project detail even after polling stopped')
 h.unmount()
})
