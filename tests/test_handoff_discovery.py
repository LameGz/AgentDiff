"""Offline tests using small committed projects and actual import statements."""
import json
import subprocess

import pytest

from app import main, mcp
from app.handoff import _storage_path, handoff


def git(repo, *args):
    return subprocess.check_output(
        ['git', '-C', str(repo), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
         '-c', 'commit.gpgSign=false', *args], encoding='utf-8').strip()


def commit(repo, files):
    for name, text in files.items():
        path = repo / name
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(text, encoding='utf-8')
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'snapshot')


def task(name, outputs=(), reads=(), needs=()):
    return dict(id=name, task='non-public description', needs=list(needs),
                contract=dict(write_paths=list(outputs), read_paths=list(reads)))


@pytest.fixture
def project(tmp_path_factory, monkeypatch):
    tmp_path = tmp_path_factory.mktemp('dep')
    repo = tmp_path / 'repo'
    repo.mkdir()
    git(repo, 'init', '-qb', 'main')
    git(repo, 'remote', 'add', 'origin', 'git@example.invalid:team/demo.git')
    monkeypatch.setenv('AGENT_TREE_HANDOFF_DIR', str(tmp_path / 'sync'))
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(repo))
    files = {'lib/album.dart': "// private code\nimport 'models.dart';\n",
             'lib/models.dart': 'class Photo {}', 'lib/windows.dart': 'class Window {}',
             'lib/view.dart': "import 'album.dart';", 'lib/flow.dart': 'class Flow {}'}
    commit(repo, files)
    plan = tmp_path / 'plan.json'
    plan.write_text(json.dumps(dict(tasks=[
        task('view', ['lib/view.dart']), task('album', ['lib/album.dart']),
        task('data', ['lib/models.dart']), task('win', ['lib/windows.dart']),
        task('flow', ['lib/flow.dart'], ['lib/models.dart'], ['album']),
        task('accept', needs=['view'])])), encoding='utf-8')
    return repo, plan


def save(repo, plan=None, **opts):
    return handoff(repo, 'save', 'job', plan=plan, done='private notes', next='review', **opts)


def run_cli(repo, capsys, action, *flags):
    main.main(['handoff', action, '--workspace', str(repo), '--task', 'job', *flags])
    return json.loads(capsys.readouterr().out)


def by_id(report):
    return {t['id']: t for t in report['tasks']}


def event_file(plan):
    return next(_storage_path((plan.parent / 'sync').resolve()).rglob('events.jsonl'))


def test_preview_is_read_only_and_reports_the_import_line(project, capsys):
    repo, plan = project
    original = plan.read_bytes()
    (repo / 'lib/album.dart').write_text('// uncommitted', encoding='utf-8')
    result = run_cli(repo, capsys, 'discover', '--plan', str(plan))
    assert result['dirty'] and result['head'] == git(repo, 'rev-parse', 'HEAD')
    row = by_id(result)['album']
    assert row['suggested_reads'] == ['lib/models.dart']
    assert row['suggested_needs'] == ['data']
    assert row['evidence'][0]['source'] == 'lib/album.dart'
    assert row['evidence'][0]['line'] == 2
    assert plan.read_bytes() == original and not (plan.parent / 'sync').exists()
    assert 'private code' not in str(result)
    with pytest.raises(ValueError):
        mcp._dispatch('agenttree_handoff', {'action':'discover','task':'job'})


def test_missing_reader_and_reverse_order_dependency_across_clients(project, capsys):
    repo, plan = project
    saved = save(repo, plan)
    assert saved['discovery']['suggested_reads'] == 2
    assert 'lib/' not in str(saved)
    raw = event_file(plan).read_text(encoding='utf-8')
    assert all(x not in raw for x in ('lib/', '.dart', 'private code', 'non-public description'))
    assert json.loads(raw)['packet']['version'] == 3
    save(repo, after=[saved['id']])
    commit(repo, {'lib/models.dart': 'class Picture {}'})
    result = run_cli(repo, capsys, 'resume')
    assert result['status'] == 'review' and result['impact']['unmapped_count'] == 0
    rows = by_id(result['impact'])
    assert {name:r['status'] for name,r in rows.items()} == {
        'album':'direct', 'data':'direct', 'view':'downstream', 'win':'unaffected',
        'flow':'direct', 'accept':'downstream'}
    assert rows['album']['import_matches'] == 1
    assert rows['view']['inferred_via'] == ['album'] and rows['accept']['via'] == ['view']
    assert not any(s in str(result) for s in ('lib/', '.dart', 'private notes', 'private code'))
    assert json.loads(mcp._dispatch('agenttree_handoff', {'action':'resume','task':'job'})) == result
    local = run_cli(repo, capsys, 'resume', '--inspect')
    assert 'lib/models.dart' in str(local['impact']) and 'lib/album.dart' in str(local['impact'])
    assert by_id(local['impact'])['data']['declared_matches'] == ['lib/models.dart']
    assert 'private code' not in str(local)
    with pytest.raises(ValueError):
        mcp._dispatch('agenttree_handoff', {'action':'resume','task':'job','inspect':True})


