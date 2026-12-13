"""Offline handoff walkthrough. All Git writes stay inside a temporary directory."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.handoff import handoff


BILLING = """def price(quantity):
    return quantity * 20


def receipt(number):
    return str(number)
"""


def git(repo, *args):
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Demo',
                    '-c', 'user.email=demo@example.invalid', '-c', 'commit.gpgSign=false',
                    '-c', 'core.autocrlf=false', *args], check=True, timeout=20,
                   stdout=subprocess.DEVNULL)


def demo(base):
    # This is a standalone process. Never inherit a caller's repository or data location.
    for key in list(os.environ):
        if key.startswith('GIT_'):
            del os.environ[key]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                      GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0',
                      AGENTDIFF_HANDOFF_DIR=str(base/'send'))
    office, home = base/'office', base/'home'
    office.mkdir()
    git(office, 'init', '-qb', 'main')
    git(office, 'remote', 'add', 'origin', 'git@example.invalid:demo/store.git')
    (office/'billing.py').write_text(BILLING, encoding='utf-8')
    (office/'cart.py').write_text('from billing import price\namount = price(2)\n', encoding='utf-8')
    (office/'invoice.py').write_text('from billing import receipt\nref = receipt(3)\n', encoding='utf-8')
    git(office, 'add', '.')
    git(office, 'commit', '-qm', 'initial')
    shutil.copytree(office, home)
    plan = base/'plan.json'
    plan.write_text(json.dumps({'tasks': [
        dict(id=name, task=name, needs=[], contract={'write_paths':[name+'.py']})
        for name in ('cart', 'invoice')]}), encoding='utf-8')
    handoff(office, 'save', 'checkout', plan=plan, done='Checkout implemented', next='Verify totals')
    shutil.copytree(base/'send', base/'receive')
    os.environ['AGENTDIFF_HANDOFF_DIR'] = str(base/'receive')
    git(home, 'remote', 'set-url', 'origin', 'https://example.invalid/another/store.git')
    other = handoff(home, 'resume', 'checkout')
    git(home, 'remote', 'set-url', 'origin', 'https://example.invalid/demo/store.git')
    same = handoff(home, 'resume', 'checkout')
    result = dict(other_project=other['status'], same_commit=same['status'], edits={})
    # Each snapshot differs from the saved commit in exactly one function.
    for name, new in [('price', BILLING.replace('* 20', '* 18')),
                      ('receipt', BILLING.replace('str(number)', "'R-' + str(number)"))]:
        (home/'billing.py').write_text(new, encoding='utf-8')
        git(home, 'commit', '-qam', name)
        current = handoff(home, 'resume', 'checkout')
        if current['status'] != 'review' or 'notes' in current:
            raise RuntimeError('Expected a review with no inherited notes')
        result['edits'][name] = current['impact']['symbol_review']
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='at-') as directory:
        result = demo(Path(directory))
    if args.json:
        print(json.dumps(result))
    else:
        print('Same commit    ', result['same_commit'])
        print('Other project  ', result['other_project'])
        print('\nChanged function      Review first    Review later')
        for name, review in result['edits'].items():
            print(f'billing.{name+"()":<14}{review["review_first"][0]:<16}{review["review_later"][0]}')
