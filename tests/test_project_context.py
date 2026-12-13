import pytest

from app.project_context import build_context_packet, resolve_refs
from test_project_contracts import contract


CHANNEL = {'context_tokens': 16000, 'max_output_tokens': 2000}


def test_required_refs_are_not_truncated_and_optional_items_can_be_omitted():
    c = contract(max_input_tokens=1000, optional_context_refs=['extra'])
    packet = build_context_packet(c, {'requirement:current': 'hello', 'extra': 'X' * 10000}, CHANNEL, len)
    assert packet['complete']
    assert 'hello' in packet['prompt'] and 'X' * 100 not in packet['prompt']
    assert packet['optional_items'][0]['omission_reason'] == 'input_budget'
    required = build_context_packet(c, {'requirement:current': 'X' * 2000}, CHANNEL, len)
    assert not required['complete'] and required['reason'] == 'context_insufficient'
    assert required['prompt'] is None


def test_missing_reference_and_unknown_channel_window_prevent_dispatch():
    packet = build_context_packet(contract(), {}, CHANNEL, len)
    assert packet['missing_required_refs'] == ['requirement:current']
    assert not packet['complete']
    unknown = build_context_packet(contract(), {'requirement:current': 'hello'}, {}, len)
    assert not unknown['complete'] and unknown['reason'] == 'channel_window_unknown'


def test_window_accounts_for_output_and_is_not_a_cli_tool_limit():
    packet = build_context_packet(contract(max_output_tokens=1000), {'requirement:current': 'hello'},
                                  {'context_tokens': 600, 'max_output_tokens': 1000}, len)
    assert not packet['complete']
    good = build_context_packet(contract(), {'requirement:current': 'hello'}, CHANNEL, None)
    assert good['estimate_kind'] == 'utf8_bytes_upper_bound'
    assert good['context_control'] == 'prompt_only'


def test_serial_predecessor_is_not_a_content_dependency(tmp_path):
    c = contract(input_from=['needed'])
    refs = resolve_refs(c, {'requirement:current': 'request'}, str(tmp_path),
                        {'t-needed': 'good', 't-serial-only': 'private unrelated work'})
    assert refs['task:needed'] == 'good'
    assert not any('private unrelated' in str(value) for value in refs.values())
    packet = build_context_packet(c, refs, CHANNEL, len)
    assert 'good' in packet['prompt'] and 'private unrelated' not in packet['prompt']


@pytest.mark.parametrize('path', ['.env', 'credentials.json', '../escape', '/absolute'])
def test_sensitive_or_escaping_file_reference_is_never_read(tmp_path, path):
    c = contract(read_paths=[path])
    refs = resolve_refs(c, {'requirement:current': 'request'}, str(tmp_path), {})
    packet = build_context_packet(c, refs, CHANNEL, len)
    assert not packet['complete'] and packet['prompt'] is None


@pytest.mark.parametrize('credential', ['api_key="' + 'sk-' + 'a' * 32 + '"',
                                      'ghp_' + 'a' * 32, '-----BEGIN PRIVATE KEY-----'])
def test_file_content_with_embedded_credential_is_not_sent(tmp_path, credential):
    (tmp_path / 'source.py').write_text(credential)
    c = contract(read_paths=['source.py'])
    packet = build_context_packet(c, resolve_refs(c, {'requirement:current': 'request'}, str(tmp_path), {}), CHANNEL, len)
    assert not packet['complete'] and 'sk-' not in str(packet)


def test_file_reference_must_be_inside_declared_read_scope():
    from app.project_contracts import validate_contract
    with pytest.raises(ValueError, match='read_paths'):
        validate_contract(contract(optional_context_refs=['file:unrelated.py']), {})


def test_large_required_packet_filters_small_window_without_extra_calls(tmp_path):
    from types import SimpleNamespace
    from app.project_context import prepare_candidates
    from app.router import Provider
    a = Provider('small', '', '', 'm', kind='cli', cmd='unused')
    b = Provider('large', '', '', 'm', kind='cli', cmd='unused')
    caller = SimpleNamespace(base=str(tmp_path))
    step = {'id': 'impl', 'role': 'worker', 'workspace': str(tmp_path), 'system': 'worker',
            'contract': contract(), 'context_refs_seed': {'requirement:current': 'x' * 2000}}
    cfg = {'channels': {'small': {'context_tokens': 1600}, 'large': {'context_tokens': 16000}}}
    packets, rejected = prepare_candidates(caller, 'r', step, [a, b], cfg, set())
    assert set(packets) == {'large'}
    assert rejected['small']['reason'] == 'context_insufficient'


def test_pinned_skill_is_required_and_cannot_be_added_after_budget_check(tmp_path):
    from types import SimpleNamespace
    from app.project_context import prepare_candidates
    from app.router import Provider
    provider = Provider('worker', '', '', 'm', kind='cli', cmd='unused')
    runner = SimpleNamespace(_pinned_packs=['style'], _skills=lambda: {
        'style': {'mode': 'pack', 'system': 'Preserve public interfaces.'}})
    caller = SimpleNamespace(base=str(tmp_path), runner=runner)
    step = {'id': 'impl', 'role': 'worker', 'workspace': str(tmp_path), 'system': 'worker',
            'contract': contract(), 'context_refs_seed': {'requirement:current': 'request'}}
    packets, _ = prepare_candidates(caller, 'r', step, [provider], {
        'channels': {'worker': {'context_tokens': 16000}}}, set())
    packet = packets['worker']
    assert any(item['ref'] == 'skill:style' for item in packet['required_items'])
    assert 'Preserve public interfaces.' in packet['prompt']


def test_symlink_cannot_disguise_a_sensitive_file(tmp_path):
    secret = tmp_path / '.env'
    secret.write_text('private-value')
    try:
        (tmp_path / 'safe.txt').symlink_to(secret)
    except OSError:
        pytest.skip('symlinks unavailable')
    c = contract(read_paths=['safe.txt'])
    refs = resolve_refs(c, {'requirement:current': 'request'}, str(tmp_path), {})
    packet = build_context_packet(c, refs, CHANNEL, len)
    assert not packet['complete']
    assert 'private-value' not in str(packet)
