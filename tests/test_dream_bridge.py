import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import events


REQUIRED = {
    "weights.yaml": "tag_weights: {selected: 1, rejected: 1, hesitated: 1, discarded: 1, unknown: 1}\nhistory_sample: 1\nhistory_window_days: 1\ncoverage_boost_factor: 1\ncoverage_boost_days: 1\n",
    "rhythm.yaml": "collectors:\n  drop:\n    - name: upstream\n      path: data/drop\n  read_disk:\n    - name: must-not-be-used\n      path_glob: C:/private/**/*.md\n",
    "privacy.yaml": "exclude_globs: ['**/.env*']\nredact_patterns: []\njournal_local_only: true\nretention_days: 1\norigin_switches: {}\nmode: open\n",
    "engine.yaml": "base_url: https://example.invalid\nmodel: test\napi_key_env: DREAM_LLM_API_KEY\nconcurrency: 1\nrequest_timeout_s: 1\nrefusal_retry: 0\n",
}


class FakeCompleted:
    returncode = 0
    stdout = "ok\n"
    stderr = ""


def source_tree(tmp_path, monkeypatch):
    home = tmp_path / "dream-source"
    config = home / "config"
    config.mkdir(parents=True)
    (home / "dreamlayer").mkdir()
    (home / "dreamlayer" / "__init__.py").write_text("__version__ = 'test'\n", encoding="utf-8")
    (home / "dreamlayer" / "__main__.py").write_text("# fake source marker\n", encoding="utf-8")
    for name, text in REQUIRED.items():
        (config / name).write_text(text, encoding="utf-8")
    monkeypatch.setenv("AGENT_TREE_DREAM_HOME", str(home))
    monkeypatch.setenv("AGENT_TREE_DREAM_PYTHON", os.environ.get("PYTHON", "python"))
    return home


def run_fixture(tmp_path):
    run = tmp_path / "runs" / "demo"
    run.mkdir(parents=True)
    (run / "events.jsonl").touch()
    return run


def client_for(tmp_path):
    from app.dream_bridge import make_router

    app = FastAPI()
    app.include_router(make_router(str(tmp_path)))
    return TestClient(app)


def test_status_reports_missing_dependency_without_secret(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENT_TREE_DREAM_HOME", raising=False)
    monkeypatch.setenv("DREAM_LLM_API_KEY", "do-not-leak")
    response = client_for(tmp_path).get("/api/dream/status")
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["real_ready"] is False
    assert "do-not-leak" not in response.text
    assert body["reason"]


def test_rem_copies_isolated_config_and_deduplicates_successful_fragments(monkeypatch, tmp_path):
    source_tree(tmp_path, monkeypatch)
    run_fixture(tmp_path)
    events.emit(str(tmp_path), "demo", "step.failed", step="build", error="compiler failed")
    events.emit(str(tmp_path), "demo", "step.rework", step="build", review="fix it")
    events.emit(str(tmp_path), "demo", "prd.audited", item_id="R1", status="needs_review", reason="proof missing")
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return FakeCompleted()

    monkeypatch.setattr(subprocess, "run", fake_run)
    client = client_for(tmp_path)
    first = client.post("/api/dream/demo/rem", json={})
    second = client.post("/api/dream/demo/rem", json={})
    assert first.status_code == second.status_code == 200
    assert first.json()["submitted"] == 3
    assert second.json()["submitted"] == 0
    assert first.json()["skipped"] == 0
    assert second.json()["skipped"] == 3
    cli_calls = [(argv, kwargs) for argv, kwargs in calls if "-m" in argv]
    assert len(cli_calls) == 3
    for argv, kwargs in cli_calls:
        assert Path(argv[0]).is_file()
        assert argv[1:4] == ["-m", "dreamlayer", "drop"]
        assert argv[4] not in {"compiler failed", "fix it", "proof missing"} or len(argv[4]) <= 800
        assert "--tag" in argv and argv[argv.index("--tag") + 1] in {"rejected", "discarded", "hesitated"}
        assert argv[argv.index("--origin") + 1] == "agentdiff"
        assert Path(argv[argv.index("--data-dir") + 1]) == tmp_path / "integrations" / "dream" / "data"
        assert kwargs["cwd"] == str(Path(os.environ["AGENT_TREE_DREAM_HOME"]))
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"
        assert kwargs["shell"] is False
        assert kwargs["env"]["PYTHONUTF8"] == "1"
        assert kwargs["env"]["PYTHONIOENCODING"] == "utf-8"
    rhythm = tmp_path / "integrations" / "dream" / "config" / "rhythm.yaml"
    text = rhythm.read_text(encoding="utf-8")
    assert "must-not-be-used" not in text
    assert str(tmp_path / "integrations" / "dream" / "data" / "drop") in text
    assert not list((tmp_path / "integrations" / "dream" / "data").glob("**/private"))


def test_rem_accepts_bounded_explicit_fragments_and_rejects_other_tags(monkeypatch, tmp_path):
    source_tree(tmp_path, monkeypatch)
    run_fixture(tmp_path)
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **kwargs: calls.append(argv) or FakeCompleted())
    client = client_for(tmp_path)
    response = client.post("/api/dream/demo/rem", json={"fragments": [{"text": "manual", "tag": "hesitated"}]})
    assert response.status_code == 200
    assert response.json()["submitted"] == 1
    cli_call = next(argv for argv in calls if "-m" in argv)
    assert cli_call[4] == "manual"
    bad = client.post("/api/dream/demo/rem", json={"fragments": [{"text": "secret", "tag": "selected"}]})
    assert bad.status_code == 400
    assert bad.json()["detail"]["code"] == "invalid_request"


