"""Opt-in paired benchmark, using AgentDiff Runner and ProjectService themselves.

python -m benchmarks.run --run-live --output /absolute/path/out
Keys stay in environment; see README.md in this folder. Never part of normal CI.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .cases import CASES, SMOKE_LEDGER, SMOKE_WAREHOUSE
from .meter import ApiMeter, summarize

HERE=Path(__file__).resolve().parent
MODELS={'glm-5.3':(1.4,4.4,.26),'glm-5.3-flash':(.15,.5,.03)}


def validate_selection(cases):
    if 'revision' in cases and 'warehouse' not in cases:
        raise ValueError('revision requires warehouse in the same benchmark invocation')


def baseline_kind(previous):
    if previous is None:
        return 'missing_baseline'
    checks=previous.get('grade') or {}
    qualified=(previous.get('status')=='completed' and previous.get('smoke_integrity')
               and checks.get('total',0)>0 and checks.get('passed')==checks.get('total')
               and previous.get('project_status') in (None,'accepted'))
    return 'incremental' if qualified else 'recovery_after_failed_baseline'


def write(path,value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def read_rows(path):
    if not Path(path).exists():return []
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def providers():
    from app.router import Provider
    def api(name,model,tier):
        prices=MODELS[model]
        return Provider(name=name,base_url='https://open.bigmodel.cn/api/paas/v4',api_key=os.environ['ZAI_API_KEY'],
            model=model,tier=tier,max_tokens=8192,temperature=0,price_in=prices[0],price_out=prices[1],price_cache=prices[2],
            extra={'thinking':{'type':'enabled' if model=='glm-5.3' else 'disabled'},'reasoning_effort':'low','max_tokens':8192})
    def cli(name,model,tier,prices=(0,0,0)):
        command='"'+sys.executable.replace('\\','/')+'" "'+str(HERE/'worker.py').replace('\\','/')+'" '+model
        return Provider(name=name,base_url='',api_key='',model=model,kind='cli',tier=tier,cmd=command,timeout=510,
                        price_in=prices[0],price_out=prices[1],price_cache=prices[2])
    return {p.name:p for p in [api('chief-glm53','glm-5.3','heavy'),api('audit-flash','glm-5.3-flash','mid'),
        cli('free-flash','opencode/glm-5.3-flash-free','light'),
        cli('cheap-flash','bigmodel/glm-5.3-flash','mid',MODELS['glm-5.3-flash']),
        cli('command-haiku','commandcode/claude-haiku-4-5-20251001','mid',(1,5,.1)),
        cli('chief-worker','bigmodel/glm-5.3','heavy',MODELS['glm-5.3'])]}


def usage(output,start,end):
    rows=[r for r in read_rows(output/'api.jsonl') if start<=r['started']<=end]
    native_calls=0;missing_cli=0;unfinished=0;failed_cli=0
    for meta_path in (output/'cli').glob('*.meta.json'):
        meta=json.loads(meta_path.read_text())
        if not start<=meta['started']<=end:continue
        native_calls+=1;found=0;starts=0
        failed_cli+=int(meta.get('returncode')!=0)
        for row in read_rows(meta_path.with_name(meta_path.name.replace('.meta.json','.jsonl'))):
            starts+=int(row.get('type')=='step_start')
            if row.get('type')=='step_finish':
                p=row.get('part',{});found+=1
                rows.append({'channel':'cli','model':meta['model'],'usage':p.get('tokens'),
                             'reported_cost':p.get('cost'),'reason':p.get('reason'),'trace':meta_path.stem})
        unfinished+=max(0,starts-found)
        if not found:
            missing_cli+=1
            rows.append({'channel':'cli','model':meta['model'],'usage':None,'trace':meta_path.stem})
    counts=summarize(rows);counts.update(native_invocations=native_calls,cli_without_finish=missing_cli,
                                        native_unfinished_steps=unfinished,native_failed_invocations=failed_cli)
    known=0.;unknown=[]
    for r in rows:
        model=r['model'].split('/',1)[-1] if r['channel']=='cli' else r['model']
        if model in MODELS:
            from .meter import normalize_api,normalize_cli
            n=normalize_cli(r.get('usage')) if r['channel']=='cli' else normalize_api(r.get('usage') or {})
            pi,po,pc=MODELS[model]
            known+=(max(0,n['input']-n['cache_read'])*pi+n['cache_read']*pc+n['output']*po)/1e6
        elif model in ['glm-5.3-flash-free','jev-1.13-free']:pass
        else:unknown.append(model)
    counts.update(reference_known_usd=round(known,6),unknown_price_models=sorted(set(unknown)),
                  price_basis='Z.AI international list-price reference; BigModel/Command account bill not queried')
    return counts,rows


def await_run(base,rid,service=None,pid=None,timeout=900):
    from app import run_control
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        state=run_control.read_state(str(base),rid)
        if state.get('status') in ['completed','failed','cancelled','interrupted']:
            if service:
                project=service.get(pid)
                if project.get('status') in ['running','planning']:time.sleep(.3);continue
            return state
        time.sleep(.5)
    run_control.request_cancel(str(base),rid)
    grace=time.monotonic()+30
    while time.monotonic()<grace:
        state=run_control.read_state(str(base),rid)
        if state.get('status') in ['completed','failed','cancelled','interrupted']:break
        time.sleep(.2)
    return {**run_control.read_state(str(base),rid),'benchmark_timeout':True}


def grade(case,workspace,folder):
    proc=subprocess.run([sys.executable,str(HERE/'grade.py'),case,str(workspace)],capture_output=True,text=True,encoding='utf-8',timeout=60)
    (folder/'grade.stdout.txt').write_text(proc.stdout,encoding='utf-8')
    (folder/'grade.stderr.txt').write_text(proc.stderr,encoding='utf-8')
    try:return json.loads(proc.stdout)
    except ValueError:return {'passed':0,'total':1,'error':proc.stderr[-500:]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-live',action='store_true',help='Explicitly authorize real provider requests')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--cases',nargs='+',choices=[c['id'] for c in CASES],default=[c['id'] for c in CASES])
    parser.add_argument('--max-reference-usd',type=float,default=2.5)
    args=parser.parse_args()
    try:validate_selection(args.cases)
    except ValueError as exc:parser.error(str(exc))
    if not args.run_live:parser.error('No calls made: --run-live is required')
    for key in ['ZAI_API_KEY','OPENCODE_API_KEY','COMMANDCODE_API_KEY','OPENCODE_BIN']:
        if not os.environ.get(key):parser.error('Missing environment variable '+key)
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=True);(output/'cli').mkdir(exist_ok=True)
    if (output/'report.json').exists():parser.error('Use a fresh output directory; existing benchmark evidence is immutable')
    os.environ.update(BENCH_OUTPUT=str(output),AGENTDIFF_DATA=str(output/'data'),AGENT_TREE_DATA=str(output/'data'),JEVMODEL_API_KEY=os.environ['OPENCODE_API_KEY'],
                      JEV_BASE_URL='https://opencode.ai/zen/v1/systemone',JEV_MODEL='jev-1.13-free')
    allowed={('https://open.bigmodel.cn/api/paas/v4/chat/completions',m) for m in MODELS}
    allowed.add(('https://opencode.ai/zen/v1/systemone','jev-1.13-free'))
    ApiMeter(output/'api.jsonl',allowed).install()
    # Import after Jev environment is set; no changes to the live desktop profile.
    from app.router import Router
    from app.orchestrator import Runner
    from app.projects import ProjectService
    from app import events
    router=Router(providers())
    service=ProjectService(str(output/'data'),lambda:Runner(str(output/'data'),router))
    result={'method':'Both arms use real AgentDiff. Single=one GLM-5.3 OpenCode worker; pooled=ProjectService planner/Jev/CLI/reviewer.',
        'repetitions':1,'cases':CASES,'rows':[],
        'limits':{'per_native_invocation_seconds':480,'per_run_seconds':900,'reference_usd_soft_stop':args.max_reference_usd},
        'pricing_sources':['https://docs.z.ai/guides/overview/pricing','https://opencode.ai/v2/docs/console/models/'],
        'holdout_sha256':hashlib.sha256((HERE/'grade.py').read_bytes()).hexdigest(),
        'limitations':['One paired trial per case; no statistical significance.',
            'International list-price reference is not a domestic account invoice; unknown-priced calls remain unknown.',
            'CLI native step_finish usage is combined with API/Jev HTTP usage; absent usage explicitly reported.',
            'Single worker has public smoke retries; pooled arm also includes planner/reviewer overhead and review rework.',
            'Native helper/background usage, if not in step_finish, is not observable; title/summary/compaction agents disabled.']}
    project_id=None;spent=0.
    write(output/'report.json',result)
    for index,case in enumerate(CASES):
        if case['id'] not in args.cases:continue
        arms=['single','pooled'] if index%2==0 else ['pooled','single']
        for arm in arms:
            if spent>=args.max_reference_usd:raise RuntimeError('Soft reference-price budget reached; no further runs launched')
            folder=output/case['id']/arm;folder.mkdir(parents=True)
            workspace=output/'workspaces'/arm/('ledger' if case['id']=='ledger' else 'warehouse')
            workspace.mkdir(parents=True,exist_ok=True)
            if case['id']!='revision':
                (workspace/'smoke.py').write_text(SMOKE_LEDGER if case['id']=='ledger' else SMOKE_WAREHOUSE,encoding='utf-8')
                (workspace/'AGENTS.md').write_text('Implement only this caller task. Never modify smoke.py. Do not access other workspaces or install packages.\n',encoding='utf-8')
            else:
                seed="from warehouse import Inventory; import sys; w=Inventory(sys.argv[1]); w.restock('seed',7,'seed-restock'); w.place('seed-order',{'seed':2})"
                seeded=subprocess.run([sys.executable,'-c',seed,str(workspace.parent/'existing.sqlite')],cwd=workspace,capture_output=True,text=True,encoding='utf-8')
                write(folder/'seed.json',{'returncode':seeded.returncode,'stderr':seeded.stderr[-500:]})
            smoke_hash=hashlib.sha256((workspace/'smoke.py').read_bytes()).hexdigest()
            command=[[sys.executable,'smoke.py']]
            started=time.time()
            os.environ['BENCH_DEADLINE']=str(started+900)
            if arm=='single':
                requirement=case['requirement']
                if case['id']=='revision':requirement=CASES[1]['requirement']+'\n\n[追加需求]\n'+requirement
                runner=Runner(str(output/'data'),router)
                tpl={'name':'benchmark-single','title':'单 GLM-5.3 '+case['title'],'tier':'heavy','jev':False,'max_rework':2,
                     'steps':[{'id':'implement','role':'worker','kind':'prompt','provider':'chief-worker',
                        'system':'Implement the caller requirement in the explicit workspace, write code and run checks.',
                        'task':requirement,'needs':[],'test_argv':command,'test_retries':2,'test_timeout':30}]}
                rid=runner._start_with_tpl(tpl,requirement,None,workspace=str(workspace))
                pid=None
            else:
                if case['id']=='revision':
                    pid=project_id;reply=service.submit(pid,text=case['requirement'])
                else:
                    project=service.create(case['requirement'],title='Benchmark '+case['title'],workspace=str(workspace),test_commands=command)
                    pid=project['id'];reply=service.submit(pid)
                    if case['id']=='warehouse':project_id=pid
                rid=reply['run_id']
            print(json.dumps({'started':case['id'],'arm':arm,'run_id':rid,'project_id':pid},ensure_ascii=False),flush=True)
            state=await_run(output/'data',rid,service if pid else None,pid)
            ended=time.time();metrics,calls=usage(output,started,ended);spent+=metrics['reference_known_usd']
            grading=grade(case['id'],workspace,folder)
            integrity=hashlib.sha256((workspace/'smoke.py').read_bytes()).hexdigest()==smoke_hash
            rows=events.replay(str(output/'data'),rid)
            project=service.get(pid) if pid else None
            journal=events.replay(str(output/'data'),'project-'+pid) if pid else []
            row={'case':case['id'],'arm':arm,'run_id':rid,'project_id':pid,'status':state.get('status'),
                 'project_status':project.get('status') if project else None,'seconds':round(ended-started,3),
                 'grade':grading,'smoke_integrity':integrity,'metrics':metrics,
                 'routing':[e for e in rows+journal if e.get('type') in ['project.brain.selected','project.worker.routed','step.routed','step.risk.assessed','jev.note','step.escalated','step.rework','step.tests'] and (not e.get('run') or e.get('run')==rid)],
                 'errors':[e for e in rows+journal if e.get('type') in ['run.failed','step.failed','project.run.failed','project.plan.rejected'] and (not e.get('run') or e.get('run')==rid)]}
            if case['id']=='revision':
                prior=next((r for r in result['rows'] if r['case']=='warehouse' and r['arm']==arm),None)
                row['iteration_mode']=baseline_kind(prior)
                row['baseline_run']=prior['run_id'] if prior else None
            row['budget_not_enforceable']=bool(metrics['unknown_price_models'] or metrics['usage_missing'] or metrics['cli_without_finish'] or metrics['native_unfinished_steps'] or metrics['native_failed_invocations'])
            result['rows'].append(row);write(folder/'calls.json',calls);write(folder/'events.json',rows);write(folder/'project.json',project)
            write(output/'report.json',result)
            print(json.dumps({'finished':case['id'],'arm':arm,'status':state.get('status'),'grade':f"{grading['passed']}/{grading['total']}",
                  'seconds':row['seconds'],'tokens':metrics['total'],'reference_known_usd':metrics['reference_known_usd'],
                  'usage_missing':metrics['usage_missing'],'cli_without_finish':metrics['cli_without_finish']},ensure_ascii=False),flush=True)
            if state.get('benchmark_timeout'):raise RuntimeError('Run timed out: stopped launching additional work')
    result['complete']=True;write(output/'report.json',result)
    print('BENCHMARK_COMPLETE',flush=True)


if __name__=='__main__':main()
