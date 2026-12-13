"""Plan projection and evidence for decisions, without a Git checkout."""
import json
from pathlib import Path

import pytest


SAMPLE = Path(__file__).parents[1] / 'docs/examples/gearlab-impact.json'
SCOPE = 'a' * 64


def node(name, *parents, paths=None):
    return {'id': name, 'task': 'not shared', 'needs': list(parents),
            'contract': {'write_paths': [] if paths is None else paths}}


def test_gearlab_projects_only_dependencies_and_salted_paths():
    from app.handoff_impact import analyze, project_tasks
    plan = json.loads(SAMPLE.read_text(encoding='utf-8'))
    graph = project_tasks(plan, SCOPE)
    assert 'flutter_app' not in str(graph) and '核对' not in str(graph)
    assert graph != project_tasks(plan, 'b' * 64)
    report = analyze(graph, SCOPE, ['flutter_app/lib/platform/android_app_platform.dart'])
    assert {t['id']: t['status'] for t in report['tasks']} == {
        'album': 'direct', 'windows': 'unaffected', 'resume': 'downstream', 'ui': 'downstream'}
    assert report['tasks'][2]['via'] == ['album'] and report['tasks'][3]['via'] == ['resume']
    assert report['unmapped_count'] == 0 and report['tasks'][0]['matches'] == 1
    assert 'flutter_app' not in str(report)


@pytest.mark.parametrize(('shared', 'readers'), [
    ('domain/models.dart', {'album', 'resume', 'ui'}),
    ('platform/app_platform.dart', {'album', 'windows', 'resume'}),
])
def test_gearlab_shared_inputs_cover_each_direct_reader(shared, readers):
    from app.handoff_impact import analyze, project_tasks
    plan = json.loads(SAMPLE.read_text(encoding='utf-8'))
    report = analyze(project_tasks(plan, SCOPE), SCOPE, ['flutter_app/lib/' + shared])
    assert {t['id'] for t in report['tasks'] if t['status'] == 'direct'} == readers


def test_read_paths_directory_boundaries_and_diamond():
    from app.handoff_impact import analyze, project_tasks
    one = node('a')
    one['contract']['read_paths'] = ['Src\\app']
    tasks = [one, node('b', paths=['src/apple']), node('c', 'a', paths=['c']),
             node('d', 'a', 'c', paths=['d'])]
    graph = project_tasks({'tasks': tasks}, SCOPE)
    report = analyze(graph, SCOPE, ['src/app/main.py', 'src/app/lib/io.py'])
    assert [t['status'] for t in report['tasks']] == ['direct', 'unaffected', 'downstream', 'downstream']
    assert report['tasks'][0]['matches'] == 2
    assert report['tasks'][3]['via'] == ['a', 'c']


def test_unknown_scope_and_reused_without_graph_are_not_called_unaffected():
    from app.handoff_impact import analyze, project_tasks
    tasks = [node('a', paths=['a.py']), {'id': 'b', 'task': 'legacy'}, node('c', 'b', paths=['c.py'])]
    graph = project_tasks({'tasks': tasks, 'reused_tasks': [{'task_id': 'legacy', 'files': {'d': 'old'}}]}, SCOPE)
    rows = analyze(graph, SCOPE, ['a.py'])['tasks']
    assert [r['status'] for r in rows] == ['direct', 'unknown', 'unknown', 'unknown']
    assert rows[2]['via'] == ['b']
    assert rows[3]['id'] == 'legacy'


def test_unmapped_change_does_not_release_other_tasks():
    from app.handoff_impact import analyze, project_tasks
    graph = project_tasks({'tasks': [node('one', paths=['one']), node('two', paths=['two'])]}, SCOPE)
    report = analyze(graph, SCOPE, ['one/a', 'outside/a'])
    assert report['unmapped_count'] == 1
    assert [r['status'] for r in report['tasks']] == ['direct', 'unknown']


def test_literal_brackets_are_legal_in_project_contracts():
    from app.handoff_impact import analyze, project_tasks
    filename = 'app/[slug]/page.tsx'
    graph = project_tasks({'tasks': [node('route', paths=[filename])]}, SCOPE)
    assert analyze(graph, SCOPE, [filename])['tasks'][0]['status'] == 'direct'
    assert analyze(graph, SCOPE, ['app/s/page.tsx'])['unmapped_count'] == 1


def test_no_change_plan_preserves_prior_ids_without_inventing_coverage():
    from app.handoff_impact import analyze, project_tasks
    plan = {'mode': 'no_change', 'tasks': [], 'reused_tasks': [{'task_id': 'from_base'}]}
    graph = project_tasks(plan, SCOPE)
    assert analyze(graph, SCOPE, [])['tasks'] == [
        {'id': 'from_base', 'status': 'unknown', 'reason': 'scope_missing'}]


@pytest.mark.parametrize('raw', [
    {'tasks': []}, {'tasks': [node('a', 'b')]}, {'tasks': [node('a'), node('a')]},
    {'tasks': [node('a', paths=['../out'])]}, {'tasks': [node('a', paths=['/private'])]},
    {'tasks': [node('a', paths='source')]}, {'tasks': [node('a', paths=['src/*.py'])]},
    {'tasks': [node('a', paths=['test'])], 'reused_tasks': [{'task_id': 'a'}]},
    {'tasks': [node('a', paths=['test'])], 'reused_tasks': 'invalid'},
    {'tasks': [node('sk-' + 'x' * 23)]},
])
def test_reject_unusable_or_sensitive_plan(raw):
    from app.handoff_impact import project_tasks
    with pytest.raises(ValueError):
        project_tasks(raw, SCOPE)


def test_reject_untrusted_graph_even_with_valid_digest():
    from app.handoff_impact import validate_graph
    for graph in ([], [{'id': 'a', 'paths': ['private-path'], 'needs': []}],
                  [{'id': 'b', 'needs': ['absent'], 'paths': []}],
                  [{'id': 'a', 'needs': [], 'paths': [], 'task': 'do not return me'}]):
        with pytest.raises(ValueError):
            validate_graph(graph)
