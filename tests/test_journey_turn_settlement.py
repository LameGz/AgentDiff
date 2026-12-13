"""Caller-owned turn settlement and synchronous refusal checks."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_projects import env,_mk_service,_wait_terminal

def test_change_configuration_refusal_does_not_append_revision(env,monkeypatch):
    svc=_mk_service(env);p=svc.create('initial')
    def unavailable():raise ValueError('provider configuration unavailable')
    monkeypatch.setattr(svc,'_require_config',unavailable)
    with pytest.raises(ValueError):svc.submit_turn(p['id'],'config-refusal','change',1,'next')
    current=svc.store.get(p['id'])
    assert current['requirements']==['initial']
    assert current['revision']==1 and not current['runs']
    assert not any(t.get('request_id')=='config-refusal' for t in current['turns'])

def test_completed_change_turn_follows_its_actual_run_terminal_state(env):
    svc=_mk_service(env);p=svc.create('initial',test_commands=[[sys.executable,'-c',"print('ok')"]])
    reply=svc.submit_turn(p['id'],'terminal-turn','change',1,'next')
    current=_wait_terminal(svc,p['id']);assert current['status']=='accepted',current
    turn=next(t for t in current['turns'] if t.get('request_id')=='terminal-turn')
    assert turn['run_id']==reply['run_id']
    assert turn['status']=='completed'

def test_synchronous_launch_failure_leaves_terminal_turn_reason(env,monkeypatch):
    svc=_mk_service(env);p=svc.create('initial')
    def fail(*args,**kwargs):raise OSError('simulated launch failure')
    monkeypatch.setattr(svc,'submit',fail)
    with pytest.raises(OSError):svc.submit_turn(p['id'],'launch-failure','change',1,'next')
    restored=_mk_service(env).get(p['id'])
    turn=next(t for t in restored['turns'] if t.get('request_id')=='launch-failure')
    assert turn['status'] in ('failed','interrupted')
    assert turn['error'] and 'launch' in turn['error']
    replay=_mk_service(env).submit_turn(p['id'],'launch-failure','change',1,'next')
    assert replay['status'] in ('failed','interrupted')
    assert _mk_service(env).get(p['id'])['revision']==2
