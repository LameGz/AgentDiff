"""Stage 1 graph memory: fixture-only, zero-network contract tests."""
import importlib
import importlib.util
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import events


def test_subsystem_available():
    assert importlib.util.find_spec("app.graph_memory") is not None, "graph memory subsystem missing"


@pytest.fixture
def memory(tmp_path, monkeypatch):
    assert importlib.util.find_spec("app.graph_memory") is not None, "graph memory subsystem missing"
    gm = importlib.import_module("app.graph_memory")
    monkeypatch.delenv("SYNAPSE_HOME", raising=False)
    base = tmp_path / "store"
    events.emit(str(base), "demo", "run.started", requirement="brief only")
    rd = base / "runs" / "demo"
    steps = [
        {"id": "design", "title": "Architecture", "role": "planner", "task": "design API", "needs": []},
        {"id": "code", "title": "Authentication", "role": "worker"},
        {"id": "independent", "title": "Standalone", "needs": []},
        {"id": "review", "title": "Review", "needs": ["code"]},
    ]
    (rd / "state.json").write_text(json.dumps({"outputs": {"code": "DO NOT INDEX FULL OUTPUT" * 20000}, "steps": steps}), encoding="utf-8")
    (rd / "requirement.txt").write_text("Original authentication component request", encoding="utf-8")
    (rd / "code.md").write_text("Authentication implementation\n" + "x" * 20000, encoding="utf-8")
    events.emit(str(base), "demo", "step.started", step="code", title="Authentication")
    events.emit(str(base), "demo", "model.call", model="fixture")
    events.emit(str(base), "demo", "step.rework", step="code", reason="fix auth")
    gm.capture_snapshot(str(base), "demo")
    app = FastAPI()
    app.include_router(gm.make_router(str(base)))
    return gm, base, rd, TestClient(app)


def test_graph_dag_provenance_all_events_and_no_temporal_inference(memory):
    gm, base, rd, client = memory
    before = (rd / "events.jsonl").read_bytes()
    graph = client.get("/api/memory/demo/graph").json()
    assert graph["run_id"] == "demo"
    assert graph["event_count"] == 5
    assert (rd / "events.jsonl").read_bytes() == before
    nodes = {n["id"]: n for n in graph["nodes"]}
    by_step = {n["step"]: n for n in nodes.values() if n["kind"] == "step"}
    assert by_step["design"]["provenance"] == "snapshot"
    assert by_step["code"]["provenance"] == "observed"
    needs = {(e["source"], e["target"]) for e in graph["edges"] if e["relation"] == "needs"}
    assert needs == {(by_step["code"]["id"], by_step["design"]["id"]), (by_step["review"]["id"], by_step["code"]["id"])}
    model = next(n for n in nodes.values() if n["label"] == "model.call")
    assert "step" not in model
    assert len([n for n in nodes.values() if n["kind"] == "event"]) == 5
    artifact = next(n for n in nodes.values() if n["kind"] == "artifact")
    assert len(artifact["text"]) <= 2000
    assert "DO NOT INDEX" not in json.dumps(graph)
    assert graph["limitations"]


def test_duplicate_legacy_sequences_have_stable_occurrence_ids(memory):
    _, _, rd, client = memory
    with (rd / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"seq": 2, "ts": 1, "run_id": "demo", "type": "legacy"}) + "\n")
    first = client.get("/api/memory/demo/graph").json()
    second = client.get("/api/memory/demo/graph").json()
    ids = [n["id"] for n in first["nodes"] if n["kind"] == "event"]
    assert len(ids) == len(set(ids)) == 6
    assert first == second


