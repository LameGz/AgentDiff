"""A worker failure lives in the associated run stream, not only project facts."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_projects import env,_mk_service
from app import events,run_control

def test_cli_failure_detail_is_visible_in_project_acceptance(env):
    svc=_mk_service(env);p=svc.create('build',test_commands=[[sys.executable,'-c',"print('ok')"]])
    rid='worker-failure'
    svc.store.record(p['id'],'project.run.associated',run_id=rid,revision=1)
    run_control.write_state(env['base'],rid,{'status':'failed'})
    events.emit(env['base'],rid,'step.failed',step='t-backend',error='specific executor failure')
    events.emit(env['base'],rid,'run.failed',error='specific executor failure')
    svc._settle(p['id'],rid,1,p['test_commands'],p['workspace'])
    assert 'specific executor failure' in svc.store.get(p['id'])['acceptance']['reason']
