"""Packaging, CLI, and pure-stdio MCP contract tests for AgentDiff Core."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import __version__
from app import main as main_mod
from app import mcp, paths

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_pyproject() -> dict:
    try:
        import tomllib
    except ImportError:
        pytest.skip("tomllib requires Python 3.11+")
    with open(os.path.join(REPO, "pyproject.toml"), "rb") as fh:
        return tomllib.load(fh)


def test_version_sane():
    parts = __version__.split(".")
    assert len(parts) == 3 and all(p.isdigit() for p in parts)


def test_pyproject_contract():
    pp = _load_pyproject()
    assert pp["project"]["name"] == "agentdiff"
    assert pp["project"]["dependencies"] == []
    assert pp["project"]["requires-python"] == ">=3.10"
    assert pp["project"]["scripts"]["agentdiff"] == "app.main:main"
    assert pp["project"]["scripts"]["agent-tree"] == "app.main:main"
    assert pp["tool"]["hatch"]["version"]["path"] == "app/__init__.py"
    assert pp["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["app"]


def test_first_existing_prefers_existing(tmp_path):
    missing = str(tmp_path / "nope")
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    assert paths.first_existing(missing, str(real_dir), missing) == str(real_dir)


def test_first_existing_falls_back_to_last():
    assert paths.first_existing("/nonexistent/a", "/nonexistent/b") == "/nonexistent/b"


def test_repo_root_detected_in_source_tree():
    root = paths.repo_root()
    assert root is not None
    assert os.path.samefile(root, REPO)


def test_user_home_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_TREE_HOME", str(tmp_path))
    assert paths.user_home() == str(tmp_path)


def test_user_home_appdata(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENT_TREE_HOME", raising=False)
    monkeypatch.delenv("AGENTDIFF_HOME", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert paths.user_home() == os.path.join(str(tmp_path), "agentdiff")


def test_user_home_posix_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("AGENT_TREE_HOME", raising=False)
    monkeypatch.delenv("AGENTDIFF_HOME", raising=False)
    monkeypatch.delenv("APPDATA", raising=False)
    assert paths.user_home() == os.path.expanduser("~/.agentdiff")


def test_cli_subcommands_are_core_only():
    choices = set(main_mod.build_parser()._subparsers._group_actions[0].choices)  # noqa: SLF001
    assert choices == {"check", "verify", "continue", "team", "handoff", "mcp"}


def test_cli_requires_subcommand():
    with pytest.raises(SystemExit) as e:
        main_mod.main([])
    assert e.value.code == 2


def test_cli_version_flag(capsys):
    with pytest.raises(SystemExit) as e:
        main_mod.main(["--version"])
    assert e.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_mcp_is_pure_local_stdio_with_core_tools_only():
    src = open(os.path.join(REPO, "app", "mcp.py"), encoding="utf-8").read()
    for forbidden in ("fastapi", "uvicorn", "18096", "urllib.request", "subprocess", "wmic"):
        assert forbidden not in src
    names = {tool["name"] for tool in mcp.TOOLS}
    assert names == {"agentdiff_check", "agentdiff_continue", "agentdiff_team", "agentdiff_handoff"}


def test_root_mcp_server_is_thin_shell():
    src = open(os.path.join(REPO, "mcp_server.py"), encoding="utf-8").read()
    assert "from app.mcp import main" in src
    assert "def tool_" not in src