def test_snapshot_is_idempotent_and_reconstructs_without_state(memory):
    gm, base, rd, client = memory
    seq = gm.capture_snapshot(str(base), "demo")["seq"]
    assert gm.capture_snapshot(str(base), "demo")["seq"] == seq
    response = client.post("/api/memory/demo/snapshot").json()
    assert response == {"ok": True, "snapshot_seq": seq}
    snapshot = next(e for e in events.replay(str(base), "demo") if e["type"] == "memory.snapshot")
    assert snapshot["steps"][1]["needs"] == ["design"]
    assert snapshot["artifacts"][0]["version"]
    assert "DO NOT INDEX" not in json.dumps(snapshot)
    (rd / "state.json").unlink()
    (rd / "requirement.txt").unlink()
    (rd / "code.md").unlink()
    graph = client.get("/api/memory/demo/graph").json()
    assert len([n for n in graph["nodes"] if n["kind"] == "step"]) == 4
    assert any("Original authentication" in n.get("text", "") for n in graph["nodes"])
    assert any(n["kind"] == "artifact" for n in graph["nodes"])
    assert gm.capture_snapshot(str(base), "demo")["seq"] == seq


def test_snapshot_changes_when_artifact_changes_and_serializes_parallel_calls(memory):
    gm, base, rd, _ = memory
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: gm.capture_snapshot(str(base), "demo"), range(12)))
    assert len({r["seq"] for r in results}) == 1
    (rd / "code.md").write_text("changed", encoding="utf-8")
    assert gm.capture_snapshot(str(base), "demo")["seq"] > results[0]["seq"]


def test_partial_concurrent_state_write_fails_open_to_last_snapshot(memory):
    gm, base, rd, _ = memory
    first = gm.capture_snapshot(str(base), "demo")
    (rd / "state.json").write_text('{"steps":[{"id":"partial","title":"incomplete"}]', encoding="utf-8")
    current = gm.capture_snapshot(str(base), "demo")
    assert current["seq"] == first["seq"]
    graph = gm.build_graph(str(base), "demo")
    assert {n.get("step") for n in graph["nodes"] if n["kind"] == "step"} == {"design", "code", "independent", "review"}


def test_search_bfs_bounds_stable_and_does_not_read_transcript(memory, monkeypatch):
    _, _, rd, client = memory
    for i in range(15):
        client.post("/api/memory/demo/record", json={"kind": "operation", "text": f"Authentication fix {i}", "step": "code"})
    (rd / "transcript.json").write_text("PRIVATE TRANSCRIPT", encoding="utf-8")
    original = Path.open
    def guarded(path, *args, **kwargs):
        assert path.name != "transcript.json"
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", guarded)
    response = client.get("/api/memory/demo/search", params={"q": "Authentication", "depth": 99, "width": 99})
    assert response.status_code == 200
    body = response.json()
    assert len(body["matched"]) <= 5
    assert len(body["nodes"]) <= 5 * (1 + 5 + 25)
    assert body["truncated"] is True
    assert body["event_count"] == client.get("/api/memory/demo/graph").json()["event_count"]
    assert body["limitations"] == client.get("/api/memory/demo/graph").json()["limitations"]
    assert body == client.get("/api/memory/demo/search", params={"q": "Authentication", "depth": 99, "width": 99}).json()
    assert client.get("/api/memory/demo/search", params={"q": "unmatchable"}).json()["nodes"] == []
    zero = client.get("/api/memory/demo/search", params={"q": "Authentication", "depth": 0, "width": 1}).json()
    assert len(zero["nodes"]) == len(zero["matched"]) == 1


