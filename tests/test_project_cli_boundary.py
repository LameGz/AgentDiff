"""The generic native executor requires an explicit, existing project cwd."""
import os
import sys

import pytest

from app.router import Provider, Router


def cli(script):
    return Provider(name='cli',base_url='',api_key='',model='local',kind='cli',
                    cmd=f'"{sys.executable}" "{script}"')


def test_cli_receives_explicit_workspace_marker(tmp_path):
    script=tmp_path/'verify_workspace.py'
    script.write_text("import os; assert os.path.normcase(os.path.realpath(os.environ['AGENT_TREE_EXECUTION_WORKSPACE'])) == os.path.normcase(os.path.realpath(os.getcwd())); print('verified')",encoding='utf-8')
    assert Router({}).call(cli(script),'execute','local task',workspace=str(tmp_path))=='verified'


def test_configured_empty_workspace_is_rejected(tmp_path):
    script=tmp_path/'noop.py'
    script.write_text("print('done')",encoding='utf-8')
    with pytest.raises(ValueError):
        Router({}).call(cli(script),'execute','local task',workspace='')