def test_declared_only_is_the_v2_baseline(project, capsys):
    repo, plan = project
    run_cli(repo, capsys, 'save', '--done','done','--next','next','--plan',str(plan),'--declared-only')
    event = event_file(plan)
    assert json.loads(event.read_text(encoding='utf-8'))['packet']['version'] == 2
    commit(repo, {'lib/models.dart': 'class Picture {}'})
    report = run_cli(repo, capsys, 'resume')['impact']
    assert by_id(report)['album']['status'] == 'unaffected' and 'discovery' not in report


@pytest.mark.parametrize('new_file', [False, True])
def test_import_added_or_deleted_at_only_one_endpoint(project, new_file):
    repo, plan = project
    if new_file:
        commit(repo, {'lib/models.dart':None})
    save(repo, plan)
    commit(repo, {'lib/models.dart':'class Picture {}' if new_file else None})
    result = handoff(repo,'resume','job')
    assert by_id(result['impact'])['album']['import_matches'] == 1
    assert by_id(result['impact'])['win']['status'] == 'unaffected'


def test_cyclic_imports_and_prefix_do_not_cross_sibling_packages(project):
    repo, plan = project
    commit(repo, {'pkg/x.py':'from . import y\n', 'pkg/y.py':'from . import x\n',
                  'alt/x.py':'from . import y\n', 'alt/y.py':'original\n'})
    plan.write_text(json.dumps(dict(tasks=[task('x',['x.py']), task('y',['y.py'])])))
    save(repo / 'pkg', plan)
    commit(repo, {'pkg/y.py':'from . import x\nv=1\n'})
    impact = handoff(repo,'resume','job')['impact']
    assert by_id(impact)['x']['import_matches'] == 1
    assert by_id(impact)['y']['matches'] == 1
    commit(repo, {'alt/y.py':'v=2\n'})
    assert handoff(repo,'resume','job')['impact']['unmapped_count'] == 1


def test_large_or_invalid_sources_never_clear_the_task(project):
    repo, plan = project
    commit(repo, {'lib/album.dart':'a' * (256*1024+1), 'lib/bad.py':'if broken syntax'})
    plan.write_text(json.dumps(dict(tasks=[
        task('album',['lib/album.dart']), task('broken',['lib/bad.py']),
        task('win',['lib/windows.dart']), task('ui',['lib/view.dart'], needs=['album'])])))
    initial = save(repo, plan)
    assert initial['discovery']['status'] == 'partial'
    commit(repo, {'lib/windows.dart':'// windows'})
    rows = by_id(handoff(repo,'resume','job')['impact'])
    assert rows['album']['status'] == rows['broken']['status'] == rows['ui']['status'] == 'unknown'
    assert rows['win']['status'] == 'direct'


def test_hidden_dirty_conflict_gates_still_precede_discovery(project, monkeypatch):
    repo, plan = project
    save(repo, plan)
    commit(repo, {'lib/models.dart':'// changed'})
    (repo/'other').write_text('unsaved')
    from app import handoff_git
    def forbidden(*args):
        pytest.fail('dirty or missing scope must not scan Git objects')
    monkeypatch.setattr(handoff_git, 'tree_blobs', forbidden)
    assert handoff(repo,'resume','job')['impact'] == {'status':'unavailable','reason':'target_dirty'}
    assert handoff(repo,'resume','no-such-task')['status'] == 'missing'


def test_untrusted_write_digest_rejected_even_with_recomputed_id(project):
    from app.project_check_registry import digest
    repo, plan = project
    save(repo, plan)
    file = event_file(plan)
    record = json.loads(file.read_text(encoding='utf-8'))
    record['packet']['graph'][0]['writes'] = ['f' * 64]
    record['run_id'] = digest(record['packet'])
    file.write_text(json.dumps(record), encoding='utf-8')
    file.parent.rename(file.parent.with_name(record['run_id']))
    with pytest.raises(ValueError, match='写入范围'):
        handoff(repo, 'resume', 'job')


