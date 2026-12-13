from app.project_verification import classify_outcome, verification_summary


def test_worker_pass_without_trusted_checks_is_unverified():
    result = classify_outcome({'attempt_index': 1, 'execution_status': 'completed', 'worker_text': 'PASS'}, None)
    assert result['outcome'] == 'unverified'
    assert result['first_pass'] is None


def test_check_failure_beats_worker_pass_and_repair_keeps_first_failure():
    failed = classify_outcome({'attempt_index': 1, 'execution_status': 'completed', 'worker_text': 'PASS'},
                              {'status': 'fail', 'trusted': True})
    assert failed['outcome'] == 'quality_fail' and failed['first_pass'] is False
    repaired = classify_outcome({'attempt_index': 2, 'execution_status': 'completed'},
                                {'status': 'pass', 'trusted': True})
    assert repaired['outcome'] == 'pass_after_repair' and repaired['first_pass'] is False


def test_modified_tests_never_become_independent_passes():
    assert verification_summary([{'ok': True, 'trusted': False}], True)['status'] == 'unverified'
    assert verification_summary([], True)['status'] == 'unverified'
    assert verification_summary([{'ok': False, 'trusted': True}], True)['status'] == 'fail'
    assert verification_summary([{'ok': False, 'trusted': True},
                                 {'ok': True, 'trusted': False}], True)['status'] == 'fail'


def test_failed_worker_cannot_hide_out_of_scope_writes_by_handoff(tmp_path):
    import sys
    from types import SimpleNamespace
    from app import events
    from app.project_check_registry import freeze_registry
    from app.project_verification import VerificationFailed
    from test_project_pool_execution import setup
    from test_project_contracts import contract
    import pytest
    calls = []
    def invoke(run, step, tier, context, observer, errors):
        calls.append(step['provider'])
        if step['provider'] == 'a':
            (tmp_path / 'outside.py').write_text('bad')
            raise TimeoutError('timed out')
        (tmp_path / 'artifact.py').write_text('done')
        return 'PASS', SimpleNamespace(name='b'), tier
    caller, _ = setup(tmp_path, invoke)
    frozen = freeze_registry({'checks': {}}, str(tmp_path))
    events.emit(str(tmp_path), 'r', 'project.acceptance_registry.frozen', registry=frozen)
    with pytest.raises(VerificationFailed, match='scope_violation'):
        caller('r', {'id': 't-impl', 'role': 'worker', 'task': 'write', 'workspace': str(tmp_path),
                     'contract': contract(), 'registry_digest': frozen['digest']}, 'mid', '', lambda e: None, {})
    assert calls == ['a']


def test_handoff_keeps_failed_attempt_and_does_not_award_first_pass(tmp_path):
    from types import SimpleNamespace
    from app import events
    from app.project_check_registry import freeze_registry
    from test_project_pool_execution import setup
    from test_project_contracts import contract
    import sys

    def invoke(run, step, tier, context, observer, errors):
        if step['provider'] == 'a':
            raise TimeoutError('timed out')
        (tmp_path / 'artifact.py').write_text('done')
        return 'PASS', SimpleNamespace(name='b', model='offline'), tier
    caller, rows = setup(tmp_path, invoke)
    frozen = freeze_registry({'checks': {'node': {
        'argv': [sys.executable, '-c', 'assert True'], 'scope': 'node', 'check_version': '1'}}}, str(tmp_path))
    events.emit(str(tmp_path), 'r', 'project.acceptance_registry.frozen', registry=frozen)
    step = {'id': 't-impl', 'role': 'worker', 'task': 'write', 'workspace': str(tmp_path),
            'contract': contract(check_ids=['node']), 'registry_digest': frozen['digest']}
    caller('r', step, 'mid', '', lambda e: None, {})
    facts = [e for e in events.replay(str(tmp_path), 'r') if e['type'] == 'project.task.verified']
    assert len(facts) == 2
    assert facts[0]['outcome'] != 'pass_first'
    assert facts[1]['outcome'] == 'pass_after_repair' and facts[1]['first_pass'] is False


def test_v2_reuse_requires_file_to_task_evidence(tmp_path):
    import hashlib
    from app.project_planning import verify_reuse
    (tmp_path / 'owned.py').write_text('owned')
    (tmp_path / 'other.py').write_text('other')
    files = {name: hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
             for name in ('owned.py', 'other.py')}
    journal = [{'type': 'project.plan.recorded', 'run': 'source', 'schema_version': 2,
                'tasks': [{'id': 'impl'}]},
               {'type': 'project.acceptance.recorded', 'run': 'source', 'status': 'accepted',
                'revision': 1, 'files': files}]
    evidence = [{'type': 'project.task.verified', 'run_id': 'source', 'task_id': 'impl',
                 'outcome': 'pass_first', 'evidence_grade': 'independent',
                 'files': {'owned.py': files['owned.py']}}]
    request = {'base_revision': 1, 'reused_tasks': [
        {'task_id': 'impl', 'source_run': 'source', 'paths': ['other.py'], 'reason': 'reuse'}]}
    _, error = verify_reuse(request, journal, str(tmp_path), task_evidence=evidence)
    assert error and 'task' in error
    request['reused_tasks'][0]['paths'] = ['owned.py']
    assert verify_reuse(request, journal, str(tmp_path), task_evidence=evidence)[1] is None
