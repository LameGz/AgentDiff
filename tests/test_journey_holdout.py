"""Independent failure-window audit; not part of the first worker's gate."""
import sys,threading
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_projects import env,_mk_service,_wait_terminal
from test_journey_acceptance import client_for,create
from app import events
from app.router import Router
from app.projects import ProjectService


def test_busy_shared_workspace_turn_leaves_requirement_untouched(env,monkeypatch):
    entered=threading.Event();release=threading.Event()
    original=ProjectService._plan_and_launch
    def held(self,*args):
        entered.set();release.wait(5);return original(self,*args)
    monkeypatch.setattr(ProjectService,'_plan_and_launch',held)
    workspace=Path(env['tmp'])/'shared';workspace.mkdir()
    svc=_mk_service(env);a=svc.create('first',workspace=str(workspace));b=svc.create('second',workspace=str(workspace))
    svc.submit(a['id'])
    try:
        assert entered.wait(2)
        response=client_for(env).post(f"/api/projects/{b['id']}/turns",json={'request_id':'busy-change',
            'kind':'change','expected_revision':1,'text':'Do not append on refusal'})
        assert response.status_code==409,response.text
        current=svc.get(b['id'])
        assert current['revision']==1,current
        assert current['requirements']==['second']
        assert not current['runs']
        assert not any(t.get('request_id')=='busy-change' for t in current['turns'])
    finally:
        release.set();_wait_terminal(svc,a['id'])


def test_creation_interrupted_after_project_fact_replays_same_project(env,monkeypatch):
    svc=_mk_service(env);original=events.emit;fired=[]
    def fail_mapping(base,run_id,event_type,**fields):
        if event_type=='project.create.requested' and not fired:
            fired.append(True);raise OSError('simulated process interruption after project creation')
        return original(base,run_id,event_type,**fields)
    monkeypatch.setattr(events,'emit',fail_mapping)
    try:svc.create('Durable initial requirement',request_id='interrupted-create')
    except OSError:pass
    stored=svc.store.list()
    assert len(stored)==1
    again=_mk_service(env).create('Durable initial requirement',request_id='interrupted-create')
    assert again['id']==stored[0]['id']
    assert len(svc.store.list())==1


def test_oversized_question_answer_has_durable_terminal_state(env,monkeypatch):
    monkeypatch.setattr(Router,'_call_api',lambda *a,**kw:'A'*6000)
    c=client_for(env);p=create(c)
    response=c.post(f"/api/projects/{p['id']}/turns",json={'request_id':'long-answer','kind':'question',
        'expected_revision':1,'text':'Explain current project status'})
    assert response.status_code==200,response.text
    current=c.get(f"/api/projects/{p['id']}").json()
    turn=next(t for t in current['turns'] if t.get('request_id')=='long-answer')
    assert turn['status'] in ('answered','failed')
    assert current['revision']==1 and not current['runs']


def test_initial_start_request_is_idempotent_even_after_reply_loss(env):
    c=client_for(env);p=create(c)
    body={'request_id':'initial-start-once'}
    first=c.post(f"/api/projects/{p['id']}/run",json=body)
    assert first.status_code==200,first.text
    duplicate=client_for(env).post(f"/api/projects/{p['id']}/run",json=body)
    assert duplicate.status_code==200,duplicate.text
    assert first.json()['run_id']==duplicate.json()['run_id']
    current=_wait_terminal(_mk_service(env),p['id'])
    assert current['revision']==1 and len(current['runs'])==1
