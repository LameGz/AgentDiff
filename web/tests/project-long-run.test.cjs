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

test('long run: bounded polling is not an acceptance timeout while execution remains active',async()=>{
 let done=false,calls=0
 const h=harness({project:async()=>{calls++;return {id:'p',revision:1,runs:[{run_id:'r',status:done?'completed':'running'}],acceptance:done?{run_id:'r',status:'accepted',revision:1}:null}}})
 h.render();h.mount();await tick()
 for(let i=0;i<65;i++)await h.advance()
 assert.equal(calls,61);assert.equal(h.render().polling,false)
 assert.equal(h.render().error,null,'normal long execution is not a failed acceptance sync')
 done=true;h.subs[0].onEvent({run_id:'r',seq:500,ts:500,type:'run.completed'});await tick()
 assert.equal(h.render().project.acceptance.status,'accepted');h.unmount()
})