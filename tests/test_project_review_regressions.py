"""Independent reviewer checks, beyond generated module tests (zero network)."""
import pytest

from app import run_control
from app.project_store import ProjectStore


@pytest.mark.parametrize('requirement', [
    'Add password login and audit token usage.',
    '统计模型 token 消耗并实现密码登录',
])
def test_normal_auth_and_token_requirements_are_valid(tmp_path, requirement):
    store = ProjectStore(str(tmp_path))
    project = store.create(requirement)
    store.append_message(project['id'], requirement + ' with CSV export')
    assert store.get(project['id'])['requirements'] == [requirement, requirement + ' with CSV export']


def test_acceptance_evidence_survives_event_replay(tmp_path):
    base = str(tmp_path)
    store = ProjectStore(base)
    project = store.create('Build a report')
    store.record(project['id'], 'project.run.associated', run_id='run-one', revision=1)
    run_control.write_state(base, 'run-one', {'status': 'completed'})
    checks = [{'argv': ['python', 'verify.py'], 'ok': True, 'returncode': 0}]
    files = {'report.py': 'ab12'}
    store.record(project['id'], 'project.acceptance.recorded', run_id='run-one', revision=1,
                 status='accepted', checks=checks, files=files)
    recovered = ProjectStore(base).get(project['id'])['acceptance']
    assert recovered['checks'] == checks
    assert recovered['files'] == files
    assert recovered['revision'] == 1


def test_new_run_never_reuses_previous_run_acceptance(tmp_path):
    base = str(tmp_path)
    store = ProjectStore(base)
    project = store.create('Build a report')
    store.record(project['id'], 'project.run.associated', run_id='run-one', revision=1)
    run_control.write_state(base, 'run-one', {'status': 'completed'})
    store.record(project['id'], 'project.acceptance.recorded', run_id='run-one', revision=1,
                 status='accepted', checks=[], files={'report.py': 'abc'})
    store.record(project['id'], 'project.run.associated', run_id='run-two', revision=1)
    run_control.write_state(base, 'run-two', {'status': 'completed'})
    recovered = store.get(project['id'])
    assert recovered['status'] != 'accepted'
    assert not recovered['acceptance'] or recovered['acceptance']['status'] != 'accepted'


def test_late_old_run_acceptance_never_overrides_latest_run(tmp_path):
    base=str(tmp_path)
    store=ProjectStore(base)
    project=store.create('Build a report')
    for rid in ('run-one','run-two'):
        store.record(project['id'],'project.run.associated',run_id=rid,revision=1)
        run_control.write_state(base,rid,{'status':'completed'})
    store.record(project['id'],'project.acceptance.recorded',run_id='run-one',revision=1,
                 status='accepted',checks=[],files={'report.py':'abc'})
    assert store.get(project['id'])['status']!='accepted'
    # latest-run+latest-revision acceptance must match run-two, not the stale run-one
    latest = store.get(project['id'])
    acc = latest['acceptance'] or {}
    assert acc.get('status') != 'accepted' or acc.get('run_id') == 'run-two'
    # original evidence stays intact in the journal
    from app import events
    originals = [e for e in events.replay(base, store.run_key(project['id']))
                 if e['type'] == 'project.acceptance.recorded']
    assert len(originals) == 1
    assert originals[0].get('files') == {'report.py': 'abc'}
    assert originals[0].get('status') == 'accepted'
