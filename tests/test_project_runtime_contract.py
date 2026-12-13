"""Final independent integration boundaries for real project execution."""
import json
import sys
import threading
import time
from pathlib import Path

from app import router as router_mod, run_control
from app.projects import ProjectService
from test_projects import env, PLAN_TASKS
from test_project_service_contract import settled


def test_api_review_receives_actual_changed_file_contents(env, monkeypatch):
    reviews=[]
    def api(self, provider, system, user, on_event=None):
        if '项目任务拆解' in system:
            return json.dumps(PLAN_TASKS)
        reviews.append(user)
        return 'PASS'
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    svc=ProjectService(env['base'],env['factory'])
    p=svc.create('Deliver a file',test_commands=[['python','-c','print(1)']])
    svc.submit(p['id'])
    settled(svc,p['id'])
    assert any('artifact.py' in user and '# delivered' in user for user in reviews)


def test_valid_requirements_and_latest_delta_are_not_silently_cut(env):
    svc=ProjectService(env['base'],env['factory'])
    first='x'*9000
    p=svc.create(first)
    svc.store.append_message(p['id'],'LATEST_DELTA_WINS')
    context=svc._planner_context(svc.store.get(p['id']))
    assert first in context and 'LATEST_DELTA_WINS' in context


def blocked_project(env, monkeypatch):
    entered,release=threading.Event(),threading.Event()
    def api(self,provider,system,user,on_event=None):
        if '项目任务拆解' in system:
            entered.set()
            release.wait(5)
            return json.dumps(PLAN_TASKS)
        return 'PASS'
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    svc=ProjectService(env['base'],env['factory'])
    p=svc.create('Deliver a file',test_commands=[['python','-c','print(1)']])
    reply=svc.submit(p['id'])
    assert entered.wait(2)
    return svc,p,reply,release


def test_run_execution_lease_is_reserved_during_planning(env,monkeypatch):
    svc,p,reply,release=blocked_project(env,monkeypatch)
    busy=False
    probe=None
    try:
        try: probe=run_control.acquire_execution(env['base'],reply['run_id'])
        except run_control.RunBusy: busy=True
    finally:
        if probe: probe.close()
        release.set()
        settled(svc,p['id'])
    assert busy, 'Legacy run endpoints must not start a second driver during planning'


def test_cancel_during_planning_never_starts_cli(env,monkeypatch):
    svc,p,reply,release=blocked_project(env,monkeypatch)
    run_control.request_cancel(env['base'],reply['run_id'])
    release.set()
    result=settled(svc,p['id'])
    assert result['status']=='cancelled'
    assert not (Path(p['workspace'])/'artifact.py').exists()


def test_next_revision_planner_keeps_previous_file_and_check_evidence(env):
    svc=ProjectService(env['base'],env['factory'])
    p=svc.create('Deliver a file',test_commands=[['python','-c','print(1)']])
    svc.submit(p['id'])
    settled(svc,p['id'])
    for _ in range(20):
        try:
            svc.store.append_message(p['id'],'Add export to the previous implementation.')
            break
        except run_control.RunBusy:
            time.sleep(.02)
    context=svc._planner_context(svc.store.get(p['id']))
    assert 'artifact.py' in context and '1/1' in context


def test_failed_explicit_check_repairs_cli_before_review(env,monkeypatch):
    helper=Path(env['tmp'])/'repairable_cli.py'
    helper.write_text("import sys; from pathlib import Path; sys.stdin.read(); p=Path('calls.txt'); n=int(p.read_text()) if p.exists() else 0; p.write_text(str(n+1)); Path('artifact.py').write_text('fixed' if n else 'broken'); print('done')",encoding='utf-8')
    def factory():
        runner=env['factory']()
        runner.router.providers['cliwork'].cmd=f'"{sys.executable}" "{helper}"'
        return runner
    def api(self,provider,system,user,on_event=None):
        return json.dumps(PLAN_TASKS[:1]) if '项目任务拆解' in system else 'PASS'
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    svc=ProjectService(env['base'],factory)
    p=svc.create('Repair a file',test_commands=[[sys.executable,'-c',"from pathlib import Path; assert Path('artifact.py').read_text()=='fixed'"]])
    svc.submit(p['id'])
    result=settled(svc,p['id'])
    assert result['status']=='accepted'
    assert (Path(p['workspace'])/'calls.txt').read_text()=='2'
