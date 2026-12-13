"""Exercise the same reproducible checkout-to-checkout example as the README."""
import json
from pathlib import Path
import subprocess
import sys


def test_two_agents_and_two_functions(tmp_path):
    script = Path(__file__).resolve().parents[1] / 'examples' / 'handoff_demo.py'
    report = json.loads(subprocess.check_output(
        [sys.executable, '-B', '-X', 'utf8', str(script), '--json'], cwd=tmp_path, encoding='utf-8'))
    assert report['same_commit'] == 'ready'
    assert report['other_project'] == 'missing'
    assert report['edits']['price'] == {'matched':['cart'], 'review_first':['cart'], 'review_later':['invoice']}
    assert report['edits']['receipt'] == {'matched':['invoice'], 'review_first':['invoice'], 'review_later':['cart']}
    assert not list(tmp_path.iterdir())
