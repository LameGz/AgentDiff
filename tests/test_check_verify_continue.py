"""End-to-end tests for the v0.5.0 OPC daily loop: check, verify (with Spec binding), continue, and MCP."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from app import check_continue, main, mcp, verify_store


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ['git', '-C', str(root), '-c', 'user.name=Dev', '-c', 'user.email=dev@example.invalid',
         '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', *args],
        encoding='utf-8',
    ).strip()


def commit(root: Path, msg: str = 'commit') -> str:
    git(root, 'add', '.')
    git(root, 'commit', '-qm', msg)
    return git(root, 'rev-parse', 'HEAD')


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    repo = tmp_path / 'app_repo'
    repo.mkdir()
    git(repo, 'init', '-qb', 'main')
    (repo / 'SPEC.md').write_text(
        '# Spec\n\n- [x] price multiplies quantity by 20\n- [x] receipt formats ID\n',
        encoding='utf-8',
    )
    (repo / 'billing.py').write_text(
        'def price(qty):\n    return qty * 20\n\ndef receipt(num):\n    return f"R-{num}"\n',
        encoding='utf-8',
    )
    (repo / 'cart.py').write_text(
        'from billing import price\n\ndef total(qty):\n    return price(qty)\n',
        encoding='utf-8',
    )
    (repo / 'invoice.py').write_text(
        'from billing import receipt\n\ndef label(num):\n    return receipt(num)\n',
        encoding='utf-8',
    )
    (repo / 'checkout.py').write_text(
        'from cart import total\n\ndef run(qty):\n    return total(qty)\n',
        encoding='utf-8',
    )
    tests_dir = repo / 'tests'
    tests_dir.mkdir()
    (tests_dir / 'test_cart.py').write_text(
        'from cart import total\n\ndef test_total():\n    assert total(2) == 40\n',
        encoding='utf-8',
    )
    (tests_dir / 'test_invoice.py').write_text(
        'from invoice import label\n\ndef test_label():\n    assert label(3) == "R-3"\n',
        encoding='utf-8',
    )
    commit(repo, 'initial')
    return repo


def test_zero_setup_check_reverse_impact_and_symbol_priority(sample_repo: Path, capsys):
    # Edit ONLY billing.price() in the dirty working tree (no commit, no plan.json).
    billing = sample_repo / 'billing.py'
    billing.write_text(billing.read_text(encoding='utf-8').replace('* 20', '* 18'), encoding='utf-8')

    report = check_continue.check(sample_repo)
    assert report['dirty'] is True
    assert report['changed_files'] == ['billing.py']
    assert report['changed_symbols'] == {'billing.py': ['price']}

    direct_by_file = {r['file']: r for r in report['direct_importers']}
    assert direct_by_file['cart.py']['symbol_status'] == 'matched'
    assert direct_by_file['cart.py']['matched_symbols'] == ['price']
    assert direct_by_file['invoice.py']['symbol_status'] == 'other_symbols'

    transitive_files = {r['file'] for r in report['transitive_importers']}
    assert 'checkout.py' in transitive_files

    test_files = {t['file'] for t in report['affected_tests']}
    assert 'tests/test_cart.py' in test_files
    assert 'tests/test_invoice.py' in test_files
    assert report['counts']['untested_tests'] >= 2

    # CLI text, json, and zero-JS CSP HTML outputs all work cleanly.
    main.main(['check', '--workspace', str(sample_repo)])
    text_out = capsys.readouterr().out
    assert 'billing.py' in text_out and 'cart.py' in text_out and 'tests/test_cart.py' in text_out

    html_path = sample_repo.parent / 'check.html'
    main.main(['check', '--workspace', str(sample_repo), '--format', 'html', '--output', str(html_path)])
    html = html_path.read_text(encoding='utf-8')
    assert 'Content-Security-Policy' in html and '<script' not in html and 'billing.py' in html


def test_verify_records_real_command_spec_binding_and_auto_invalidates_on_dirty_edit(sample_repo: Path):
    # Verify cart test and bind it to SPEC.md line 3 while another test file is also dirty.
    other_test = sample_repo / 'tests' / 'test_invoice.py'
    other_test.write_text(other_test.read_text(encoding='utf-8') + '\n', encoding='utf-8')
    rec = verify_store.run_and_record(
        sample_repo,
        [sys.executable, '-m', 'pytest', 'tests/test_cart.py', '-q'],
        spec_ref='SPEC.md:3',
        capture_output=True,
    )
    assert rec['exit_code'] == 0 and rec['status'] == 'fresh'
    assert 'billing.py' in rec['covered_files'] and 'cart.py' in rec['covered_files']
    assert 'tests/test_invoice.py' not in rec['covered_files']
    assert rec['spec']['ref'] == 'SPEC.md:3'

    # Fresh before any code changes; unrelated dirty test stays unverified.
    fresh_report = check_continue.check(sample_repo)
    assert fresh_report['counts']['fresh_verifications'] == 1
    assert fresh_report['counts']['stale_verifications'] == 0
    assert 'tests/test_invoice.py' in fresh_report['untested_tests']
    assert 'tests/test_cart.py' not in fresh_report['untested_tests']

    # Edit indirect dependency billing.py in dirty working tree -> verification auto-invalidates!
    billing = sample_repo / 'billing.py'
    billing.write_text(billing.read_text(encoding='utf-8').replace('* 20', '* 19'), encoding='utf-8')
    stale_report = check_continue.check(sample_repo)
    assert stale_report['counts']['stale_verifications'] == 1
    stale_item = stale_report['verifications']['stale'][0]
    assert stale_item['status'] == 'stale'
    assert 'billing.py' in stale_item['changed_files']
    assert stale_item['spec']['ref'] == 'SPEC.md:3'
    assert any('tests/test_cart.py' in c for c in stale_report['next_commands'])

    # Restore billing.py, then edit SPEC.md:3 -> status becomes spec_changed!
    billing.write_text(billing.read_text(encoding='utf-8').replace('* 19', '* 20'), encoding='utf-8')
    spec = sample_repo / 'SPEC.md'
    spec.write_text(spec.read_text(encoding='utf-8').replace('by 20', 'by 25'), encoding='utf-8')
    spec_report = check_continue.check(sample_repo)
    assert spec_report['verifications']['stale'][0]['status'] == 'spec_changed'


def test_test_integrity_catches_deleted_assertions_and_added_skips(sample_repo: Path):
    test_file = sample_repo / 'tests' / 'test_cart.py'
    test_file.write_text(
        'import pytest\nfrom cart import total\n\n@pytest.mark.skip(reason="later")\ndef test_total():\n    total(2)\n',
        encoding='utf-8',
    )
    report = check_continue.check(sample_repo)
    assert len(report['integrity_warnings']) == 1
    warn = report['integrity_warnings'][0]
    assert warn['file'] == 'tests/test_cart.py'
    assert warn['removed_assertions'] == 1 and warn['added_assertions'] == 0
    assert warn['added_skips'] == 1


def test_worktree_collision_radar_detects_direct_and_dependency_overlaps(sample_repo: Path, tmp_path: Path):
    sibling = tmp_path / 'wt_billing'
    git(sample_repo, 'worktree', 'add', '-q', '-b', 'feat-sibling', str(sibling))
    try:
        # Sibling worktree edits cart.py (which depends on billing.py) and invoice.py.
        (sibling / 'cart.py').write_text(
            'from billing import price\n\ndef total(qty):\n    return price(qty) + 1\n',
            encoding='utf-8',
        )
        (sibling / 'invoice.py').write_text(
            'from billing import receipt\n\ndef label(num):\n    return receipt(num) + "!"\n',
            encoding='utf-8',
        )
        # Main worktree edits billing.py (upstream of sibling's cart.py) AND invoice.py (direct overlap!).
        (sample_repo / 'billing.py').write_text(
            'def price(qty):\n    return qty * 25\n\ndef receipt(num):\n    return f"R-{num}"\n',
            encoding='utf-8',
        )
        (sample_repo / 'invoice.py').write_text(
            'from billing import receipt\n\ndef label(num):\n    return receipt(num) + "?"\n',
            encoding='utf-8',
        )
        report = check_continue.check(sample_repo)
        assert len(report['worktree_collisions']) == 1
        col = report['worktree_collisions'][0]
        assert col['branch'] == 'feat-sibling'
        assert col['direct_overlap'] == ['invoice.py']
        assert col['downstream_overlap'] == ['cart.py']
    finally:
        git(sample_repo, 'worktree', 'remove', '--force', str(sibling))


def test_dirty_safe_continue_save_show_drift_and_mcp_boundaries(sample_repo: Path, monkeypatch):
    # Work in progress on a dirty working tree.
    (sample_repo / 'billing.py').write_text(
        'def price(qty):\n    return qty * 22\n\ndef receipt(num):\n    return f"R-{num}"\n',
        encoding='utf-8',
    )
    monkeypatch.setenv('AGENTDIFF_WORKSPACE', str(sample_repo))

    # Missing state still returns live hard facts.
    missing = json.loads(mcp._dispatch('agentdiff_continue', {'action': 'show'}))
    assert missing['status'] == 'missing'
    assert missing['live_facts']['dirty'] is True
    assert missing['live_facts']['dirty_files'] == ['billing.py']

    # Save dirty handoff via MCP (secret filtering still active).
    with pytest.raises(ValueError):
        mcp._dispatch('agentdiff_continue', {
            'action': 'save', 'done': 'sk-proj-1234567890abcdef123456', 'next': 'continue',
        })

    saved = json.loads(mcp._dispatch('agentdiff_continue', {
        'action': 'save',
        'goal': '调整单价计算',
        'done': '已修改 billing.price 系数为 22',
        'next': '更新 test_cart.py 并跑通验证',
        'decision': '先保留 receipt 格式不变',
    }))
    assert saved['status'] == 'saved' and saved['dirty'] is True

    # New window opens on the EXACT same dirty working tree -> ready (dirty_matched=True)!
    resumed = json.loads(mcp._dispatch('agentdiff_continue', {'action': 'show'}))
    assert resumed['status'] == 'ready'
    assert resumed['dirty_matched'] is True
    assert resumed['saved_notes']['done'] == '已修改 billing.price 系数为 22'
    assert resumed['drift'] is None

    # Another edit happens -> status is drifted, showing exact changed files while preserving notes!
    (sample_repo / 'cart.py').write_text(
        'from billing import price\n\ndef total(qty):\n    return price(qty) + 2\n',
        encoding='utf-8',
    )
    drifted = json.loads(mcp._dispatch('agentdiff_continue', {'action': 'show'}))
    assert drifted['status'] == 'drifted'
    assert drifted['drift']['files_changed_since_save'] == ['cart.py']
    assert drifted['saved_notes']['next'] == '更新 test_cart.py 并跑通验证'

    # MCP agentdiff_check works read-only and rejects unknown parameters.
    chk = json.loads(mcp._dispatch('agentdiff_check', {}))
    assert chk['dirty'] is True and 'billing.py' in chk['changed_files']
    with pytest.raises(ValueError):
        mcp._dispatch('agentdiff_check', {'workspace': '..'})
    with pytest.raises(ValueError):
        mcp._dispatch('agentdiff_continue', {'action': 'save', 'done': 'x', 'next': 'y', 'command': 'ls'})


def test_v051_hardening_artifacts_deleted_modules_deleted_tests_and_partial_verify(sample_repo: Path):
    # 1. Cache artifacts (.pyc) and tests/conftest.py are never treated as executable tests.
    pycache = sample_repo / 'tests' / '__pycache__'
    pycache.mkdir()
    (pycache / 'test_cart.cpython-313.pyc').write_bytes(b'\x00\x01')
    (sample_repo / 'tests' / 'conftest.py').write_text('FIXTURE = 1\n', encoding='utf-8')
    (sample_repo / 'tests' / 'test_new.py').write_text(
        'import pytest\npytestmark = pytest.mark.skip(reason="wip")\ndef test_wip(): assert True\n',
        encoding='utf-8',
    )

    # 2. Delete billing.py (module) and tests/test_invoice.py (whole test file).
    (sample_repo / 'billing.py').unlink()
    (sample_repo / 'tests' / 'test_invoice.py').unlink()

    report = check_continue.check(sample_repo)
    # .pyc excluded from dirty_files and affected_tests; conftest.py excluded from affected_tests.
    assert not any('__pycache__' in p or p.endswith('.pyc') for p in report['dirty_files'])
    assert 'tests/conftest.py' not in {t['file'] for t in report['affected_tests']}

    # Deleted billing.py still surfaces cart.py and invoice.py as direct_importers!
    importers = {r['file'] for r in report['direct_importers']}
    assert 'cart.py' in importers and 'invoice.py' in importers

    # Deleted test file + untracked test with pytestmark skip BOTH trigger integrity warnings!
    by_warn = {w['file']: w for w in report['integrity_warnings']}
    assert by_warn['tests/test_invoice.py']['deleted_file'] is True
    assert by_warn['tests/test_new.py']['added_skips'] == 1


def test_v051_js_no_fake_test_cmd_partial_node_selector_unscoped_and_html_empty(sample_repo: Path):
    # 1. JS/TS without package.json runner never suggests POSIX `test <path>`.
    (sample_repo / 'app.ts').write_text('export const x = 1;\n', encoding='utf-8')
    (sample_repo / 'app.test.ts').write_text("import { x } from './app';\nexpect(x).toBe(1);\n", encoding='utf-8')
    commit(sample_repo, 'add ts')
    (sample_repo / 'app.ts').write_text('export const x = 2;\n', encoding='utf-8')
    js_report = check_continue.check(sample_repo)
    assert not any(c.startswith('test ') for c in js_report['next_commands'])

    # With vitest in package.json, suggests `npx vitest run app.test.ts`.
    (sample_repo / 'package.json').write_text('{"devDependencies":{"vitest":"^2.0.0"}}\n', encoding='utf-8')
    js_report2 = check_continue.check(sample_repo)
    assert 'npx vitest run app.test.ts' in js_report2['next_commands']

    # 2. Single pytest node selector (::test_total) marks partial_verified, NOT full verified.
    (sample_repo / 'billing.py').write_text(
        'def price(qty):\n    return qty * 20\n\ndef receipt(num):\n    return f"R-{num}"\n',
        encoding='utf-8',
    )
    rec = verify_store.run_and_record(
        sample_repo,
        [sys.executable, '-m', 'pytest', 'tests/test_cart.py::test_total', '-q'],
        capture_output=True,
    )
    assert rec['partial_run'] is True
    chk = check_continue.check(sample_repo)
    cart_row = next((t for t in chk['affected_tests'] if t['file'] == 'tests/test_cart.py'), None)
    if cart_row:
        assert cart_row['verified'] is False and cart_row.get('partial_verified') is True

    # 3. Invalid timeout rejected; unscoped command (no tests & no dirty files) is never 'fresh'.
    with pytest.raises(ValueError, match='timeout'):
        verify_store.run_and_record(sample_repo, [sys.executable, '-c', 'pass'], timeout=0)

    # 4. Dirty README-only checkout does not say "当前工作区干净" in HTML.
    commit(sample_repo, 'clean state')
    (sample_repo / 'README.md').write_text('updated docs\n', encoding='utf-8')
    doc_chk = check_continue.check(sample_repo)
    html = check_continue.format_check_html(doc_chk)
    assert '当前工作区干净' not in html and '存在改动' in html

    # 5. Dedup next_commands when stale verify already covers tests/test_cart.py.
    verify_store.run_and_record(
        sample_repo,
        [sys.executable, '-m', 'pytest', 'tests/test_cart.py', '-q'],
        capture_output=True,
    )
    (sample_repo / 'billing.py').write_text(
        'def price(qty):\n    return qty * 21\n\ndef receipt(num):\n    return f"R-{num}"\n',
        encoding='utf-8',
    )
    dedup = check_continue.check(sample_repo)
    cart_cmds = [c for c in dedup['next_commands'] if 'tests/test_cart.py' in c]
    assert len(cart_cmds) == 1


def test_v051_review_blockers_python_m_unscoped_base_delete_tracked_build_and_conftest(sample_repo: Path):
    # 1. Clean repo `python -c pass` is NOT a test runner -> unscoped, never verifies repo tests!
    unscoped = verify_store.run_and_record(
        sample_repo, [sys.executable, '-c', 'pass'], capture_output=True
    )
    assert unscoped['status'] == 'unscoped' and unscoped['covered_files'] == {}
    chk_unscoped = check_continue.check(sample_repo)
    assert chk_unscoped['counts']['unscoped_verifications'] == 1
    assert chk_unscoped['counts']['fresh_verifications'] == 0

    # 2. `python -m pytest tests/test_cart.py` must NOT treat Python's `-m` as partial_run;
    #    attached `-kfoo` MUST be partial_run; trailing slash `tests/` must resolve test files!
    full = verify_store.run_and_record(
        sample_repo, [sys.executable, '-m', 'pytest', 'tests/test_cart.py', '-q'], capture_output=True
    )
    assert full['partial_run'] is False and full['status'] == 'fresh'
    k_attached = verify_store.run_and_record(
        sample_repo, [sys.executable, '-m', 'pytest', 'tests/test_cart.py', '-ktotal', '-q'], capture_output=True
    )
    assert k_attached['partial_run'] is True
    trailing = verify_store.run_and_record(
        sample_repo, [sys.executable, '-m', 'pytest', 'tests/', '-q'], capture_output=True
    )
    assert trailing['partial_run'] is False
    assert set(trailing['targets']) == {'tests/test_cart.py', 'tests/test_invoice.py'}

    # 3. Git-tracked `src/build/tool.py` is NEVER dropped by cache/artifact filtering!
    build_dir = sample_repo / 'src' / 'build'
    build_dir.mkdir(parents=True)
    tool_py = build_dir / 'tool.py'
    tool_py.write_text('VALUE = 1\n', encoding='utf-8')
    commit(sample_repo, 'add tracked build module')
    tool_py.write_text('VALUE = 2\n', encoding='utf-8')
    build_chk = check_continue.check(sample_repo)
    assert 'src/build/tool.py' in build_chk['dirty_files']
    commit(sample_repo, 'update tracked build module')

    # 4. `conftest.py` adding `collect_ignore` triggers test integrity warning.
    (sample_repo / 'tests' / 'conftest.py').write_text("collect_ignore = ['test_cart.py']\n", encoding='utf-8')
    conf_chk = check_continue.check(sample_repo)
    assert any(w['file'] == 'tests/conftest.py' and w['added_skips'] == 1 for w in conf_chk['integrity_warnings'])
    (sample_repo / 'tests' / 'conftest.py').unlink()

    # 5. `--base` committed deletions still surface broken importers and deleted test warnings,
    #    and never recommend running the deleted test!
    base_head = git(sample_repo, 'rev-parse', 'HEAD')
    (sample_repo / 'billing.py').unlink()
    (sample_repo / 'tests' / 'test_invoice.py').unlink()
    commit(sample_repo, 'delete billing and invoice test')
    base_chk = check_continue.check(sample_repo, base=base_head)
    assert 'cart.py' in {r['file'] for r in base_chk['direct_importers']}
    assert any(w['file'] == 'tests/test_invoice.py' and w['deleted_file'] is True
               for w in base_chk['integrity_warnings'])
    assert 'tests/test_invoice.py' not in {t['file'] for t in base_chk['affected_tests']}
    assert not any('test_invoice.py' in c for c in base_chk['next_commands'])
