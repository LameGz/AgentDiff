"""Workspace forwarding tests: router CLI cwd, execution test_cmd cwd, Runner retention."""
from __future__ import annotations

import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import execution, run_control
from app.orchestrator import Runner
from app.router import Router, Provider


def _realpath(p):
    return os.path.realpath(str(p))


def test_router_call_cli_uses_workspace_cwd(tmp_path):
    script = tmp_path / "printcwd.py"
    script.write_text("import os, sys; print(os.getcwd()); sys.exit(0)", encoding="utf-8")
    provider = Provider(
        name="cli", base_url="", api_key="", model="", kind="cli",
        cmd=f"{sys.executable.replace(chr(92), chr(47))} {script.as_posix()}", timeout=30,
    )
    router = Router({})
    out = router.call(provider, "system", "user", workspace=str(tmp_path))
    assert _realpath(out.strip()) == _realpath(tmp_path)


def test_router_call_cli_cwd_kwarg_alias(tmp_path):
    script = tmp_path / "printcwd.py"
    script.write_text("import os, sys; print(os.getcwd()); sys.exit(0)", encoding="utf-8")
    provider = Provider(
        name="cli", base_url="", api_key="", model="", kind="cli",
        cmd=f"{sys.executable.replace(chr(92), chr(47))} {script.as_posix()}", timeout=30,
    )
    router = Router({})
    out = router._call_cli(provider, "system", "user", cwd=str(tmp_path))
    assert _realpath(out.strip()) == _realpath(tmp_path)


def test_router_call_cli_no_workspace_keeps_default(tmp_path):
    script = tmp_path / "printcwd.py"
    script.write_text("import os, sys; print(os.getcwd()); sys.exit(0)", encoding="utf-8")
    provider = Provider(
        name="cli", base_url="", api_key="", model="", kind="cli",
        cmd=f"{sys.executable.replace(chr(92), chr(47))} {script.as_posix()}", timeout=30,
    )
    router = Router({})
    out = router.call(provider, "system", "user")
    assert out.strip()  # runs (inheriting process cwd)


def test_execution_run_step_uses_step_workspace(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import os; open(os.path.join(os.getcwd(), 'cwd.txt'), 'w').write(os.getcwd())",
        encoding="utf-8",
    )

    class P:
        name = "p"
        tier = "mid"

    step = {
        "id": "s",
        "workspace": str(workspace),
        "test_cmd": f"{sys.executable.replace(chr(92), chr(47))} {probe.as_posix()}",
        "test_timeout": 30,
        "test_retries": 0,
    }

    def call(feedback):
        return "ok", P(), "mid"

    def persist(text, provider, tier):
        pass

    events = []

    def emit(typ, **fields):
        events.append((typ, fields))

    def check():
        pass

    execution.run_step(step, "ctx", call, persist, emit, check)
    assert (workspace / "cwd.txt").exists()
    assert _realpath((workspace / "cwd.txt").read_text(encoding="utf-8")) == _realpath(workspace)


def test_runner_start_flow_retains_workspace(tmp_path):
    import yaml

    def write_tpl(path, name, tpl):
        tdir = path / "templates"
        tdir.mkdir(exist_ok=True)
        (tdir / f"{name}.yaml").write_text(
            yaml.safe_dump(tpl, allow_unicode=True), encoding="utf-8"
        )
        return str(tdir)

    class FakeProvider:
        def __init__(self, name, tier="mid", kind="api"):
            self.name, self.tier, self.kind = name, tier, kind
            self.usable = True
            self.model = name
            self.allow_risky = False

    class FakeRouter:
        def __init__(self, script):
            self.script = script
            self.calls = []

        def pick(self, requested=None, role="worker", tier=None):
            return FakeProvider(requested or f"fake-{role}-{tier or 'mid'}", tier or "mid")

        def candidates(self, role="worker", tier=None):
            return [self.pick(None, role, tier)]

        def call(self, provider, system, user, on_event=None):
            self.calls.append({"provider": provider.name})
            return self.script(system, user, provider)

    base = str(tmp_path / "base")
    os.makedirs(base, exist_ok=True)
    ws = tmp_path / "projectws"
    ws.mkdir()
    tdir = write_tpl(tmp_path, "t", {"name": "t", "title": "t", "steps": []})
    steps = [{"id": "build", "kind": "prompt", "role": "worker",
              "system": "x", "task": "y"}]
    router = FakeRouter(lambda system, user, provider: "ok")
    runner = Runner(base, router, tdir)
    run_id = runner.start_flow(steps, "req", workspace=str(ws))

    # wait for completion
    path = os.path.join(base, "runs", run_id, "state.json")
    for _ in range(200):
        try:
            with open(path, encoding="utf-8") as fh:
                st = __import__("json").load(fh)
            if st.get("status") in ("completed", "failed"):
                break
        except Exception:
            pass
        time.sleep(0.05)
    with open(path, encoding="utf-8") as fh:
        st = __import__("json").load(fh)
    assert st.get("status") == "completed"
    assert _realpath(st.get("workspace")) == _realpath(ws)
    for s in st.get("steps", []):
        assert _realpath(s.get("workspace")) == _realpath(ws)
