import json

import pytest
from fastapi import HTTPException

from app import events


def fixture_run(tmp_path):
    run = tmp_path / 'runs' / 'demo'
    run.mkdir(parents=True)
    (run / 'state.json').write_text(json.dumps({'steps': [{'id': 'ui', 'title': '前端组件', 'needs': []}], 'outputs': {}}), encoding='utf-8')
    (run / 'ui.md').write_text('按钮可通过键盘操作，包含焦点样式。', encoding='utf-8')
    events.emit(str(tmp_path), 'demo', 'run.started', steps=['ui'])
    return run


def test_completed_work_is_not_accepted_until_evidence_is_audited(tmp_path):
    from app import prd_audit as prd
    fixture_run(tmp_path)
    prd.define(str(tmp_path), 'demo', [{'id': 'R1', 'title': '键盘可用', 'acceptance': '按钮支持键盘', 'steps': ['ui']}])
    events.emit(str(tmp_path), 'demo', 'step.completed', step='ui', provider='fake')
    row = prd.view(str(tmp_path), 'demo')['items'][0]
    assert row['execution'] == 'completed'
    assert row['status'] == 'pending'
    assert row['providers'] == ['fake']


def test_pass_requires_exact_artifact_evidence(tmp_path):
    from app import prd_audit as prd
    fixture_run(tmp_path)
    prd.define(str(tmp_path), 'demo', [{'id': 'R1', 'title': '键盘可用', 'acceptance': '支持键盘', 'steps': ['ui']}])
    events.emit(str(tmp_path), 'demo', 'step.completed', step='ui')
    with pytest.raises(HTTPException):
        prd.audit(str(tmp_path), 'demo', {'item_id': 'R1', 'status': 'passed', 'reason': '完成', 'evidence': []})
    with pytest.raises(HTTPException):
        prd.audit(str(tmp_path), 'demo', {'item_id': 'R1', 'status': 'passed', 'reason': '完成', 'evidence': [{'step': 'ui', 'quote': '编造证据'}]})
    prd.audit(str(tmp_path), 'demo', {'item_id': 'R1', 'status': 'passed', 'reason': '已检查', 'evidence': [{'step': 'ui', 'quote': '包含焦点样式'}]})
    assert prd.view(str(tmp_path), 'demo')['items'][0]['status'] == 'passed'


def test_rework_or_artifact_change_invalidates_old_audit(tmp_path):
    from app import prd_audit as prd
    fixture_run(tmp_path)
    prd.define(str(tmp_path), 'demo', [{'id': 'R1', 'title': '焦点', 'acceptance': '支持焦点', 'steps': ['ui']}])
    events.emit(str(tmp_path), 'demo', 'step.completed', step='ui')
    prd.audit(str(tmp_path), 'demo', {'item_id': 'R1', 'status': 'passed', 'reason': '检查', 'evidence': [{'step': 'ui', 'quote': '焦点样式'}]})
    events.emit(str(tmp_path), 'demo', 'step.rework', step='ui')
    assert prd.view(str(tmp_path), 'demo')['items'][0]['status'] == 'stale'


def test_unknown_step_and_path_traversal_rejected(tmp_path):
    from app import prd_audit as prd
    fixture_run(tmp_path)
    with pytest.raises(HTTPException):
        prd.define(str(tmp_path), 'demo', [{'id': 'R1', 'title': 'x', 'acceptance': 'x', 'steps': ['other']}])
    with pytest.raises(HTTPException):
        prd.view(str(tmp_path), '../escape')