def test_scan_failure_keeps_declared_hits_but_uncertain_others(project, monkeypatch):
    from app import handoff_git
    repo, plan = project
    save(repo, plan)
    commit(repo, {'lib/models.dart': 'class Picture {}'})
    def fail(*args):
        raise ValueError('snapshot_limit')
    monkeypatch.setattr(handoff_git, 'tree_blobs', fail)
    impact = handoff(repo, 'resume', 'job')['impact']
    assert by_id(impact)['flow']['status'] == 'direct'
    assert by_id(impact)['album']['status'] == 'unknown'
    assert impact['discovery']['before']['status'] == 'partial'


def test_directory_inputs_and_unowned_imports(project):
    repo, plan = project
    commit(repo, {'lib/sub/a.ts': "import {x} from '../util';", 'lib/util.ts':'export const x = 2'})
    plan.write_text(json.dumps(dict(tasks=[task('screen',['lib/sub']), task('win',['lib/windows.dart'])])))
    save(repo, plan)
    commit(repo, {'lib/util.ts': 'export const x = 3'})
    report = handoff(repo, 'resume', 'job')['impact']
    assert report['unmapped_count'] == 0
    assert by_id(report)['screen']['import_matches'] == 1
    assert by_id(report)['win']['status'] == 'unaffected'


def test_nearest_committed_tsconfig_and_unsupported_anchors(project):
    repo, plan = project
    commit(repo, {
        'web/src/pages/view.tsx': 'import { data } from "@/shared/data";',
        'web/src/shared/data.ts': 'export const data = 1',
        'web/tsconfig.json': json.dumps({'compilerOptions':{'baseUrl':'.','paths':{'@/*':['./src/*']}}}),
        'tsconfig.json': '{}', 'docs/guide.md': 'Read the guide.',
    })
    plan.write_text(json.dumps(dict(tasks=[
        task('screen',['web/src/pages']), task('guide',['docs']), task('helper',['web/src/shared'])])))
    result = handoff(repo, 'discover', 'job', plan=plan)
    assert by_id(result)['screen']['suggested_reads'] == ['web/src/shared/data.ts','web/tsconfig.json']
    assert by_id(result)['screen']['suggested_needs'] == ['helper']
    assert result['declared_only'] == ['guide']
    save(repo, plan)
    commit(repo, {'web/src/shared/data.ts':'export const data = 2'})
    report = handoff(repo,'resume','job')['impact']
    assert by_id(report)['screen']['import_matches'] == 1
    assert by_id(report)['guide']['status'] == 'unaffected'


def test_preview_scope_is_bounded_to_the_bound_subproject(project):
    repo, plan = project
    commit(repo, {'part/test.ts': "import '../outside';", 'outside.ts':'export {}'})
    plan.write_text(json.dumps(dict(tasks=[task('impl',['test.ts'])])))
    report = handoff(repo/'part','discover','job',plan=plan)
    assert report['status'] == 'partial' and 'outside' not in str(report)
    assert not by_id(report)['impl']['suggested_reads']
    with pytest.raises(ValueError, match='--plan'):
        save(repo, declared_only=True)


def test_unnamed_intermediate_files_explain_indirect_review(project):
    repo, plan = project
    commit(repo, {
        'lib/windows.dart': "import 'platform.dart';",
        'lib/platform.dart': "// adapter\nimport 'models.dart';\nimport 'helper.dart';",
        'lib/helper.dart': "import 'platform.dart';\nimport 'leaf.dart';",
        'lib/leaf.dart': "class Leaf {}",
    })
    save(repo, plan)
    commit(repo, {'lib/models.dart':'class Picture {}'})
    general = handoff(repo, 'resume', 'job')['impact']
    win = by_id(general)['win']
    assert win['status'] == 'downstream' and win['import_depth'] == 2
    assert '.dart' not in str(general)
    local = handoff(repo, 'resume', 'job', inspect=True)['impact']
    proof = by_id(local)['win']['import_chain']
    assert [(p['source'],p['line'],p['target']) for p in proof] == [
        ('lib/windows.dart',1,'lib/platform.dart'),('lib/platform.dart',2,'lib/models.dart')]
    commit(repo, {'lib/models.dart':'class Photo {}', 'lib/leaf.dart':'// changed'})
    report = handoff(repo, 'resume', 'job')['impact']
    assert report['unmapped_count'] == 0
    assert by_id(report)['win']['import_depth'] == 3
    assert by_id(report)['album']['status'] == 'unaffected'


