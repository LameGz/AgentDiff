const assert=require('node:assert/strict'),{test}=require('node:test')
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),ts=require('typescript')
function load(name){
 const module={exports:{}}
 const code=ts.transpileModule(fs.readFileSync(path.join(__dirname,'../src',name+(name==='LivePanel'?'.tsx':'.ts')),'utf8'),{
  compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}}).outputText
 const jsx=(type,props)=>({type,props})
 vm.runInNewContext(code,{module,exports:module.exports,console,Date,
  require(n){if(n==='react')return {useMemo:f=>f(),useRef:v=>({current:v}),useState:v=>[typeof v==='function'?v():v,()=>{}],useEffect:()=>{}};
   if(n==='react/jsx-runtime')return {jsx,jsxs:jsx,Fragment:'fragment'};
   if(n==='./forks')return load('forks');throw Error(n)}})
 return module.exports
}
function text(n){if(n==null||typeof n==='boolean')return '';if(Array.isArray(n))return n.map(text).join('');if(typeof n==='object')return text(n.props?.children);return String(n)}
test('live panel respects coordinator/reviewer facts, overflow and incomplete usage',()=>{
 let seq=0;const evts=[]
 const emit=(type,fields={})=>evts.push({type,seq:++seq,ts:seq,run_id:'r',...fields})
 emit('run.started',{steps:['plan','t-lead','t-code','t-docs','t-check','review']})
 for(const [step,role] of [['t-lead','coordinator'],['t-code','worker'],['t-docs','worker'],['t-check','reviewer'],['review','reviewer']]){
  emit('model.routing.decision',{step,role,selected:'chief'})
  emit('step.started',{step,title:step,provider:'chief'})
  emit('step.completed',{step,provider:'chief',chars:10})
 }
 emit('model.call',{provider:'chief',usage_missing:true,cost_unknown:true})
 emit('run.completed')
 const output=text(load('LivePanel').LivePanel({evts,skills:{},providers:{chief:{name:'chief',tier:'heavy',price_in:0,price_out:0}}}))
 assert.match(output,/COORD · 协调/)
 assert.match(output,/AUDIT · 审查/)
 assert.doesNotMatch(output,/AUDIT · 中档/)
 assert.match(output,/1 个节点未展开/)
 assert.match(output,/用量\/费用未完整记录/)
})
test('fork evidence distinguishes policy fallback from accepted fit-and-cost choice',()=>{
 const {forkRow}=load('forks')
 const fallback=forkRow({type:'step.routed',provider:'small',by:'policy-fallback',p:.95})
 assert.equal(fallback.verdict,'split');assert.match(fallback.desc,/policy-fallback/)
 const fit=forkRow({type:'step.routed',provider:'small',by:'jev-fit-cost',p:.3})
 assert.equal(fit.label,'fit + cost');assert.equal(fit.p,null)
})
