"""Run the five-person example from a directory unrelated to the checkout."""
import json
from pathlib import Path
import subprocess
import sys


SCRIPT = Path(__file__).resolve().parents[1] / 'examples' / 'team_demo.py'


def rows(report):
    return {task['id']: task for task in report['tasks']}


def test_five_people_without_a_shared_client(tmp_path, monkeypatch):
    # A user might invoke the example from a Git hook. Ignore inherited repository paths.
    monkeypatch.setenv('GIT_DIR', str(tmp_path / 'other-repository'))
    monkeypatch.setenv('GIT_WORK_TREE', str(tmp_path / 'other-work-tree'))
    output = tmp_path / '五人协作.html'
    steps = json.loads(subprocess.check_output(
        [sys.executable, '-B', '-X', 'utf8', str(SCRIPT), '--json', '--html', str(output)],
        cwd=tmp_path, encoding='utf-8', timeout=120))

    local = steps['local']
    assert not any(step['dirty'] for step in steps.values())
    assert local['mode'] == 'local'
    assert {t['owner'] for t in local['tasks']} == {'林岚', '陈默', '许宁', '周航', '叶青'}
    assert any(d['key'] == 'receipt' and d['unresolved'] for d in local['disagreements'])
    assert set(local['ready']) == {'windows', 'preview'}

    aligned = steps['aligned']
    assert aligned['mode'] == 'shared'
    assert aligned['decisions'] == {'receipt': 'hold'}
    assert not any(d['unresolved'] for d in aligned['disagreements'])
    assert rows(aligned)['resume']['heads'] == ['resume-hold']
    assert rows(aligned)['resume']['assumptions'] == {'receipt': 'hold'}
    assert 'album' in aligned['ready']
    assert 'resume' not in steps['submitted']['ready']
    submitted = rows(steps['submitted'])['album']
    assert submitted['status'] == 'submitted'

    accepted = steps['accepted']
    assert rows(accepted)['album']['status'] == 'accepted'
    signoff, = rows(accepted)['album']['tips']
    assert signoff['after'] == submitted['heads']
    assert signoff['by'] != submitted['tips'][0]['by']
    assert signoff['at'] == submitted['tips'][0]['at']
    assert set(accepted['ready']) == {'resume', 'windows', 'preview'}
    assert rows(accepted)['ui']['waiting_for'] == ['resume']

    changed = rows(steps['changed'])
    assert changed['album']['status'] == 'review'
    assert changed['album']['impact'] == 'direct'
    assert changed['album']['changed_paths'] == ['src/album.py']
    assert changed['album']['heads'] == [signoff['id']]
    assert changed['resume']['status'] == changed['ui']['status'] == 'review'
    assert changed['resume']['impact'] == changed['ui']['impact'] == 'downstream'
    assert set(steps['changed']['ready']) == {'windows', 'preview'}
    html = output.read_text(encoding='utf-8')
    assert all(step['head'] in html for step in steps.values())
    for title in ('发现分歧', '确认约定', '提交证据', '独立验收', '变更复核'):
        assert title in html
    assert 'resume=retry' in html and 'receipt=hold' in html
    assert '林岚' in html and '已验收 → 待复核' in html and '等上游 → 可开工' in html
    assert '三个断言全部通过' in html and 'pending' in html
    assert html.count('<article') == 25
    assert all(task['owner'] in html for task in changed.values())
    assert list(tmp_path.iterdir()) == [output]