def test_run_fake_and_real_have_explicit_modes_and_capped_output(monkeypatch, tmp_path):
    source_tree(tmp_path, monkeypatch)
    run_fixture(tmp_path)
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        result = FakeCompleted()
        result.stdout = "x" * 20000
        return result

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.delenv("DREAM_LLM_API_KEY", raising=False)
    client = client_for(tmp_path)
    fake = client.post("/api/dream/demo/run", json={"fake": True})
    assert fake.status_code == 200
    assert fake.json()["mode"] == "fake"
    assert fake.json()["truncated"] is True
    cli_call = next(argv for argv, _ in calls if "-m" in argv)
    assert "--fake" in cli_call
    real = client.post("/api/dream/demo/run", json={"fake": False})
    assert real.status_code == 409
    assert real.json()["detail"]["code"] == "not_ready"


def test_morning_and_confirm_require_explicit_valid_actions(monkeypatch, tmp_path):
    source_tree(tmp_path, monkeypatch)
    run_fixture(tmp_path)
    data = tmp_path / "integrations" / "dream" / "data" / "morning"
    data.mkdir(parents=True)
    (data / "2026-10-11.md").write_text("morning report", encoding="utf-8")
    (data.parent / "dreams").mkdir(parents=True)
    (data.parent / "dreams" / "2026-10-11.jsonl").write_text(json.dumps({"dream_id": "2026-10-11-01"}) + "\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **kwargs: calls.append(argv) or FakeCompleted())
    client = client_for(tmp_path)
    morning = client.get("/api/dream/demo/morning", params={"date": "2026-10-11"})
    assert morning.status_code == 200
    assert morning.json()["content"] == "morning report"
    assert calls == []
    invalid_date = client.get("/api/dream/demo/morning", params={"date": "../events.jsonl"})
    assert invalid_date.status_code == 400
    confirm = client.post("/api/dream/demo/confirm", json={"dream_id": "2026-10-11-01", "verdict": "recall"})
    assert confirm.status_code == 200
    assert calls[-1][1:4] == ["-m", "dreamlayer", "confirm"]
    assert calls[-1][-2:] == ["--data-dir", str(tmp_path / "integrations" / "dream" / "data")]


def test_unknown_or_traversal_run_is_rejected(monkeypatch, tmp_path):
    source_tree(tmp_path, monkeypatch)
    client = client_for(tmp_path)
    assert client.post("/api/dream/nope/run", json={"fake": True}).status_code == 404
    assert client.post("/api/dream/../escape/run", json={"fake": True}).status_code in {404, 400}


def test_nrem_uses_graph_helpers_and_never_subprocess(monkeypatch, tmp_path):
    source_tree(tmp_path, monkeypatch)
    run_fixture(tmp_path)
    from app import graph_memory

    calls = []
    monkeypatch.setattr(graph_memory, "capture_snapshot", lambda base, run_id: calls.append(("capture", base, run_id)) or {"seq": 7})
    monkeypatch.setattr(graph_memory, "export_synapse", lambda base, run_id: calls.append(("export", base, run_id)) or {"ok": True, "node_count": 2})
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("NREM must not invoke Dream Layer"))
    response = client_for(tmp_path).post("/api/dream/demo/nrem")
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "local-consolidation"
    assert body["snapshot"] == {"seq": 7}
    assert body["export"]["node_count"] == 2
    assert calls == [("capture", str(tmp_path), "demo"), ("export", str(tmp_path), "demo")]


