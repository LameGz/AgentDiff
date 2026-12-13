const assert=require('node:assert/strict'),{test}=require('node:test')
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),ts=require('typescript')
const tick=()=>new Promise(r=>setImmediate(r))
function deferred(){let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve}}
function harness(file,api={}){
 const cells=[],effects=[],storage=new Map(),streamRuns=[];let cursor=0,project=null
 const same=(a,b)=>a&&b&&a.length===b.length&&a.every((v,i)=>Object.is(v,b[i]))
 const hooks={useState(v){const i=cursor++;if(!cells[i])cells[i]={v:typeof v==='function'?v():v};return[cells[i].v,n=>{cells[i].v=typeof n==='function'?n(cells[i].v):n}]},useRef(v){const i=cursor++;return cells[i]??(cells[i]={current:v})},useCallback(fn,deps){const i=cursor++;if(!cells[i]||!same(cells[i].deps,deps))cells[i]={deps,fn};return cells[i].fn},useMemo(fn,deps){const i=cursor++;if(!cells[i]||!same(cells[i].deps,deps))cells[i]={deps,v:fn()};return cells[i].v},useEffect(fn,deps){const i=cursor++;if(!cells[i]||!same(cells[i].deps,deps)){const old=cells[i]?.cleanup;cells[i]={deps};effects.push(()=>{old?.();cells[i].cleanup=fn()})}}}
 const jsx=(type,props)=>({type,props}),window={localStorage:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)}}
 const modules={};function load(name){if(modules[name])return modules[name];const module={exports:{}};modules[name]=module.exports
 const code=ts.transpileModule(fs.readFileSync(path.join(__dirname,'../src/projects',name+'.tsx').replace('helpers.tsx','helpers.ts'),'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}}).outputText
 vm.runInNewContext(code,{module,exports:module.exports,console,window,globalThis:{crypto:{randomUUID:()=>`id-${Math.random()}`}},require(dep){if(dep==='react')return hooks;if(dep==='react/jsx-runtime')return {jsx,jsxs:jsx};if(dep==='../types')return {api};if(dep==='./helpers')return load('helpers');if(dep==='./useProject')return {useProject:(id,run)=>{streamRuns.push({id,run});return {project,events:[],refresh(){},loading:false,error:null}},useProjectList:()=>({projects:[],loading:false,error:null,refresh(){}})};if(dep==='@/lib/utils')return {cn:(...args)=>args.join(' ')};return new Proxy({},{get:(_,n)=>String(n)})}})
 return modules[name]=module.exports}
 const mod=load(file)
 function render(p){cursor=0;return mod[file](p)}
 return {render,streamRuns,storage,setProject(p){project=p},flush(){for(const fn of effects.splice(0))fn()},dispose(){for(const c of cells)c?.cleanup?.()}}
}
function nodes(n){if(n==null||typeof n!=='object')return [];if(Array.isArray(n))return n.flatMap(nodes);return [n,...nodes(n.props?.children)]}
function text(n){if(n==null||typeof n==='boolean')return '';if(Array.isArray(n))return n.map(text).join('');if(typeof n!=='object')return String(n);if(typeof n.type==='function')return text(n.type(n.props));return text(n.props?.children)}
const proj=(id='p',revision=1)=>({id,revision,title:id,status:'accepted',requirements:['build'],messages:[],runs:[],turns:[],history:[],test_commands:[['python','test.py']],acceptance:null})
const props=id=>({projectId:id,onOpen(){},onBack(){}})
function input(tree){return nodes(tree).find(n=>n.type==='Textarea'&&n.props.onKeyDown)}


test('integration: changing selection retires sending state immediately',()=>{
 const reply=deferred(),h=harness('ProjectPage',{projectTurn:()=>reply.promise});h.setProject(proj('a'))
 h.render(props('a'));h.flush();let tree=h.render(props('a'));input(tree).props.onChange({target:{value:'change A'}})
 tree=h.render(props('a'));input(tree).props.onKeyDown({key:'Enter',shiftKey:false,preventDefault(){}})
 h.setProject(proj('b'));h.render(props('b'));h.flush();tree=h.render(props('b'))
 assert.equal(!!input(tree).props.disabled,false)
 reply.resolve({run_id:'run-a'})
})
test('integration: A to B to A cannot admit a reply from retired A generation',async()=>{
 const reply=deferred(),h=harness('ProjectPage',{projectTurn:()=>reply.promise});h.setProject(proj('a'))
 h.render(props('a'));h.flush();let tree=h.render(props('a'));input(tree).props.onChange({target:{value:'old A'}})
 tree=h.render(props('a'));input(tree).props.onKeyDown({key:'Enter',shiftKey:false,preventDefault(){}})
 h.setProject(proj('b'));h.render(props('b'));h.flush();h.render(props('b'))
 h.storage.set('at-proj-draft-a','new A draft');h.setProject(proj('a'));h.render(props('a'));h.flush();h.render(props('a'))
 reply.resolve({run_id:'retired-run-a'});await tick();tree=h.render(props('a'))
 assert.equal(input(tree).props.value,'new A draft');assert.notEqual(h.streamRuns.at(-1).run,'retired-run-a')
})
test('integration: planning is rendered from durable project projection',()=>{
 const h=harness('ProjectPage'),p=proj();p.planning={run:'real-run',mode:'incremental',change_summary:'ONLY CSV DELTA',affected_paths:['csv.py'],reused_tasks:[{task_id:'original',source_run:'source-run',files:{'old.py':'hash'},reason:'kept'}]};h.setProject(p)
 h.render(props('p'));h.flush();const s=text(h.render(props('p')))
 assert.match(s,/ONLY CSV DELTA/);assert.match(s,/original/)
})
test('integration: completed execution with failed acceptance offers same-revision restart',()=>{
 const h=harness('ProjectPage'),p=proj();p.runs=[{run_id:'bad-review',revision:1,status:'completed'}];p.status='failed';p.acceptance={status:'failed',run_id:'bad-review',revision:1,reason:'review rejected'};h.setProject(p)
 h.render(props('p'));h.flush();const tree=h.render(props('p'))
 assert.ok(nodes(tree).some(n=>n.props?.onClick&&/重启本轮|重新执行|重试本轮/.test(text(n))),text(tree))
})
test('integration: late creation cannot navigate away from a new selection',async()=>{
 const reply=deferred(),opened=[],h=harness('ProjectPage',{projectCreate:()=>reply.promise,projectRun:async()=>({run_id:'created-run'})});h.setProject(proj('a'))
 const pa={...props('a'),onOpen:id=>opened.push(id)};h.render(pa);h.flush();let tree=h.render(pa)
 const dialog=nodes(tree).find(n=>n.type?.name==='CreateDialog');const work=dialog.props.onSubmit({title:'new',requirement:'build',workspace:'',testCommandsRaw:''})
 h.setProject(proj('b'));h.render(props('b'));h.flush();h.render(props('b'))
 reply.resolve({id:'new-project'});await work;await tick();assert.deepEqual(opened,[])
})