def test_record_authority_idempotence_and_secret_redaction(memory, monkeypatch):
    _, base, rd, client = memory
    monkeypatch.setenv("FIXTURE_API_KEY", "fixture-private-env-secret")
    body = {"kind": "operation", "text": "fix sk-test-abcdefgh123456789 api_key=topsecret Authorization: Bearer abcdefghijklmnop fixture-private-env-secret", "step": "code", "paths": ["src/auth.py"], "actor": "worker", "dedupe_key": "first"}
    first = client.post("/api/memory/demo/record", json=body)
    assert first.status_code == 200
    assert first.json() == client.post("/api/memory/demo/record", json=body).json()
    assert first.json()["type"] == "memory.operation"
    saved = (rd / "events.jsonl").read_text(encoding="utf-8")
    for secret in ("sk-test-abcdefgh123456789", "topsecret", "abcdefghijklmnop", "fixture-private-env-secret"):
        assert secret not in saved
    assert "[REDACTED]" in saved
    graph = client.get("/api/memory/demo/graph").json()
    assert any(n["kind"] == "operation" and n["step"] == "code" for n in graph["nodes"])
    assert any(e["relation"] == "recorded-by" for e in graph["edges"])
    assert client.post("/api/memory/demo/record", json={"kind": "conversation", "text": "caller said fix authentication"}).json()["type"] == "memory.conversation"
    assert len([e for e in events.replay(str(base), "demo") if e["type"] == "memory.operation"]) == 1


@pytest.mark.parametrize("payload", [
    {"kind": "run.completed", "text": "bad"},
    {"kind": "operation", "text": "x", "type": "run.completed"},
    {"kind": "operation", "text": "x", "seq": 999},
    {"kind": "operation", "text": "x", "step": "unknown"},
    {"kind": "operation", "text": ""},
    {"kind": "operation", "text": "x" * 17000},
    {"kind": "operation", "text": "x", "paths": ["../secret"]},
    {"kind": "operation", "text": "x", "paths": ["C:\\secret"]},
    {"kind": "operation", "text": "x", "actor": "a" * 200},
])
def test_record_rejects_bad_input_without_append(memory, payload):
    _, _, rd, client = memory
    original = (rd / "events.jsonl").read_bytes()
    assert client.post("/api/memory/demo/record", json=payload).status_code == 400
    assert (rd / "events.jsonl").read_bytes() == original


def test_missing_and_traversal_do_not_create_directories(memory):
    gm, base, _, client = memory
    for path in ("graph", "search?q=x", "snapshot", "record", "export"):
        response = (client.get if path.startswith(("graph", "search")) else client.post)(f"/api/memory/missing/{path}")
        assert response.status_code == 404
    assert not (base / "runs" / "missing").exists()
    for run_id in ("..", "../escape", "C:\\escape", "a/b", "a\\b"):
        with pytest.raises(Exception) as exc:
            gm.capture_snapshot(str(base), run_id)
        assert exc.value.status_code == 400


def test_run_and_export_symlink_escape_rejected(memory, tmp_path):
    _, base, rd, client = memory
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (base / "runs" / "escape").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("OS disallows symlink creation")
    assert client.get("/api/memory/escape/graph").status_code == 400
    (base / "memory").symlink_to(outside, target_is_directory=True)
    assert client.post("/api/memory/demo/export").status_code == 400
    assert not list(outside.iterdir())


def test_export_genuine_synapse_schema_and_idempotent_files(memory):
    _, base, _, client = memory
    response = client.post("/api/memory/demo/export")
    assert response.status_code == 200
    body = response.json()
    project = Path(body["project_dir"])
    assert project == base / "memory" / "synapse" / "demo"
    assert body["status"] == "local-export"
    assert body["external_indexed"] is False
    files = sorted((project / "meta").glob("*.md"))
    assert len(files) == body["node_count"]
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\n")
        fm = text.split("---", 2)[1]
        for field in ("id", "type", "status", "updated", "summary", "depends_on", "auto_linked", "tags", "aliases"):
            assert f"{field}:" in fm
        for heading in ("## L0", "## L1", "## L2", "## Change Log\n", "## Open Issues\n"):
            assert heading in text
        assert "**Context**:" in text and "**Impact**:" in text
    assert Path(body["map_path"]).is_file()
    before = {p.relative_to(project).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns) for p in project.rglob("*") if p.is_file()}
    assert client.post("/api/memory/demo/export").json() == body
    after = {p.relative_to(project).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns) for p in project.rglob("*") if p.is_file()}
    assert before == after


