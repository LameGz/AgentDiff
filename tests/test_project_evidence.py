import json

import pytest

from app.project_evidence import build_evidence_index, evidence_for, load_evidence_index, wilson_lower

CHANNEL = {'provider': 'cheap', 'model': 'm', 'model_revision': 'm-20261001',
           'executor_kind': 'cli', 'executor_version': '1', 'prompt_version': 'packet/1',
           'version_status': 'pinned'}
CONTRACT = {'task_family': 'bounded_edit', 'coupling': 'low', 'write_paths': ['a.py'],
            'interfaces': ['f()'], 'max_input_tokens': 4000,
            'check_versions': {'unit': '1'}, 'context_phase': 'initial'}


def fact(case='case1', **over):
    return {'type': 'project.task.verified', 'run_id': 'run-' + case, 'seq': 1, 'ts': 100,
            'attempt_id': 'a-' + case, 'task_fingerprint': case, 'project_id': 'p-' + case,
            'channel': dict(CHANNEL), 'task_family': 'bounded_edit', 'coupling': 'low',
            'write_path_count': 1, 'interfaces_complete': True, 'input_tokens': 4000,
            'input_estimate_kind': 'declared', 'check_versions': {'unit': '1'},
            'context_phase': 'initial', 'outcome': 'pass_first', 'evidence_grade': 'independent',
            'checks': [{'check_id': 'unit', 'check_version': '1', 'ok': True, 'trusted': True}],
            'call_ids': ['call-' + case],
            **over}


def test_no_samples_is_not_zero_or_certain_success():
    assert wilson_lower(0, 0) is None
    assert .87 < wilson_lower(20, 20) < .90
    assert wilson_lower(1, 1) < .80
    with pytest.raises(ValueError):
        wilson_lower(True, 1)
    result = evidence_for(build_evidence_index([], 100), CHANNEL, CONTRACT, {})
    assert result['status'] == 'insufficient' and result['quality_rate'] is None
    assert result['empirical_eligible'] is False


def test_repeated_case_and_replayed_event_do_not_inflate_independent_count():
    same_case = fact(attempt_id='another', run_id='another-run', seq=2)
    index = build_evidence_index([fact(), fact(), same_case], 100)
    result = evidence_for(index, CHANNEL, CONTRACT, {})
    assert result['distinct_cases'] == 1
    assert result['observations'] == 2 and result['repeats'] == 1


@pytest.mark.parametrize('failure', ['rate_limited', 'context_insufficient', 'scope_violation'])
def test_rate_limits_affect_delivery_but_do_not_become_quality_failures(failure):
    index = build_evidence_index([fact('one'), fact('two', outcome=failure,
                                evidence_grade='execution', checks=[])], 100)
    result = evidence_for(index, CHANNEL, CONTRACT, {})
    assert result['quality_cases'] == 1 and result['quality_rate'] == 1
    assert result['delivery_cases'] == 2 and result['delivery_rate'] == .5


@pytest.mark.parametrize('field,value', [('model_revision', 'different'), ('executor_version', '2'),
                                        ('prompt_version', 'packet/2')])
def test_different_versions_do_not_mix(field, value):
    channel = {**CHANNEL, field: value}
    result = evidence_for(build_evidence_index([fact()], 100), channel, CONTRACT, {})
    assert result['distinct_cases'] == 0 and not result['empirical_eligible']


def test_check_versions_and_repair_context_do_not_mix():
    index = build_evidence_index([fact(), fact('repair', context_phase='repair', outcome='pass_after_repair')], 100)
    assert evidence_for(index, CHANNEL, CONTRACT, {})['distinct_cases'] == 1
    assert evidence_for(index, CHANNEL, {**CONTRACT, 'check_versions': {'unit': '2'}}, {})['distinct_cases'] == 0


def test_changed_check_definition_cannot_reuse_old_quality_even_if_label_is_same():
    row = fact(check_fingerprints={'unit': 'old-definition'})
    index = build_evidence_index([row], 100)
    query = {**CONTRACT, 'check_fingerprints': {'unit': 'new-definition'}}
    assert evidence_for(index, CHANNEL, query, {})['distinct_cases'] == 0


def test_malformed_old_stream_disables_automatic_eligibility(tmp_path):
    root = tmp_path / 'runs' / 'old-run'
    root.mkdir(parents=True)
    (root / 'events.jsonl').write_text('{broken\n')
    index = load_evidence_index(str(tmp_path), cutoff_ts=100)
    assert index['source_complete'] is False and index['source_errors']