def test_definition_change_invalidates_previous_pass(tmp_path):
    from app import prd_audit as prd
    fixture_run(tmp_path)
    items = [{'id': 'R1', 'title': '焦点', 'acceptance': '焦点样式', 'steps': ['ui']}]
    prd.define(str(tmp_path), 'demo', items)
    events.emit(str(tmp_path), 'demo', 'step.completed', step='ui')
    prd.audit(str(tmp_path), 'demo', {'item_id': 'R1', 'status': 'passed', 'reason': '检查', 'evidence': [{'step': 'ui', 'quote': '焦点样式'}]})
    prd.define(str(tmp_path), 'demo', [{**items[0], 'acceptance': '还需要读屏器支持'}])
    assert prd.view(str(tmp_path), 'demo')['items'][0]['status'] == 'pending'


def test_model_review_validates_quotes_and_records_result(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import prd_audit as prd
    from app.router import Provider
    fixture_run(tmp_path)
    prd.define(str(tmp_path), 'demo', [{'id': 'R1', 'title': '焦点', 'acceptance': '焦点样式', 'steps': ['ui']}])
    events.emit(str(tmp_path), 'demo', 'step.completed', step='ui')
    class FakeRouter:
        def pick(self, requested=None, role='worker', tier=None):
            assert role == 'reviewer' and tier == 'heavy'
            return Provider(name='reviewer', api_key='fake', base_url='https://invalid', model='fake')
        def call(self, *args):
            return json.dumps({'results': [{'item_id': 'R1', 'status': 'passed', 'reason': '已验证原文', 'evidence': [{'step': 'ui', 'quote': '焦点样式'}]}]})
    app = FastAPI()
    app.include_router(prd.make_router(str(tmp_path), FakeRouter))
    response = TestClient(app).post('/api/prd/demo/review', json={})
    assert response.status_code == 200
    assert response.json()['report']['passed'] == 1


def test_real_router_pick_signature_reaches_provider_call(tmp_path, monkeypatch):
    """真实 Router.pick(requested, role, tier) 签名: 签名错会 500, 配了不可达
    provider 会走到模型调用失败(502)——证明 pick 成功返回。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import prd_audit as prd
    from app import router as router_mod
    fixture_run(tmp_path)
    (tmp_path / 'runs/demo/requirement.txt').write_text('添加按钮', encoding='utf-8')
    real = router_mod.Router({'fake-review': router_mod.Provider(
        name='fake-review', base_url='http://127.0.0.1:9', api_key='x', model='m')})
    def offline_failure(*args, **kwargs):
        raise RuntimeError('synthetic transport unavailable')
    monkeypatch.setattr(real, 'call', offline_failure)
    app = FastAPI()
    app.include_router(prd.make_router(str(tmp_path), lambda: real))
    response = TestClient(app, raise_server_exceptions=False).post('/api/prd/demo/draft', json={})
    assert response.status_code == 502  # pick 成功, 调用失败(不可达端点)


def test_no_api_reviewer_gives_actionable_error(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import prd_audit as prd
    fixture_run(tmp_path)
    (tmp_path / 'runs/demo/requirement.txt').write_text('添加按钮', encoding='utf-8')
    class EmptyRouter:
        def pick(self, *args, **kwargs):
            raise RuntimeError('no channel')
    app = FastAPI()
    app.include_router(prd.make_router(str(tmp_path), EmptyRouter))
    response = TestClient(app, raise_server_exceptions=False).post('/api/prd/demo/draft', json={})
    assert response.status_code == 400
    assert 'API' in response.json()['detail']


def test_failed_test_cannot_be_accepted(tmp_path):
    from app import prd_audit as prd
    fixture_run(tmp_path)
    prd.define(str(tmp_path), 'demo', [{'id': 'R1', 'title': '焦点', 'acceptance': '焦点样式', 'steps': ['ui']}])
    events.emit(str(tmp_path), 'demo', 'step.completed', step='ui')
    events.emit(str(tmp_path), 'demo', 'step.tests', step='ui', ok=False)
    with pytest.raises(HTTPException):
        prd.audit(str(tmp_path), 'demo', {'item_id': 'R1', 'status': 'passed', 'reason': '检查', 'evidence': [{'step': 'ui', 'quote': '焦点样式'}]})
