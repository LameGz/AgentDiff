import json
from types import SimpleNamespace

import pytest

from app.project_execution import ProjectStepCaller
from app.router import Provider, Router
from app import run_control


def setup(tmp_path, original):
    providers={n:Provider(n,'','',n,kind='cli',cmd='local',price_in=i+1,price_out=i+1) for i,n in enumerate(('a','b','c'))}
    runner=SimpleNamespace(router=Router(providers),_call_step=original)
    rows=[]
    caller=ProjectStepCaller(runner,str(tmp_path),'r',lambda typ,**k:rows.append({'type':typ,**k}),jev=None)
    return caller,rows


def test_failed_worker_handoff_returns_real_provider_and_is_bounded(tmp_path):
    attempted=[]
    def invoke(run,step,tier,context,on_event,errors):
        attempted.append(step['provider'])
        if len(attempted)==1:raise TimeoutError('executor timed out')
        return 'done',SimpleNamespace(name=step['provider']),tier
    caller,rows=setup(tmp_path,invoke)
    step={'id':'t-a','task':'write','role':'worker','provider':'a'}
    result=caller('r',step,'mid','context',lambda e:None,{})
    assert attempted==['a','b'] and result[1].name=='b' and step['provider']=='b'
    assert any(r['type']=='project.execution.handoff' for r in rows)


def test_hard_risk_gate_does_not_trigger_handoff(tmp_path):
    def invoke(*a):raise RuntimeError('执行器风险闸拦截(a)')
    caller,rows=setup(tmp_path,invoke)
    with pytest.raises(RuntimeError,match='风险闸'):
        caller('r',{'id':'x','task':'write','role':'worker'},'mid','',lambda e:None,{})
    assert not any(r['type']=='project.execution.handoff' for r in rows)


def test_estimated_budget_stops_second_call_and_never_calls_unknown_price(tmp_path):
    calls=[]
    def invoke(*a):calls.append(1);return 'done',SimpleNamespace(name='a'),'mid'
    (tmp_path/'routing.json').write_text(json.dumps({'policy':{'budget_usd':.015}}))
    caller,_=setup(tmp_path,invoke)
    caller('r',{'id':'a','role':'worker','task':'write'},'mid','',lambda e:None,{})
    with pytest.raises(RuntimeError,match='budget'):
        caller('r',{'id':'b','role':'worker','task':'write'},'mid','',lambda e:None,{})
    assert len(calls)==1


def test_cancellation_never_hands_off_or_reserves_another_attempt(tmp_path):
    def invoke(*a):raise run_control.RunCancelled('cancelled')
    caller,rows=setup(tmp_path,invoke)
    with pytest.raises(run_control.RunCancelled):
        caller('r',{'id':'x','task':'write','role':'worker'},'mid','',lambda e:None,{})
    assert not any(r['type']=='project.execution.handoff' for r in rows)


def test_observed_cost_can_stop_a_later_call_even_if_estimate_was_small(tmp_path):
    from app import events
    (tmp_path/'routing.json').write_text(json.dumps({'policy':{'budget_usd':.05}}))
    caller,_=setup(tmp_path,lambda *a:('done',SimpleNamespace(name='a'),'mid'))
    events.emit(str(tmp_path),'r','model.call',provider='a',cost_usd=.08)
    with pytest.raises(RuntimeError,match='budget'):
        caller('r',{'id':'x','task':'write','role':'worker'},'mid','',lambda e:None,{})


def test_zero_budget_can_still_dispatch_a_declared_free_channel(tmp_path):
    (tmp_path/'routing.json').write_text(json.dumps({'policy':{'budget_usd':0},
        'channels':{'a':{'free':True,'price_source':'verified supplier promotion'}}}))
    caller,_=setup(tmp_path,lambda *a:('done',SimpleNamespace(name='a'),'mid'))
    assert caller('r',{'id':'x','role':'worker','task':'write'},'mid','',lambda e:None,{})[0]=='done'


# ── PR-B 复核回归(2026-10-20 B7): 风险研判 Jev 请求必须进项目计量 ──


def test_project_risk_jev_requests_are_observed(monkeypatch, tmp_path):
    """真实调用路径: ProjectStepCaller → Runner._call_step → 风险 score+noul。
    Runner 风险闸用的 Jev 实例此前没有 observer — 2 次真实 HTTP 请求 0 条
    model.call 事件(先导 20 次请求只有 14 次进事件的根因之一)。"""
    import json as _json
    from app.jev import JevClient
    from app.orchestrator import Runner

    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def read(self):
            return (b'{"answers":{"q":{"score":0,"noul":0}},'
                    b'"usage":{"input_tokens":3,"output_tokens":1}}')

    class NoRoutingJev:
        def available(self):
            return False

    requests = []

    def opened(req, **kw):
        requests.append(req)
        return Response()

    monkeypatch.setattr('urllib.request.urlopen', opened)
    script = tmp_path / 'ok.py'
    script.write_text("print('done')", encoding='utf-8')
    provider = Provider('worker', '', '', 'local', kind='cli',
                        cmd=f'"{__import__("sys").executable}" "{script}"',
                        timeout=10)
    runner = Runner(str(tmp_path), Router({'worker': provider}))
    risk = JevClient()
    risk.api_key = 'offline-dummy'
    runner._jev_client = risk
    caller = ProjectStepCaller(runner, str(tmp_path), 'r', jev=NoRoutingJev())
    facts = []
    caller('r', {'id': 't-a', 'role': 'worker', 'system': 'worker',
                 'task': 'delete a temporary fixture',
                 'provider': 'worker', 'kind': 'prompt'},
           'mid', 'delete a temporary fixture', facts.append, {})
    assert len(requests) == 2, "风险研判 score+noul 各一次真实请求"
    observed = [e for e in facts if e['type'] == 'model.call'
                and e.get('provider') == 'jev']
    assert len(observed) == 2, "每次风险请求都要有调用事实"
    assert all(o.get('step') == 't-a' for o in observed), "归属到具体步骤"
    # finally 恢复: 调用结束后 runner 的 _jev 不再挂着本项目 observer
    assert '_jev' not in runner.__dict__