def test_configure_persists_only_paths_and_env_overrides_settings(monkeypatch, tmp_path):
    home = source_tree(tmp_path, monkeypatch)
    monkeypatch.delenv("AGENT_TREE_DREAM_HOME", raising=False)
    monkeypatch.delenv("AGENT_TREE_DREAM_PYTHON", raising=False)
    client = client_for(tmp_path)
    response = client.post("/api/dream/configure", json={"home": str(home), "python": os.environ.get("PYTHON", sys.executable)})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert set(body["status"]) == {"available", "home", "python", "reason", "real_ready", "config_ready"}
    settings = json.loads((tmp_path / "integrations" / "dream" / "settings.json").read_text(encoding="utf-8"))
    assert set(settings) == {"home", "python"}
    assert settings["home"] == str(home.resolve())
    monkeypatch.setenv("AGENT_TREE_DREAM_HOME", str(tmp_path / "env-home"))
    status = client.get("/api/dream/status").json()
    assert status["home"] == str((tmp_path / "env-home").resolve())


def test_configure_rejects_fake_source_and_unknown_interpreter(monkeypatch, tmp_path):
    client = client_for(tmp_path)
    bad_home = tmp_path / "not-dream"
    bad_home.mkdir()
    response = client.post("/api/dream/configure", json={"home": str(bad_home), "python": sys.executable})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_request"
    response = client.post("/api/dream/configure", json={"home": str(bad_home), "python": str(tmp_path / "missing-python")})
    assert response.status_code == 400
    assert not (tmp_path / "integrations" / "dream" / "settings.json").exists()


def test_status_requires_four_valid_yaml_files_and_reports_real_dependency(monkeypatch, tmp_path):
    home = source_tree(tmp_path, monkeypatch)
    monkeypatch.delenv("AGENT_TREE_DREAM_HOME", raising=False)
    monkeypatch.delenv("AGENT_TREE_DREAM_PYTHON", raising=False)
    response = client_for(tmp_path).post("/api/dream/configure", json={"home": str(home), "python": sys.executable})
    assert response.status_code == 200
    status = client_for(tmp_path).get("/api/dream/status").json()
    assert status["available"] is True
    assert status["config_ready"] is True
    (home / "config" / "engine.yaml").write_text("[not yaml", encoding="utf-8")
    broken = client_for(tmp_path).get("/api/dream/status").json()
    assert broken["available"] is False
    assert broken["config_ready"] is False
    assert broken["real_ready"] is False


def test_isolated_config_strips_webhook_and_env_never_leaks_it(tmp_path, monkeypatch):
    """外发闸: 复制的 rhythm 配置剥掉 webhook_url_env, 子进程环境不透传 DREAM_WEBHOOK_URL。"""
    from app import dream_bridge as bridge
    home = source_tree(tmp_path, monkeypatch)
    config, data = bridge._write_configs(str(tmp_path), home)
    rhythm = __import__("yaml").safe_load((config / "rhythm.yaml").read_text(encoding="utf-8"))
    assert "webhook_url_env" not in rhythm
    monkeypatch.setenv("DREAM_WEBHOOK_URL", "https://example.example/hook")
    assert "DREAM_WEBHOOK_URL" not in bridge._process_env()
