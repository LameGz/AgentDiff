"""Caller-owned integration tests for actual incremental project execution."""
import hashlib,json,sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_projects import env,_mk_service,_wait_terminal
from app import events,run_control
from app.router import Router


def initial(svc):
    p=svc.create('Build original CRUD and JSON export',test_commands=[[sys.executable,'-c',"print('ok')"]])
    svc.submit(p['id']);p=_wait_terminal(svc,p['id'])
    assert p['status']=='accepted',p
    return p


def install_planner(monkeypatch,state):
    def call(self,provider,system,user,on_event=None):
        if '项目任务拆解' not in system and '项目增量规划' not in system:return 'PASS'
        state.setdefault('prompts',[]).append({'system':system,'user':user})
        if not state.get('previous'):
            return json.dumps([{'id':'original','title':'Original feature','task':'Build CRUD and JSON export','needs':[]}])
        old=state['previous'];files=old['acceptance']['files']
        if state.get('mode')=='no_change':
            return json.dumps({'mode':'no_change','base_revision':old['revision'],'change_summary':'Already satisfied',
                'affected_paths':[],'reused_tasks':[{'task_id':'original','source_run':old['runs'][-1]['run_id'],
                'files':files,'reason':'unchanged validated original feature'}],'tasks':[],
                'acceptance_targets':['Existing configured checks']})
        return json.dumps({'mode':'incremental','base_revision':old['revision'],'change_summary':'Add CSV export',
            'affected_paths':['artifact.py'],'reused_tasks':[{'task_id':'original',
                'source_run':old['runs'][-1]['run_id'],'files':files,'reason':'Keep original CRUD and JSON export'}],
            'tasks':[{'id':'csv_export','title':'CSV export','task':'Add CSV export only; retain CRUD and JSON',
                'needs':[],'output_paths':['artifact.py']}],
            'acceptance_targets':['CSV export plus original regression checks']})
    monkeypatch.setattr(Router,'_call_api',call)


def test_incremental_object_executes_only_new_worker_and_records_reuse(env,monkeypatch):
    state={};install_planner(monkeypatch,state)
    svc=_mk_service(env);old=initial(svc);state['previous']=old
    reply=svc.submit(old['id'],'Add CSV export without recreating CRUD or JSON export')
    current=_wait_terminal(svc,old['id'])
    assert current['status']=='accepted',current
    run=run_control.read_state(env['base'],reply['run_id'])
    workers=[s['id'] for s in run['steps'] if s.get('role')=='worker']
    assert workers==['t-csv_export']
    log=events.replay(env['base'],'project-'+old['id'])
    reused=[e for e in log if e['type']=='project.task.reused' and e.get('run')==reply['run_id']]
    assert reused and reused[0]['task_id']=='original'
    assert '项目增量规划' in state['prompts'][-1]['system']


def test_modified_source_invalidates_reuse_before_worker_execution(env,monkeypatch):
    state={};install_planner(monkeypatch,state)
    svc=_mk_service(env);old=initial(svc);state['previous']=old
    artifact=Path(old['workspace'])/'artifact.py'
    artifact.write_text('# changed externally\n',encoding='utf-8')
    reply=svc.submit(old['id'],'Add CSV export')
    current=_wait_terminal(svc,old['id'])
    assert current['status'] in ('failed','needs_acceptance'),current
    assert artifact.read_text(encoding='utf-8')=='# changed externally\n'
    es=events.replay(env['base'],reply['run_id'])
    assert not any(e['type']=='step.started' and e.get('step')=='t-csv_export' for e in es)


def test_validated_no_change_runs_checks_without_writing_artifacts(env,monkeypatch):
    state={};install_planner(monkeypatch,state)
    svc=_mk_service(env);old=initial(svc);state.update(previous=old,mode='no_change')
    artifact=Path(old['workspace'])/'artifact.py';before=artifact.read_bytes()
    reply=svc.submit(old['id'],'Verify the already-existing JSON export; no new behavior needed')
    current=_wait_terminal(svc,old['id'])
    assert artifact.read_bytes()==before
    assert current['acceptance']['status']=='no_change',current
    assert current['acceptance']['checks'] and all(c['ok'] for c in current['acceptance']['checks'])
    assert not any(e['type']=='step.started' and e.get('step','').startswith('t-')
                   for e in events.replay(env['base'],reply['run_id']))