def test_optional_canonical_synapse_indexer(memory, monkeypatch):
    _, _, _, client = memory
    home = Path("F:/大模型项目/synapse-graph-skills")
    if not (home / "synapse-init/scripts/generate_memory_map.py").is_file():
        pytest.skip("Canonical Synapse checkout unavailable")
    monkeypatch.setenv("SYNAPSE_HOME", str(home))
    body = client.post("/api/memory/demo/export").json()
    assert body["external_indexed"] is True
    assert body["status"] == "external-indexed"
    index = json.loads((Path(body["project_dir"]) / "MEMORY_MAP.json").read_text(encoding="utf-8"))
    assert len(index["nodes"]) == body["node_count"]
    assert all(n["type"] in ("module", "feature") and n["changelog"] for n in index["nodes"])
    assert all(dep.startswith("meta/") for n in index["nodes"] for dep in n["depends_on"])
    assert client.post("/api/memory/configure", json={"home": str(home)}).status_code == 200
    monkeypatch.delenv("SYNAPSE_HOME", raising=False)
    saved_export = client.post("/api/memory/demo/export").json()
    assert saved_export["external_indexed"] is True
    assert saved_export["status"] == "external-indexed"


def _canonical_fixture(tmp_path: Path, name: str) -> Path:
    home = tmp_path / name
    script = home / "synapse-init" / "scripts" / "generate_memory_map.py"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env python3\\n", encoding="utf-8")
    return home


def test_status_has_no_write_and_configure_persists_valid_canonical_home(memory, tmp_path):
    _, base, _, client = memory
    settings = base / "integrations" / "memory" / "settings.json"
    assert client.get("/api/memory/status").json()["available"] is False
    assert not settings.exists()
    home = _canonical_fixture(tmp_path, "saved-home")
    response = client.post("/api/memory/configure", json={"home": str(home)})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "home": str(home.resolve())}
    assert json.loads(settings.read_text(encoding="utf-8")) == {"home": str(home.resolve())}
    status = client.get("/api/memory/status")
    assert status.json() == {"available": True, "home": str(home.resolve())}


def test_environment_home_takes_precedence_over_saved_home(memory, tmp_path, monkeypatch):
    _, base, _, client = memory
    saved = _canonical_fixture(tmp_path, "saved-home")
    env = _canonical_fixture(tmp_path, "env-home")
    assert client.post("/api/memory/configure", json={"home": str(saved)}).status_code == 200
    monkeypatch.setenv("SYNAPSE_HOME", str(env))
    assert client.get("/api/memory/status").json() == {"available": True, "home": str(env.resolve())}
    result = client.post("/api/memory/demo/export")
    assert result.status_code == 200
    assert result.json()["external_indexed"] is False
    assert "canonical indexer" in result.json()["warning"]


def test_invalid_configure_home_is_rejected_without_settings_write(memory, tmp_path):
    _, base, _, client = memory
    settings = base / "integrations" / "memory" / "settings.json"
    response = client.post("/api/memory/configure", json={"home": str(tmp_path / "not-a-checkout")})
    assert response.status_code == 400
    assert not settings.exists()
    assert client.get("/api/memory/status").json()["available"] is False


def test_invalid_environment_home_does_not_fall_back_to_saved_home(memory, tmp_path, monkeypatch):
    _, _, _, client = memory
    saved = _canonical_fixture(tmp_path, "saved-home")
    assert client.post("/api/memory/configure", json={"home": str(saved)}).status_code == 200
    invalid = tmp_path / "missing-env-home"
    monkeypatch.setenv("SYNAPSE_HOME", str(invalid))
    status = client.get("/api/memory/status").json()
    assert status["available"] is False
    assert status["home"] == str(invalid.resolve())
    assert "canonical" in status["reason"]