def test_indirect_scan_limit_never_clears_a_reachable_task(project):
    repo, plan = project
    commit(repo, {'lib/windows.dart': "import 'platform.dart';",
                  'lib/platform.dart':'a' * (256*1024+1)})
    save(repo, plan)
    commit(repo, {'lib/models.dart':'class Picture {}'})
    report = handoff(repo,'resume','job')['impact']
    assert by_id(report)['win']['status'] == 'unknown'
    assert report['discovery']['before']['issues']['win'] == ['snapshot_limit']


def test_declared_reader_is_scanned_even_with_separate_outputs(project):
    repo, plan = project
    plan.write_text(json.dumps(dict(tasks=[
        task('reader', ['lib/windows.dart'], ['lib/album.dart']),
        task('provider', ['lib/models.dart'])])))
    save(repo, plan)
    commit(repo, {'lib/models.dart': 'class Changed {}'})
    row = by_id(handoff(repo,'resume','job')['impact'])['reader']
    assert row['status'] == 'direct' and row['import_matches'] == 1


def test_bound_subproject_cannot_be_read_or_extended_by_a_sibling(project):
    repo, plan = project
    commit(repo, {'one/x.py':'print(1)', 'two/x.py':'print(2)'})
    plan.write_text(json.dumps(dict(tasks=[task('worker', ['x.py'])])))
    saved = save(repo/'one', plan)
    other = handoff(repo/'two','resume','job', inspect=True)
    assert other['status'] == 'missing' and not other['heads'] and 'private notes' not in str(other)
    with pytest.raises(ValueError, match='子项目'):
        save(repo/'two', plan, after=[saved['id']])
    assert handoff(repo/'one','resume','job')['status'] == 'ready'
    assert handoff(repo,'resume','job')['status'] == 'ready'


@pytest.mark.parametrize('changed,first,later', [
    ('price', 'cart', 'invoice'), ('receipt', 'invoice', 'cart')])
def test_symbol_priority_in_one_module_without_leaking_names(project, changed, first, later):
    repo, plan = project
    source = 'def price(n):\n    return n * 2\n\ndef receipt(n):\n    return str(n)\n'
    commit(repo, {'billing.py': source, 'cart.py':'from billing import price as amount\n',
                  'invoice.py':'from billing import receipt\n', 'wild.py':'from billing import *\n'})
    plan.write_text(json.dumps(dict(tasks=[
        task('cart',['cart.py']), task('invoice',['invoice.py']), task('wild',['wild.py']),
        task('billing-core',['billing.py']), task('docs',['docs'])])))
    save(repo, plan)
    edit = source.replace('* 2','* 3') if changed == 'price' else source.replace('str(n)','str(n + 1)')
    commit(repo, {'billing.py': edit})
    result = handoff(repo,'resume','job')
    assert result['status'] == 'review' and 'notes' not in result
    report = result['impact']
    order = report['symbol_review']
    assert order['review_later'] == [later] and order['matched'] == [first]
    assert set(order['review_first']) == {first, 'wild', 'billing-core'}
    assert by_id(report)[later]['status'] == 'direct'
    assert not any(k in str(result) for k in ('.py', 'price', 'receipt', 'private notes'))
    assert result == json.loads(mcp._dispatch('agenttree_handoff', {'action':'resume','task':'job'}))
    local = by_id(handoff(repo,'resume','job',inspect=True)['impact'])
    assert local[first]['symbol_evidence'][0]['changed'] == [changed]
    assert local[first]['symbol_evidence'][0]['imported'] == [changed]


def test_symbol_priority_does_not_downgrade_a_second_reason(project):
    repo, plan = project
    code = 'def a():\n    return 1\n\ndef b():\n    return 2\n'
    commit(repo, {'lib.py':code, 'other.py':'from lib import b\n',
                  'wide.py':'import lib\n', 'direct.py':'from lib import a\n',
                  'config.txt':'old', 'explicit.py':'from lib import b\n'})
    plan.write_text(json.dumps(dict(tasks=[
        task('config',['config.txt']), task('explicit',['explicit.py'], needs=['config']),
        task('read',['other.py'], ['config.txt']), task('wide',['wide.py']), task('direct',['direct.py'])])))
    save(repo,plan)
    commit(repo, {'lib.py':code.replace('return 1','return 3'), 'config.txt':'new'})
    report = handoff(repo,'resume','job')['impact']
    assert not report['symbol_review']['review_later']
    assert report['symbol_review']['matched'] == ['direct']
    commit(repo, {'lib.py':code+'\nREGISTRY = {}\n'})
    assert 'symbol_review' not in handoff(repo,'resume','job')['impact']
