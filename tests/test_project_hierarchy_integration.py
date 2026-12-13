import json
import sys

from app import events, router as router_mod
from app.projects import ProjectService, _validate_task_list
from test_projects import env
from test_project_service_contract import settled


TREE=[{'id':'lead','role':'coordinator','title':'Module lead','task':'Coordinate implementation','children':[
    {'id':'code','task':'Implement part a','skills':['coding']},
    {'id':'audit','role':'reviewer','task':'Verify implementation','needs':['code']}]}]


def test_three_levels_survive_planning_and_api_cli_boundaries(env,monkeypatch):
    calls=[]
    def api(self,p,system,user,on_event=None):
        calls.append((p.kind,system))
        if '项目任务拆解' in system:return json.dumps(TREE)
        return 'PASS'
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    service=ProjectService(env['base'],env['factory'])
    p=service.create('Build an artifact',test_commands=[[sys.executable,'-c','print(1)']])
    result=service.submit(p['id'])
    final=settled(service,p['id'])
    assert final['acceptance']['status']=='accepted'
    history=events.replay(env['base'],result['run_id'])
    decisions=[e for e in history if e['type']=='model.routing.decision']
    assert len(decisions)==5  # one operative routing decision per actually dispatched node
    assert {'planner','coordinator','worker','reviewer'}.issubset({e['role'] for e in decisions})
    for e in decisions:
        assert all(c['kind']==('cli' if e['role']=='worker' else 'api') for c in e['candidates'].values())
    assert all(k=='api' for k,_ in calls)


def test_shared_workspace_remains_serial_and_checks_attach_to_worker():
    tasks=_validate_task_list(TREE)
    assert tasks is not None
    steps=ProjectService._build_steps(tasks,['api','cli','api'],'requirement','workspace')
    assert [s['role'] for s in steps]==['planner','worker','reviewer','reviewer']
    assert steps[0]['node_role']=='coordinator'
    assert steps[2]['kind']=='review' and steps[-1]['id']=='review'
    assert steps[1]['needs']==['t-lead']


def test_failed_middle_review_cannot_be_overruled_by_final_pass(env,monkeypatch):
    reviews=[]
    def api(self,p,system,user,on_event=None):
        if '项目任务拆解' in system:return json.dumps(TREE)
        if '交付审查员' in system:
            reviews.append(1)
            return 'FAIL: missing edge case' if len(reviews)==1 else 'PASS'
        return 'ready'
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    service=ProjectService(env['base'],env['factory'])
    p=service.create('Build artifact',test_commands=[[sys.executable,'-c','print(1)']])
    service.submit(p['id'])
    assert settled(service,p['id'])['acceptance']['status']=='failed'


def test_malformed_tree_values_are_rejected_instead_of_raising():
    assert _validate_task_list([{'id':'x','task':'x','role':[]}]) is None


def test_planner_account_denial_hands_off_to_another_api(env,monkeypatch):
    attempts=[]
    def api(self,p,system,user,on_event=None):
        if '项目任务拆解' in system:
            attempts.append(p.name)
            if p.name=='plan-api':raise RuntimeError('403 forbidden model not in plan')
            return json.dumps([{'id':'code','task':'implement','needs':[]}])
        return 'PASS'
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    service=ProjectService(env['base'],env['factory'])
    p=service.create('Build it',test_commands=[[sys.executable,'-c','print(1)']])
    service.submit(p['id'])
    assert settled(service,p['id'])['acceptance']['status']=='accepted'
    assert attempts==['plan-api','review-api']


def test_chief_receives_actual_pool_when_designing_team(env,monkeypatch):
    users=[]
    def api(self,p,system,user,on_event=None):
        if '项目任务拆解' in system:
            users.append(user)
            return json.dumps([{'id':'code','task':'implement','needs':[]}])
        return 'PASS'
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    service=ProjectService(env['base'],env['factory'])
    p=service.create('Build it',test_commands=[[sys.executable,'-c','print(1)']])
    service.submit(p['id']);settled(service,p['id'])
    assert '可用模型池' in users[0] and 'cliwork' in users[0] and 'plan-api' in users[0]


def test_read_only_followup_uses_pool_without_creating_an_execution_run(env):
    service=ProjectService(env['base'],env['factory'])
    p=service.create('Build it')
    reply=service.submit_turn(p['id'],'pool-question','question',p['revision'],'Explain current status')
    assert reply['status']=='answered' and not service.get(p['id'])['runs']
    journal=events.replay(env['base'],'project-'+p['id'])
    assert any(e['type']=='model.routing.decision' for e in journal)