def test_eligibility_requires_diversity_freshness_known_versions_and_normal_risk():
    rows = [fact(str(i), project_id='family-' + str(i % 3)) for i in range(20)]
    index = build_evidence_index(rows, 100)
    assert evidence_for(index, CHANNEL, CONTRACT, {})['empirical_eligible']
    assert not evidence_for(index, CHANNEL, {**CONTRACT, 'risk': 'high'}, {})['empirical_eligible']
    stale = build_evidence_index(rows, 100 + 31 * 86400)
    assert evidence_for(stale, CHANNEL, CONTRACT, {})['status'] == 'stale'
    unpinned = {**CHANNEL, 'version_status': 'alias_unpinned'}
    assert not evidence_for(index, unpinned, CONTRACT, {})['empirical_eligible']
    one_project = [fact(str(i), project_id='same') for i in range(20)]
    assert not evidence_for(build_evidence_index(one_project, 100), CHANNEL, CONTRACT, {})['empirical_eligible']


def test_future_untrusted_and_cancelled_records_cannot_create_quality_evidence():
    rows = [fact('future', ts=101), fact('untrusted', checks=[{'ok': True, 'trusted': False}]),
            fact('cancelled', outcome='cancelled', evidence_grade='execution', checks=[])]
    result = evidence_for(build_evidence_index(rows, 100), CHANNEL, CONTRACT, {})
    assert result['quality_cases'] == 0
    assert result['empirical_eligible'] is False


def test_conflicting_repeats_are_not_cherry_picked_as_success():
    failed = fact(attempt_id='failed', run_id='other', outcome='quality_fail',
                  checks=[{'check_id': 'unit', 'check_version': '1', 'ok': False, 'trusted': True}])
    result = evidence_for(build_evidence_index([fact(), failed], 100), CHANNEL, CONTRACT, {})
    assert result['quality_cases'] == 1 and result['quality_rate'] == 0


def test_cache_rebuild_is_deterministic_and_reads_all_run_streams(tmp_path):
    from app import events
    row = fact()
    row.pop('run_id'); row.pop('seq'); row.pop('ts'); row.pop('type')
    events.emit(str(tmp_path), 'old-run', 'project.task.verified', **row)
    first = load_evidence_index(str(tmp_path), cutoff_ts=10**12)
    cache = tmp_path / 'capability-index-v1.json'
    cache.write_text('{broken', encoding='utf-8')
    assert load_evidence_index(str(tmp_path), cutoff_ts=10**12) == first
    cache.unlink()
    assert load_evidence_index(str(tmp_path), cutoff_ts=10**12) == first
    events.emit(str(tmp_path), 'new-run', 'project.task.verified', **{**row, 'attempt_id': 'new', 'task_fingerprint': 'new'})
    second = load_evidence_index(str(tmp_path), cutoff_ts=10**12)
    assert second['source_cursor'] != first['source_cursor']


def test_model_priors_do_not_turn_into_measured_quality(tmp_path):
    from app.model_capabilities import capability_view
    from app.router import Provider
    provider = Provider('worker', '', '', 'glm-5.3', kind='cli', cmd='unused')
    view = capability_view(provider, str(tmp_path), build_evidence_index([], 100))
    assert set(view) == {'prior', 'channel', 'measured'}
    assert view['measured']['status'] == 'insufficient'
    assert view['measured']['buckets'] == []


def test_valid_json_cache_with_tampered_index_is_rebuilt(tmp_path):
    first = load_evidence_index(str(tmp_path), cutoff_ts=100)
    path = tmp_path / 'capability-index-v1.json'
    saved = json.loads(path.read_text())
    saved['index']['source_complete'] = False
    path.write_text(json.dumps(saved))
    assert load_evidence_index(str(tmp_path), cutoff_ts=100) == first


def test_experimental_samples_are_visible_but_cannot_qualify_normal_dispatch():
    rows = [fact(str(i), experimental=True) for i in range(20)]
    index = build_evidence_index(rows, 100)
    assert evidence_for(index, CHANNEL, CONTRACT, {})['distinct_cases'] == 0
    experimental = evidence_for(index, CHANNEL, {**CONTRACT, 'experimental': True}, {})
    assert experimental['quality_cases'] == 20
    assert experimental['empirical_eligible'] is False


def test_conflicting_reports_for_one_attempt_keep_both_source_references():
    failed = fact(seq=1, outcome='quality_fail', checks=[{
        'check_id': 'unit', 'check_version': '1', 'ok': False, 'trusted': True}])
    passed = fact(seq=2)
    result = evidence_for(build_evidence_index([passed, failed], 100), CHANNEL, CONTRACT, {})
    assert result['observations'] == 1 and result['quality_rate'] == 0
    assert set(result['evidence_ids']) == {'run-case1:1', 'run-case1:2'}
