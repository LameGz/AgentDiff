"""Independent audit scenarios required before merge-back (zero network)."""
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from app import events, router as router_mod
from app.projects import ProjectService
from test_projects import env, PLAN_TASKS


def settled(service, pid):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        p = service.get(pid)
        a = p.get('acceptance') or {}
        if p['runs'] and a.get('run_id') == p['runs'][-1]['run_id']:
            if a.get('status') in ('accepted', 'failed', 'needs_acceptance'):
                return p
        time.sleep(.02)
    raise AssertionError('Project did not settle')


def fake_answer(system, user):
    return json.dumps(PLAN_TASKS) if '项目任务拆解' in system else 'PASS'


def test_planner_usage_is_part_of_linked_run(env, monkeypatch):
    def api(self, provider, system, user, on_event=None):
        if on_event:
            on_event({'type':'model.call', 'provider':provider.name,'model':provider.model,
                      'usage':{'prompt_tokens':17,'completion_tokens':5}})
        return fake_answer(system, user)
    monkeypatch.setattr(router_mod.Router, '_call_api', api)
    service = ProjectService(env['base'], env['factory'])
    p = service.create('Deliver files', test_commands=[[sys.executable,'-c','print(1)']])
    reply = service.submit(p['id'])
    settled(service,p['id'])
    calls = [e for e in events.replay(env['base'],reply['run_id']) if e['type']=='model.call']
    assert any(e.get('step')=='plan' for e in calls), 'Planner usage must be durable and linked'


def test_existing_files_do_not_prove_current_delivery(env):
    noop = Path(env['tmp'])/'noop.py'
    noop.write_text("import sys; sys.stdin.read(); print('no writes')",encoding='utf-8')
    def factory():
        runner=env['factory']()
        runner.router.providers['cliwork'].cmd=f'"{sys.executable}" "{noop}"'
        return runner
    service=ProjectService(env['base'],factory)
    workspace=Path(env['tmp'])/'existing'
    workspace.mkdir()
    (workspace/'README.md').write_text('old file',encoding='utf-8')
    p=service.create('Create new code',workspace=str(workspace),
                     test_commands=[[sys.executable,'-c','print(1)']])
    service.submit(p['id'])
    assert settled(service,p['id'])['status']!='accepted'


def test_accepted_delivery_captures_baseline_and_changed_files(env):
    service = ProjectService(env['base'], env['factory'])
    p = service.create('Deliver files', test_commands=[[sys.executable,'-c','print(1)']])
    service.submit(p['id'])
    project = settled(service, p['id'])
    journal = events.replay(env['base'],'project-'+p['id'])
    baseline = [e for e in journal if e['type']=='project.baseline.recorded']
    assert baseline and baseline[0].get('run') == project['runs'][-1]['run_id']
    assert baseline[0].get('files') == 0  # workspace started empty
    assert baseline[0].get('digest')
    acc = project['acceptance']
    assert acc['status'] == 'accepted'
    assert 'artifact.py' in (acc.get('changed') or []), \
        'changed paths must be recorded as delivery evidence'
    assert len(acc['files']['artifact.py']) == 64, 'full hashes required'


def test_explicit_failed_review_cannot_be_accepted(env,monkeypatch):
    def api(self,provider,system,user,on_event=None):
        return json.dumps(PLAN_TASKS) if '项目任务拆解' in system else 'FAIL: CSV export missing.'
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    service=ProjectService(env['base'],env['factory'])
    p=service.create('Build CSV exporter',test_commands=[[sys.executable,'-c','print(1)']])
    service.submit(p['id'])
    assert settled(service,p['id'])['status']=='failed'


def test_invalid_plan_does_not_run_cli(env,monkeypatch):
    def api(self,provider,system,user,on_event=None):
        if '项目任务拆解' in system:
            return json.dumps([{'id':'a','title':'A','task':'x','needs':['a']}])
        return 'PASS'
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    service=ProjectService(env['base'],env['factory'])
    p=service.create('Build it',test_commands=[[sys.executable,'-c','print(1)']])
    try:
        service.submit(p['id'])
    except ValueError:
        return
    result=settled(service,p['id'])
    assert result['status']=='failed'
    assert not (Path(p['workspace'])/'artifact.py').exists()


def test_actual_step_dependencies_reference_actual_ids(env):
    steps=ProjectService._build_steps(PLAN_TASKS,'cliwork','R0','workspace')
    ids={s['id'] for s in steps}
    assert all(n in ids for s in steps for n in s.get('needs',[]))


def test_jev_routes_cli_workers(env,monkeypatch):
    from app import jev
    class Decision:
        def __init__(self,*args,**kwargs): pass
        def available(self): return True
        def choose_full(self,state,instructions,criteria):
            name='cli-two' if 'cli-two' in criteria else next(iter(criteria))
            return SimpleNamespace(choice=name,confidence=.98,margin=.9)
    monkeypatch.setattr(jev,'JevClient',Decision)
    def factory():
        runner=env['factory']()
        first=runner.router.providers['cliwork']
        from dataclasses import replace
        runner.router.providers['cli-two']=replace(first,name='cli-two')
        return runner
    service=ProjectService(env['base'],factory)
    p=service.create('Build it',test_commands=[[sys.executable,'-c','print(1)']])
    service.submit(p['id'])
    settled(service,p['id'])
    routes=[e for e in events.replay(env['base'],'project-'+p['id'])
            if e['type']=='project.worker.routed']
    assert any(e.get('provider')=='cli-two' and e.get('by')=='jev' for e in routes)


def test_submit_returns_id_before_planning_finishes(env,monkeypatch):
    entered, release, returned=threading.Event(),threading.Event(),threading.Event()
    errors=[]
    def api(self,provider,system,user,on_event=None):
        if '项目任务拆解' in system:
            entered.set()
            release.wait(5)
        return fake_answer(system,user)
    monkeypatch.setattr(router_mod.Router,'_call_api',api)
    service=ProjectService(env['base'],env['factory'])
    p=service.create('Build it',test_commands=[[sys.executable,'-c','print(1)']])
    def submit():
        try: service.submit(p['id'])
        except Exception as exc: errors.append(exc)
        finally: returned.set()
    thread=threading.Thread(target=submit)
    thread.start()
    try:
        assert entered.wait(2)
        assert returned.wait(.5), 'HTTP submission must not wait on the model'
    finally:
        release.set()
        thread.join(6)
        if not errors: settled(service,p['id'])
