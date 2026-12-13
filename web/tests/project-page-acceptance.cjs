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

test('page: late turn reply cannot clear another project draft or select its run',async()=>{
 const reply=deferred(),h=harness('ProjectPage',{projectTurn:()=>reply.promise});h.setProject(proj('a'))
 h.render(props('a'));h.flush();let tree=h.render(props('a'));input(tree).props.onChange({target:{value:'change A'}})
 tree=h.render(props('a'));input(tree).props.onKeyDown({key:'Enter',shiftKey:false,preventDefault(){}})
 h.setProject(proj('b'));h.storage.set('at-proj-draft-b','draft B');h.render(props('b'));h.flush();h.render(props('b'))
 reply.resolve({run_id:'run-a'});await tick();tree=h.render(props('b'))
 assert.equal(input(tree).props.value,'draft B');assert.notEqual(h.streamRuns.at(-1).run,'run-a')
})

test('delivery: real no_change acceptance is displayed as verified unchanged',()=>{
 const h=harness('ProjectDelivery'),p=proj();p.acceptance={status:'no_change',run_id:'r',revision:1}
 assert.match(text(h.render({project:p,selectedRevision:null})),/已验证无需改动/)
})

test('delivery: new attempt uses its own failed checks rather than an older accepted delivery',()=>{
 const h=harness('ProjectDelivery'),p=proj();p.acceptance={status:'failed',run_id:'new',checks:[{argv:['NEW'],ok:false,returncode:1}]}
 p.history=[{revision:1,attempts:[],delivery:{run_id:'old',checks:[{argv:['OLD'],ok:true,returncode:0}]}}]
 const content=text(h.render({project:p,selectedRevision:null}));assert.match(content,/NEW/);assert.doesNotMatch(content,/OLD/)
})

test('delivery: incomplete coverage reason is visible to the user',()=>{
 const h=harness('ProjectDelivery'),p=proj();p.acceptance={status:'needs_acceptance',reason:'snapshot truncated: 500 files',coverage:{complete:false}}
 assert.match(text(h.render({project:p,selectedRevision:null})),/snapshot truncated/)
})

test('delivery: cached Markdown from an old run is cleared on a new selection',async()=>{
 const h=harness('ProjectDelivery',{result:async id=>'REPORT-'+id}),p=proj('a');p.acceptance={status:'accepted',run_id:'old'}
 let tree=h.render({project:p,selectedRevision:null});h.flush();nodes(tree).find(n=>n.type==='button'&&n.props.onClick).props.onClick();await tick()
 const q=proj('b');q.acceptance={status:'accepted',run_id:'new'};h.render({project:q,selectedRevision:null});h.flush();tree=h.render({project:q,selectedRevision:null})
 assert.doesNotMatch(text(tree),/REPORT-old/)
})
