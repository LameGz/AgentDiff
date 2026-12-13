"""Caller-owned regression from the first real browser submission."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_projects import env,_mk_service,_wait_terminal
from app.router import Router
from app import run_control

def test_rejected_plan_preserves_diagnostic_and_initial_turn_failure(env,monkeypatch):
    raw='[{"id":"review","title":"extra review","task":"read only","needs":[]}]'
    monkeypatch.setattr(Router,'_call_api',lambda *args,**kwargs:raw)
    svc=_mk_service(env);p=svc.create('build',test_commands=[[sys.executable,'-c',"print('ok')"]])
    reply=svc.submit(p['id']);current=_wait_terminal(svc,p['id'])
    assert current['status']=='failed'
    assert current['turns'][0]['status']=='failed',current['turns'][0]
    reason=current['acceptance']['reason']
    assert reason and reason!='run failed'
    assert any(w in reason.lower() for w in ('plan','计划','reserved','规划'))
    evidence=run_control.run_path(env['base'],reply['run_id'])/'plan.rejected.txt'
    assert evidence.is_file() and raw in evidence.read_text(encoding='utf-8')
