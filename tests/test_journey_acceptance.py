"""Caller-owned behavioral acceptance. Workers must not modify this file."""
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_projects import env, _mk_service, _wait_terminal
from app import events, run_control
from app.projects import make_router
from app.project_store import ProjectStore


def client_for(env):
    app=FastAPI();app.include_router(make_router(env['base'],env['factory']))
    return TestClient(app)


def create(client,**extra):
    response=client.post('/api/projects',json={'requirement':'Build a local task manager',
        'test_commands':[[sys.executable,'-c',"print('caller checks')"]],**extra})
    assert response.status_code==200,response.text
    return response.json()


def test_create_request_is_durable_and_idempotent(env):
    c=client_for(env)
    a=create(c,request_id='create-retry-01')
    # Recreate the HTTP service, simulating loss of process-local caches.
    b=create(client_for(env),request_id='create-retry-01')
    assert a['id']==b['id']
    assert len(c.get('/api/projects').json()['projects'])==1


def test_create_id_reuse_with_different_body_is_conflict(env):
    c=client_for(env);create(c,request_id='create-conflict-01')
    r=c.post('/api/projects',json={'request_id':'create-conflict-01','requirement':'A different project'})
    assert r.status_code==409,r.text


def test_change_retry_keeps_one_revision_and_one_run(env):
    c=client_for(env);p=create(c)
    body={'request_id':'change-retry-01','kind':'change','expected_revision':1,'text':'Add CSV export'}
    a=c.post(f"/api/projects/{p['id']}/turns",json=body)
    assert a.status_code==200,a.text
    b=c.post(f"/api/projects/{p['id']}/turns",json=body)
    assert b.status_code==200,b.text
    assert a.json()['run_id']==b.json()['run_id']
    assert a.json()['revision']==2
    project=_wait_terminal(_mk_service(env),p['id'])
    assert project['revision']==2
    assert len(project['runs'])==1
    turns=project['turns']
    assert len([t for t in turns if t.get('request_id')=='change-retry-01'])==1


def test_stale_revision_rejected_without_appending(env):
    c=client_for(env);p=create(c)
    r=c.post(f"/api/projects/{p['id']}/turns",json={'request_id':'stale-01','kind':'change',
        'expected_revision':0,'text':'Do not apply stale changes'})
    assert r.status_code==409,r.text
    assert c.get(f"/api/projects/{p['id']}").json()['revision']==1


def test_unknown_turn_kind_rejected(env):
    c=client_for(env);p=create(c)
    r=c.post(f"/api/projects/{p['id']}/turns",json={'request_id':'bad-kind','kind':'execute-code',
        'expected_revision':1,'text':'bad kind'})
    assert r.status_code==400,r.text


def test_question_is_readonly_and_durable(env):
    c=client_for(env);p=create(c)
    body={'request_id':'question-01','kind':'question','expected_revision':1,'text':'What is the project status?'}
    r=c.post(f"/api/projects/{p['id']}/turns",json=body)
    assert r.status_code==200,r.text
    assert r.json().get('run_id') is None
    deadline=time.monotonic()+10
    while time.monotonic()<deadline:
        project=client_for(env).get(f"/api/projects/{p['id']}").json()
        turn=next((t for t in project.get('turns',[]) if t.get('request_id')=='question-01'),None)
        if turn and turn.get('status') in ('answered','failed'):break
        time.sleep(.05)
    assert project['revision']==1
    assert not project['runs']
    assert turn and turn['status']=='answered'
    assert turn.get('answer')
    assert not (Path(project['workspace'])/'artifact.py').exists()
    again=c.post(f"/api/projects/{p['id']}/turns",json=body)
    assert again.status_code==200
    final=c.get(f"/api/projects/{p['id']}").json()
    assert len([t for t in final['turns'] if t.get('request_id')=='question-01'])==1


def test_v1_acceptance_survives_v2_history_and_new_service(env):
    svc=_mk_service(env);p=svc.create('Initial requirement')
    pid=p['id']
    svc.store.record(pid,'project.run.associated',run_id='first-run',revision=1)
    run_control.write_state(env['base'],'first-run',{'status':'completed','steps':[]})
    svc.store.record(pid,'project.acceptance.recorded',run_id='first-run',revision=1,
        status='accepted',files={'a.py':'a'*64},changed=['a.py'],checks=[{'ok':True}])
    svc.store.append_message(pid,'Additional requirement')
    svc.store.record(pid,'project.run.associated',run_id='second-run',revision=2)
    run_control.write_state(env['base'],'second-run',{'status':'failed'})
    svc.store.record(pid,'project.acceptance.recorded',run_id='second-run',revision=2,status='failed',reason='test failed')
    project=_mk_service(env).get(pid)
    history=project['history']
    first=next(h for h in history if h['revision']==1)
    second=next(h for h in history if h['revision']==2)
    assert first['attempts'][0]['acceptance']['status']=='accepted'
    assert second['attempts'][0]['acceptance']['status']=='failed'
    assert project['acceptance']['status']=='failed'


def test_same_workspace_two_projects_cannot_write_concurrently(env,monkeypatch):
    # Hold the first worker before model RPC, so the race is deterministic.
    import threading
    from app.projects import ProjectService
    entered=threading.Event();release=threading.Event()
    original=ProjectService._plan_and_launch
    def held(self,*args):
        entered.set();release.wait(5)
        return original(self,*args)
    monkeypatch.setattr(ProjectService,'_plan_and_launch',held)
    workspace=Path(env['tmp'])/'shared';workspace.mkdir()
    svc=_mk_service(env);a=svc.create('First project',workspace=str(workspace));b=svc.create('Second project',workspace=str(workspace))
    first=svc.submit(a['id'])
    try:
        assert entered.wait(2)
        with pytest.raises(run_control.RunBusy):svc.submit(b['id'])
        assert not svc.store.get(b['id'])['runs']
    finally:
        release.set()
        _wait_terminal(svc,a['id'])


def test_question_during_running_project_does_not_take_execution_lease(env):
    svc=_mk_service(env);p=svc.create('Initial request')
    lease=svc.store.acquire_lease(p['id'])
    try:
        r=client_for(env).post(f"/api/projects/{p['id']}/turns",json={'request_id':'busy-question',
            'kind':'question','expected_revision':1,'text':'Show current progress'})
        assert r.status_code==200,r.text
        assert r.json().get('run_id') is None
    finally:lease.close()
