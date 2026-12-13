"""Caller-owned delivery boundary tests, including incomplete snapshots."""
import hashlib,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_projects import env,_mk_service
from app import run_control
from app import projects as project_module


def staged_completed(env):
    svc=_mk_service(env);p=svc.create('Deliver checked code',test_commands=[[sys.executable,'-c',"print('independent-ok')"]])
    workspace=Path(p['workspace'])
    (workspace/'one.py').write_text('one=1\n',encoding='utf-8')
    (workspace/'two.py').write_text('two=2\n',encoding='utf-8')
    baseline,digest=svc._capture_baseline(p['workspace'],'delivery-run')
    svc.store.record(p['id'],'project.run.associated',run_id='delivery-run',revision=1)
    (workspace/'one.py').write_text('one=3\n',encoding='utf-8')
    run_control.write_state(env['base'],'delivery-run',{'status':'completed',
        'steps':[{'id':'review','kind':'review'}],'outputs':{'review':'PASS'}})
    return svc,p,workspace


def test_truncated_snapshot_cannot_claim_complete_acceptance(env,monkeypatch):
    svc,p,workspace=staged_completed(env)
    monkeypatch.setattr(project_module,'_SNAPSHOT_MAX_FILES',1)
    svc._settle(p['id'],'delivery-run',1,p['test_commands'],p['workspace'])
    current=svc.store.get(p['id'])
    assert current['acceptance']['status']=='needs_acceptance'
    assert current['acceptance'].get('coverage',{}).get('complete') is False
    assert not current['acceptance'].get('removed'), 'unscanned files must not be reported deleted'


def test_complete_delivery_has_revision_bound_evidence(env):
    svc,p,workspace=staged_completed(env)
    svc._settle(p['id'],'delivery-run',1,p['test_commands'],p['workspace'])
    current=svc.get(p['id'])
    assert current['acceptance']['status']=='accepted'
    history=current['history'][0]
    assert history['revision']==1
    delivery=history['delivery']
    assert delivery and delivery['run_id']=='delivery-run'
    assert delivery['revision']==1
    assert delivery['changed']==['one.py']
    assert delivery['checks'][0]['ok'] is True
    assert delivery['files']['one.py']==hashlib.sha256((workspace/'one.py').read_bytes()).hexdigest()
