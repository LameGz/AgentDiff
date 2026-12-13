import sys

import pytest

from app import events, run_control
from app.project_check_registry import freeze_registry, validate_registry
from app.project_store import ProjectStore


def registry(**overrides):
    return {'checks': {'node': {'argv': [sys.executable, '-c', 'print("ok")'],
                               'cwd': '.', 'timeout': 5, 'scope': 'node',
                               'check_version': '1', 'trusted_paths': []}}, **overrides}


def test_registry_is_versioned_durable_and_leased(tmp_path):
    store = ProjectStore(str(tmp_path / 'data'))
    p = store.create('Build')
    store.update_acceptance_registry(p['id'], registry())
    first = store.get(p['id'])['acceptance_registry']
    assert first['version'] == 1
    lease = store.acquire_lease(p['id'])
    try:
        with pytest.raises(run_control.RunBusy):
            store.update_acceptance_registry(p['id'], registry())
    finally:
        lease.close()
    store.update_acceptance_registry(p['id'], registry())
    assert store.get(p['id'])['acceptance_registry']['version'] == 2
    history = events.replay(str(tmp_path / 'data'), store.run_key(p['id']))
    assert len([e for e in history if e['type'] == 'project.acceptance_registry.updated']) == 2


@pytest.mark.parametrize('field,value', [('cwd', '../escape'), ('timeout', True),
                                      ('argv', 'python -c evil'), ('scope', 'random')])
def test_invalid_registered_check_is_rejected(field, value):
    raw = registry()
    raw['checks']['node'][field] = value
    with pytest.raises(ValueError, match=field):
        validate_registry(raw)


def test_registry_freezes_trusted_files_and_legacy_integration_commands(tmp_path):
    check = tmp_path / 'check.py'
    check.write_text('assert True', encoding='utf-8')
    raw = registry()
    raw['checks']['node']['trusted_paths'] = ['check.py']
    frozen = freeze_registry(raw, str(tmp_path), [[sys.executable, '-c', 'print(1)']])
    assert len(frozen['checks']['node']['files']['check.py']) == 64
    assert any(c['scope'] == 'integration' for c in frozen['checks'].values())
    check.write_text('assert False', encoding='utf-8')
    assert frozen['checks']['node']['files']['check.py'] != __import__('hashlib').sha256(check.read_bytes()).hexdigest()


def test_registry_rejects_symlink_escape(tmp_path):
    target = tmp_path / 'outside'
    target.mkdir()
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    try:
        (workspace / 'link').symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip('symlinks unavailable')
    raw = registry()
    raw['checks']['node']['cwd'] = 'link'
    with pytest.raises(ValueError, match='escapes'):
        freeze_registry(raw, str(workspace))


def test_registered_check_can_be_cancelled_during_execution(tmp_path):
    import time
    from app.project_verification import run_registered_checks
    raw = registry()
    raw['checks']['node']['argv'] = [sys.executable, '-c', 'import time; time.sleep(4)']
    frozen = freeze_registry(raw, str(tmp_path))
    started = time.monotonic()
    def cancelled():
        if time.monotonic() - started > 0.3:
            raise run_control.RunCancelled('test cancellation')
    with pytest.raises(run_control.RunCancelled):
        run_registered_checks(frozen, ['node'], str(tmp_path), cancelled)
    assert time.monotonic() - started < 2


def test_delivery_snapshot_does_not_hide_symlink_directories(tmp_path):
    from app.project_delivery import snapshot_report
    outside = tmp_path / 'outside'
    outside.mkdir()
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    try:
        (workspace / 'linked-source').symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip('symlinks unavailable')
    report = snapshot_report(str(workspace))
    assert report['complete'] is False
    assert {'path': 'linked-source', 'reason': 'symlink'} in report['skipped']
