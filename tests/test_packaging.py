"""打包接入链路的单元测试(uvx 一行命令的护航)。

覆盖: 版本单源 / 资源多级回退(paths) / 数据目录策略 / pyproject 打包契约 /
CLI 子命令注册。全部零网络、零副作用(不真起服务、不真装包)。
"""
from __future__ import annotations

import os
import sys
import tomllib

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import __version__
from app import main as main_mod
from app import paths

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── 版本单源 ──────────────────────────────────────────────
def test_version_sane():
    parts = __version__.split(".")
    assert len(parts) == 3 and all(p.isdigit() for p in parts)


def test_server_uses_single_version():
    """server.py 的 FastAPI 版本必须来自 __version__(三处版本号漂移的回归闸)。"""
    from app.server import app as fastapi_app
    assert fastapi_app.version == __version__


def test_pyproject_reads_same_version():
    with open(os.path.join(REPO, "pyproject.toml"), "rb") as fh:
        pp = tomllib.load(fh)
    assert pp["tool"]["hatch"]["version"]["path"] == "app/__init__.py"


# ── paths 多级回退 ────────────────────────────────────────
def test_first_existing_prefers_existing(tmp_path):
    missing = str(tmp_path / "nope")
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    assert paths.first_existing(missing, str(real_dir), missing) == str(real_dir)


def test_first_existing_falls_back_to_last():
    assert paths.first_existing("/nonexistent/a", "/nonexistent/b") == "/nonexistent/b"


def test_repo_root_detected_in_source_tree():
    """测试跑在源码树里: app/ 上级有 run.py/pyproject.toml, 必须识别为源码模式。"""
    root = paths.repo_root()
    assert root is not None
    assert os.path.samefile(root, REPO)


def test_default_paths_point_to_real_resources():
    """源码态: 内置模板/配置必须落在仓库的真实位置。"""
    assert os.path.samefile(paths.DEFAULT_TEMPLATES, os.path.join(REPO, "templates"))
    assert os.path.samefile(paths.DEFAULT_CONFIG, os.path.join(REPO, "config.yaml"))
    assert os.path.isdir(paths.DEFAULT_TEMPLATES)
    assert os.path.isfile(paths.DEFAULT_CONFIG)


def test_user_home_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_TREE_HOME", str(tmp_path))
    assert paths.user_home() == str(tmp_path)


def test_user_home_appdata(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENT_TREE_HOME", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert paths.user_home() == os.path.join(str(tmp_path), "agentdiff")


def test_user_home_posix_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("AGENT_TREE_HOME", raising=False)
    monkeypatch.delenv("APPDATA", raising=False)
    assert paths.user_home() == os.path.expanduser("~/.agentdiff")


def test_workflow_dir_writable_location():
    """用户工作流文件夹必须指向可写位置(源码=repo, 安装=用户目录), 不能是 site-packages。"""
    wf = paths.DEFAULT_WORKFLOWS
    assert "site-packages" not in wf


# ── pyproject 打包契约(防止 force-include/entry point 被误删) ──
@pytest.fixture(scope="module")
def pyproject():
    with open(os.path.join(REPO, "pyproject.toml"), "rb") as fh:
        return tomllib.load(fh)


def test_entry_point_registered(pyproject):
    scripts = pyproject["project"]["scripts"]
    assert scripts["agent-tree"] == "app.main:main"


def test_force_include_covers_resources(pyproject):
    fi = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert fi["templates"] == "app/templates"
    assert fi["workflows"] == "app/workflows"
    assert fi["config.yaml"] == "app/config.default.yaml"
    assert pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["app"]


def test_deps_match_requirements(pyproject):
    """pyproject 依赖必须覆盖 requirements.txt 的每一项(两条依赖清单不漂移)。"""
    deps = pyproject["project"]["dependencies"]
    norm = {d.split(">=")[0].split("<")[0].lower().replace("_", "-") for d in deps}
    with open(os.path.join(REPO, "requirements.txt"), encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                req = line.split(">=")[0].split("<")[0].lower().replace("_", "-")
                assert req in norm, f"requirements.txt 的 {req} 不在 pyproject dependencies"


# ── CLI 子命令注册 ────────────────────────────────────────
def test_cli_subcommands_registered():
    choices = set(main_mod.build_parser()._subparsers._group_actions[0].choices)  # noqa: SLF001
    assert {"serve", "mcp", "open", "status"} <= choices


def test_cli_requires_subcommand(capsys):
    with pytest.raises(SystemExit) as e:
        main_mod.main([])
    assert e.value.code == 2  # argparse: 缺必选子命令


def test_cli_serve_flags():
    a = main_mod.build_parser().parse_args(["serve", "--no-browser", "--port", "9000"])
    assert a.cmd == "serve" and a.no_browser and a.port == 9000
    b = main_mod.build_parser().parse_args(["serve"])
    assert not b.no_browser and b.port == main_mod.DEFAULT_PORT


def test_cli_version_flag(capsys):
    with pytest.raises(SystemExit) as e:
        main_mod.main(["--version"])
    assert e.value.code == 0
    assert __version__ in capsys.readouterr().out


# ── MCP 壳结构(spawn 命令契约, 不真起进程) ──────────────────
def test_mcp_module_contract():
    """MCP 壳必须仍是纯 stdio 薄壳: 源码不 import fastapi(轻依赖, 当壳跑得快),
    spawn 目标是 `-m app.main serve`(安装态可用)。"""
    from app import mcp
    src = open(os.path.join(REPO, "app", "mcp.py"), encoding="utf-8").read()
    head = src.split("def _log")[0]  # import 区
    assert "fastapi" not in head and "uvicorn" not in head
    assert '"-m", "app.main", "serve"' in src.replace("'", '"')
    names = {tool['name'] for tool in mcp.TOOLS}
    assert {'agentdiff_start', 'agentdiff_run', 'agentdiff_events', 'agentdiff_memory', 'agentdiff_prd', 'agentdiff_dream', 'agentdiff_free_channels'} <= names
    assert len(names) == len(mcp.TOOLS)


def test_root_mcp_server_is_thin_shell():
    """根 mcp_server.py 只能是薄壳(旧注册兼容), 不得再有实现逻辑。"""
    src = open(os.path.join(REPO, "mcp_server.py"), encoding="utf-8").read()
    assert "from app.mcp import main" in src
    assert "def tool_" not in src
