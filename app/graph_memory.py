"""Event-authoritative Stage 1 graph projection and Synapse Graph Skills export.

No observer, transcript store, autonomous memory, or network access. Mount
make_router(data_base); callers may invoke capture_snapshot(base, run_id) at a
lifecycle seam. GET never writes. State/requirement/artifacts are explicitly
snapshot evidence, not reconstructed observations. Dedupe is process-local
serialized (as is events.emit); multi-process writers need an external lock.

Synapse schema: synapse-graph-skills/synapse-init/assets/template.md and
scripts/generate_memory_map.py (public ab070751). Standalone export writes
schema-compatible nodes and a local reference map, NOT a replacement Synapse
engine. Set trusted server-side SYNAPSE_HOME to the real checkout to run its
canonical indexer. No installation or download is performed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from collections import deque, OrderedDict
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

from fastapi import APIRouter, HTTPException, Request

from . import events

_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}\Z")
_LOCK = threading.RLock()
_PROJECTIONS = OrderedDict()
TEXT_LIMIT = 2000
STATE_SCAN_LIMIT = 32 * 1024 * 1024
STRUCTURE_LIMIT = 1024 * 1024
ARTIFACT_LIMIT = 16 * 1024 * 1024
MAX_STEPS = 512
_LIMITATIONS = [
    "Only agentdiff events and caller-recorded operations/conversations are observed; no internal CLI trace is inferred.",
    "State, requirement and artifact metadata are snapshots, not observed historical actions; missing historical snapshots cannot be recovered.",
    "model.call without an explicit step remains run-scoped; temporal ordering does not establish ownership.",
    "Text excerpts are bounded and redacted; search scans the event projection, never a full transcript. State scanning is capped at 32 MiB/512 steps.",
    "Snapshot and record deduplication serialize writers in this process only.",
]


def _bad(message: str):
    raise HTTPException(400, message)


def _identifier(value) -> bool:
    return isinstance(value, str) and bool(_ID.fullmatch(value)) and value not in (".", "..")


def _inside(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        _bad("Path escapes its storage root")
    return path


def _run(base: str, run_id: str) -> Path:
    if not _identifier(run_id):
        _bad("Invalid run id")
    root = Path(base).resolve()
    rd = _inside(root, root / "runs" / run_id)
    log = _inside(rd, rd / "events.jsonl")
    if not rd.is_dir() or not log.is_file():
        raise HTTPException(404, "Run event stream not found")
    return rd


def _redact(value: str) -> str:
    # Also remove opaque configured secrets that have no recognizable prefix.
    for key, secret in os.environ.items():
        if re.search(r"(?:KEY|TOKEN|SECRET|PASSWORD)$", key, re.I) and len(secret) >= 6:
            value = value.replace(secret, "[REDACTED]")
    value = re.sub(r"-----BEGIN (?:[A-Z ]+)?PRIVATE KEY-----[\s\S]*?(?:-----END (?:[A-Z ]+)?PRIVATE KEY-----|$)", "[REDACTED]", value)
    value = re.sub(r"\b(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9_]{12,}|AKIA[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{20,})\b", "[REDACTED]", value)
    value = re.sub(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[REDACTED]", value)
    value = re.sub(r'''(?ix)(\b(?:[\w-]{0,128}(?:api[_-]?key|token|password|secret))\s*["']?\s*[:=]\s*["']?)[^\s,"';}]+''', r"\1[REDACTED]", value)
    value = re.sub(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@", r"\1[REDACTED]@", value)
    return value


def _text(value, limit: int = TEXT_LIMIT) -> str:
    return _redact(str(value))[:limit] if value is not None else ""


def _relative_path(value) -> str:
    if not isinstance(value, str) or not value or len(value) > 512 or "\x00" in value:
        _bad("Invalid path reference")
    normalized = value.replace("\\", "/")
    if (PureWindowsPath(value).drive or PureWindowsPath(value).is_absolute()
            or PurePosixPath(normalized).is_absolute() or ".." in PurePosixPath(normalized).parts):
        _bad("Path reference must be relative without traversal")
    return _text(normalized, 512)


def _rows(rd: Path, offset=0, index=0):
    """Physical line identity survives legacy duplicate seq and malformed lines."""
    with _inside(rd, rd / "events.jsonl").open("rb") as fh:
        fh.seek(offset)
        while True:
            line = fh.readline(STRUCTURE_LIMIT + 1)
            if not line:
                break
            if len(line) > STRUCTURE_LIMIT:
                while line and not line.endswith(b"\n"):
                    line = fh.readline(STRUCTURE_LIMIT + 1)
                event = {"type": "memory.unparsed", "note": "Oversized event line; payload omitted"}
            else:
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ValueError("non-object event")
                except (ValueError, UnicodeDecodeError):
                    event = {"type": "memory.unparsed", "note": "Malformed event line; payload omitted"}
            yield index, event
            index += 1


def _state_steps(rd: Path) -> list | None:
    """Select only top-level steps, skipping (never materializing) state.outputs.

    The streaming lexer understands JSON strings/escapes and nesting. Both scan
    and retained structure are bounded, even when outputs precede steps.
    """
    path = _inside(rd, rd / "state.json")
    if not path.is_file():
        return None
    depth = 0
    in_string = escape = False
    key = ""
    reading_key = False
    want_key = False
    selected = False
    capture = None
    candidate = None
    consumed = 0
    with path.open("r", encoding="utf-8") as fh:
        while chunk := fh.read(8192):
            consumed += len(chunk.encode("utf-8"))
            if consumed > STATE_SCAN_LIMIT:
                return None
            for char in chunk:
                if capture is not None:
                    capture.append(char)
                    if len(capture) > STRUCTURE_LIMIT:
                        return None
                if in_string:
                    if escape:
                        escape = False
                        if reading_key:
                            key += char
                    elif char == "\\":
                        escape = True
                    elif char == '"':
                        in_string = False
                        reading_key = False
                    elif reading_key:
                        key += char
                    continue
                if char == '"':
                    in_string = True
                    reading_key = depth == 1 and want_key
                    if reading_key:
                        key = ""
                        want_key = False
                elif char in "[{":
                    if selected and depth == 1:
                        if char != "[":
                            return None
                        capture = [char]
                        selected = False
                    depth += 1
                    if depth == 1:
                        want_key = True
                elif char in "]}":
                    depth -= 1
                    if capture is not None and depth == 1:
                        try:
                            result = json.loads("".join(capture))
                        except ValueError:
                            return None
                        candidate = result if isinstance(result, list) else None
                        capture = None
                    if depth == 0:
                        return candidate[:MAX_STEPS] if isinstance(candidate, list) else None
                elif char == ":" and depth == 1:
                    selected = key == "steps"
                elif char == "," and depth == 1:
                    want_key = True
                    selected = False
    return None


def _normalize_steps(raw: list) -> list[dict]:
    steps = []
    seen = set()
    for item in raw[:MAX_STEPS]:
        if not isinstance(item, dict) or not _identifier(item.get("id")) or item["id"] in seen:
            continue
        sid = item["id"]
        needs = item.get("needs")
        deps = [s["id"] for s in steps] if needs is None else needs
        if not isinstance(deps, list):
            deps = []
        step = {"id": sid, "title": _text(item.get("title", sid), 256),
                "needs": list(dict.fromkeys(d for d in deps[:MAX_STEPS] if _identifier(d)))}
        for field in ("role", "task"):
            if isinstance(item.get(field), str):
                step[field] = _text(item[field])
        steps.append(step)
        seen.add(sid)
    return steps


def _excerpt(path: Path, limit=TEXT_LIMIT) -> str:
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        # Redact BEFORE truncating so partial credentials never escape.
        return _text(fh.read(max(limit * 2, 16384)), limit)


def _current_snapshot(rd: Path, previous: dict | None = None) -> dict:
    steps = _state_steps(rd)
    if steps is None and previous is not None:
        return {k: previous.get(k, default) for k, default in (("steps", []), ("requirement", ""), ("artifacts", []))}
    structured = _normalize_steps(steps or [])
    requirement_path = _inside(rd, rd / "requirement.txt")
    requirement = _excerpt(requirement_path) if requirement_path.is_file() else ""
    artifacts = []
    for step in structured:
        name = step["id"] + ".md"
        path = _inside(rd, rd / name)
        if not path.is_file():
            continue
        if path.stat().st_size > ARTIFACT_LIMIT:
            artifacts.append({"step": step["id"], "path": name, "text": "Artifact exceeds 16 MiB snapshot limit"})
            continue
        stat = path.stat()
        artifacts.append({"step": step["id"], "path": name, "version": f"{stat.st_mtime_ns}:{stat.st_size}", "text": _excerpt(path)})
    return {"steps": structured, "requirement": requirement, "artifacts": artifacts}


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def capture_snapshot(base: str, run_id: str) -> dict:
    """Append memory.snapshot only when bounded structured evidence changes.

    Returns the authoritative event (including seq), including on a no-op.
    Missing runs raise 404 without creating directories. Missing state after a
    persisted snapshot preserves it rather than erasing known structure.
    """
    with _LOCK:
        rd = _run(base, run_id)
        previous = None
        for _, row in _rows(rd):
            if row.get("type") == "memory.snapshot":
                previous = row
        data = _current_snapshot(rd, previous)
        if previous and all(previous.get(k) == v for k, v in data.items()):
            return previous
        return events.emit(str(Path(base).resolve()), run_id, "memory.snapshot", **data)


def _project_graph(base: str, run_id: str, rows, snapshot, previous=None):
    nodes = {n['id']: dict(n) for n in previous['nodes']} if previous else {}
    edges = {(e['source'], e['target'], e['relation']): e for e in previous['edges']} if previous else {}
    observed_steps = {n['id'] for n in nodes.values() if n['kind'] == 'step' and n['provenance'] == 'observed'}
    if snapshot is not None:
        removed = {n['id'] for n in nodes.values() if n['provenance'] == 'snapshot'}
        nodes = {k: n for k, n in nodes.items() if k not in removed}
        edges = {k: e for k, e in edges.items() if e['source'] not in removed and e['target'] not in removed and e['relation'] not in ('needs', 'produces')}
    snapshot = snapshot or {}
    run_node = "run:" + run_id

    def node(identifier, kind, label, provenance="observed", **fields):
        result = {"id": identifier, "kind": kind, "label": _text(label, 256), "provenance": provenance}
        result.update(fields)
        nodes[identifier] = result
        return identifier

    def edge(source, target, relation):
        edges[(source, target, relation)] = {"source": source, "target": target, "relation": relation}

    if run_node not in nodes or snapshot:
        node(run_node, "run", run_id)
    if snapshot.get("requirement"):
        nodes[run_node]["text"] = _text(snapshot["requirement"])
        nodes[run_node]["text_provenance"] = "snapshot"
    for step in _normalize_steps(snapshot.get("steps", [])):
        sid = "step:" + step["id"]
        node(sid, "step", step["title"], "snapshot", step=step["id"], text=_text(step.get("task", "")))
        if sid in observed_steps:
            nodes[sid]['provenance'] = 'observed'
        edge(run_node, sid, "contains")
    for step in _normalize_steps(snapshot.get("steps", [])):
        for dep in step["needs"]:
            if "step:" + dep in nodes:
                edge("step:" + step["id"], "step:" + dep, "needs")
    for item in snapshot.get("artifacts", [])[:MAX_STEPS]:
        if not isinstance(item, dict) or not _identifier(item.get("step")):
            continue
        sid = "step:" + item["step"]
        name = item["step"] + ".md"
        aid = "artifact:" + name
        node(aid, "artifact", name, "snapshot", step=item["step"], path=name, text=_text(item.get("text", "")), version=item.get("version"))
        edge(run_node, aid, "contains")
        if sid in nodes:
            edge(sid, aid, "produces")

    for index, row in rows:
        seq = row.get("seq")
        occurrence = f"{index}:{seq if isinstance(seq, int) else 'legacy'}"
        eid = "event:" + occurrence
        event_type = _text(row.get("type", "unknown"), 128)
        fields = {"seq": seq} if isinstance(seq, int) else {}
        step = row.get("step")
        if _identifier(step):
            fields["step"] = step
            sid = "step:" + step
            if sid not in nodes:
                node(sid, "step", row.get("title", step), step=step)
                edge(run_node, sid, "contains")
            nodes[sid]["provenance"] = "observed"
        text = " ".join(_text(row[k], 500) for k in ("text", "reason", "error", "note", "model", "actor") if k in row and isinstance(row[k], (str, int, float)))
        node(eid, "event", event_type, text=_text(text), **fields)
        edge(run_node, eid, "contains")
        if "step" in fields:
            edge("step:" + step, eid, "recorded-by")
        if event_type in ("memory.operation", "memory.conversation", "session.reply"):
            kind = "operation" if event_type == "memory.operation" else "conversation"
            oid = kind + ":" + occurrence
            node(oid, kind, _text(row.get("text", event_type), 120), text=_text(row.get("text", "")), **fields)
            edge(run_node, oid, "contains")
            edge(oid, eid, "recorded-by")
            if "step" in fields:
                edge("step:" + step, oid, "contains")
            for path in row.get("paths", [])[:32] if isinstance(row.get("paths"), list) else []:
                try:
                    path = _relative_path(path)
                except HTTPException:
                    continue
                aid = "artifact:ref:" + path
                if aid not in nodes:
                    node(aid, "artifact", path, path=path)
                edge(oid, aid, "contains")
    return {"run_id": run_id, "nodes": list(nodes.values()), "edges": list(edges.values()),
            "event_count": (previous["event_count"] if previous else 0) + len(rows), "limitations": list(_LIMITATIONS)}


def _projection(base: str, run_id: str):
    with _LOCK, events._LOCK:
        rd = _run(base, run_id)
        path = rd / 'events.jsonl'
        stat = path.stat()
        key = str(path.resolve())
        stamp = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        cached = _PROJECTIONS.get(key)
        if cached and cached['stamp'] == stamp:
            _PROJECTIONS.move_to_end(key)
            return cached
        append = cached and cached['appendable'] and stat.st_ino == cached['stamp'][0] and stat.st_size > cached['stamp'][1]
        offset = cached['stamp'][1] if append else 0
        count = cached['graph']['event_count'] if append else 0
        rows = list(_rows(rd, offset, count))
        snapshots = [row for _, row in rows if row.get('type') == 'memory.snapshot']
        snapshot = snapshots[-1] if snapshots else None
        graph = _project_graph(base, run_id, rows, snapshot, cached['graph'] if append else None)
        by_id = {n['id']: n for n in graph['nodes']}
        adjacency = {nid: set() for nid in by_id}
        for edge in graph['edges']:
            adjacency[edge['source']].add(edge['target'])
            adjacency[edge['target']].add(edge['source'])
        with path.open('rb') as stream:
            stream.seek(-1, 2) if stat.st_size else None
            appendable = not stat.st_size or stream.read(1) == b'\n'
        result = {'stamp': stamp, 'appendable': appendable, 'graph': graph, 'by_id': by_id,
                  'adjacency': adjacency, 'search': {n['id']: ' '.join(str(n.get(k, '')) for k in ('id', 'label', 'text', 'path', 'step')).casefold() for n in graph['nodes']}}
        _PROJECTIONS[key] = result
        _PROJECTIONS.move_to_end(key)
        while len(_PROJECTIONS) > 16:
            _PROJECTIONS.popitem(last=False)
        return result


def build_graph(base: str, run_id: str) -> dict:
    """Project only recorded events; return a caller-owned copy of the cached graph."""
    return copy.deepcopy(_projection(base, run_id)['graph'])


def search_graph(base: str, run_id: str, query: str, depth: int = 2, width: int = 5) -> dict:
    projection = _projection(base, run_id)
    graph = projection['graph']
    if not query.strip() or len(query) > 512:
        _bad("Query must contain 1..512 characters")
    depth, width = max(0, min(2, depth)), max(1, min(5, width))
    by_id = projection['by_id']
    candidates = [nid for nid, text in projection['search'].items() if query.casefold() in text]
    matched = candidates[:width]
    adjacency = projection['adjacency']
    selected = set(matched)
    queue = deque((nid, 0) for nid in matched)
    truncated = len(candidates) > width
    while queue:
        nid, level = queue.popleft()
        unseen = [other for other in sorted(adjacency[nid]) if other not in selected]
        if level >= depth:
            truncated |= bool(unseen)
            continue
        truncated |= len(unseen) > width
        for other in unseen[:width]:
            selected.add(other)
            queue.append((other, level + 1))
    return {"run_id": run_id, "query": _text(query, 512), "nodes": [n for n in graph["nodes"] if n["id"] in selected],
            "edges": [e for e in graph["edges"] if e["source"] in selected and e["target"] in selected],
            "matched": matched, "truncated": bool(truncated),
            "event_count": graph["event_count"], "limitations": list(graph["limitations"])}


def _record(base: str, run_id: str, payload) -> dict:
    with _LOCK:
        rd = _run(base, run_id)
        if not isinstance(payload, dict) or set(payload) - {"kind", "text", "step", "paths", "actor", "dedupe_key"}:
            _bad("Unsupported record fields")
        if payload.get("kind") not in ("operation", "conversation"):
            _bad("kind must be operation or conversation")
        if not isinstance(payload.get("text"), str) or not payload["text"].strip() or len(payload["text"]) > 16384:
            _bad("text must contain 1..16384 characters")
        fields = {"text": _redact(payload["text"])}
        if "step" in payload:
            step = payload["step"]
            known = {n.get("step") for n in build_graph(base, run_id)["nodes"] if n["kind"] == "step"}
            if not _identifier(step) or step not in known:
                _bad("Unknown step")
            fields["step"] = step
        if "paths" in payload:
            paths = payload["paths"]
            if not isinstance(paths, list) or len(paths) > 32:
                _bad("paths must be a list of at most 32 references")
            fields["paths"] = [_relative_path(p) for p in paths]
        for key in ("actor", "dedupe_key"):
            if key in payload:
                if not isinstance(payload[key], str) or not payload[key].strip() or len(payload[key]) > 128:
                    _bad(f"{key} must contain 1..128 characters")
                fields[key] = _redact(payload[key])
        event_type = "memory." + payload["kind"]
        if "dedupe_key" in fields:
            for _, row in _rows(rd):
                if row.get("type") == event_type and row.get("dedupe_key") == fields["dedupe_key"]:
                    return row
        return events.emit(str(Path(base).resolve()), run_id, event_type, **fields)


def _canonical_script(home: str | Path) -> tuple[Path | None, str]:
    """Return the fixed local canonical generator, never an arbitrary script."""
    if not isinstance(home, (str, Path)) or not str(home).strip():
        return None, "Synapse home is empty"
    try:
        root = Path(home).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return None, "canonical Synapse home does not exist"
    if not root.is_dir():
        return None, "canonical Synapse home is not a directory"
    script = root / "synapse-init" / "scripts" / "generate_memory_map.py"
    try:
        script = script.resolve(strict=True)
        if not script.is_file() or not script.is_relative_to(root):
            return None, "Canonical Synapse generator is unavailable"
    except (OSError, RuntimeError):
        return None, "Canonical Synapse generator is unavailable"
    return script, ""


def _settings_path(base: str | Path) -> Path:
    root = Path(base).resolve()
    return _inside(root, root / "integrations" / "memory" / "settings.json")


def _resolved_synapse(base: str) -> tuple[Path | None, str, str | None]:
    """Resolve env > persisted home. Invalid env intentionally does not fall back."""
    env_home = os.environ.get("SYNAPSE_HOME")
    if env_home is not None:
        script, reason = _canonical_script(env_home)
        return (Path(env_home).expanduser().resolve() if str(env_home).strip() else None), reason, "env"
    settings = _settings_path(base)
    if not settings.is_file():
        return None, "No Synapse home configured", None
    try:
        raw = json.loads(settings.read_text(encoding="utf-8"))
        home = raw.get("home") if isinstance(raw, dict) else None
    except (OSError, UnicodeDecodeError, ValueError):
        return None, "Saved Synapse settings are invalid", "saved"
    script, reason = _canonical_script(home)
    return (Path(home).expanduser().resolve() if isinstance(home, str) and home.strip() else None), reason, "saved"


def _write_changed(root: Path, path: Path, text: str):
    _inside(root, path)
    data = text.encode("utf-8")
    if path.is_file() and path.read_bytes() == data:
        return
    path.write_bytes(data)


def export_synapse(base: str, run_id: str) -> dict:
    """Export genuine Synapse nodes; index externally only with configured home."""
    with _LOCK:
        _run(base, run_id)
        root = Path(base).resolve()
        project = _inside(root, root / "memory" / "synapse" / run_id)
        meta = _inside(project, project / "meta")
        # Validate every ancestor before mkdir (including memory/ symlink escapes).
        for path in (root / "memory", root / "memory" / "synapse", project, meta):
            _inside(root, path)
        meta.mkdir(parents=True, exist_ok=True)
        graph = build_graph(base, run_id)
        ids = {n["id"]: ("mod_" if n["kind"] in ("run", "step", "artifact") else "feat_") + _digest(n["id"])[:24] for n in graph["nodes"]}
        date = "1970-01-01"
        for _, row in _rows(_run(base, run_id)):
            try:
                date = datetime.fromtimestamp(float(row["ts"]), timezone.utc).date().isoformat()
            except (KeyError, ValueError, TypeError, OSError, OverflowError):
                pass
        references = []
        wanted = set()
        for node in graph["nodes"]:
            identifier = ids[node["id"]]
            name = identifier + ".md"
            wanted.add(name)
            dependencies = sorted({"meta/" + ids[e["target"]] + ".md" for e in graph["edges"] if e["source"] == node["id"] and e["relation"] == "needs"})
            summary = _text(node["label"], 180).replace("\n", " ").replace("---", "—").replace('"', "'").replace("\\", "/")
            fields = {"id": identifier, "type": "module" if identifier.startswith("mod_") else "feature", "status": "stable", "updated": date, "summary": summary, "depends_on": dependencies, "auto_linked": sorted({"meta/" + ids[e["target"]] + ".md" for e in graph["edges"] if e["source"] == node["id"] and e["relation"] != "needs"}), "tags": ["agentdiff", node["kind"], node["provenance"]], "aliases": []}
            fm = "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items())
            body = (f"---\n{fm}\n---\n\n# {summary}\n\n## L0\n{summary}\n\n## L1\n"
                    f"Source: agentdiff run {run_id}; kind: {node['kind']}; provenance: {node['provenance']}.\n\n"
                    f"## Current State\n{_text(node.get('text', ''))}\n\n## L2\n"
                    f"```json\n{json.dumps(node, ensure_ascii=False, sort_keys=True, indent=2)}\n```\n\n"
                    f"## Open Issues\n- Bounded projection; source events remain authoritative.\n\n"
                    f"## Change Log\n- [{date}] **Context**: agentdiff run {run_id}.\n"
                    f"  **Change**: Exported {node['kind']} evidence ({node['provenance']}).\n"
                    "  **Impact**: Provides a reference for component lookup and rework.\n"
                    f"  **Affected**: {node.get('step', run_id)}\n")
            _write_changed(project, meta / name, body)
            references.append(f"- [{summary}](meta/{name}) — {node['kind']} / {node['provenance']}")
        for path in meta.glob("*.md"):
            _inside(project, path)
            if path.name not in wanted and re.fullmatch(r"(?:mod|feat)_[a-f0-9]{24}\.md", path.name):
                path.unlink()
        external = False
        warning = None
        home_path, reason, _source = _resolved_synapse(base)
        script, canonical_reason = _canonical_script(home_path) if home_path is not None else (None, reason)
        if script:
            # The child is an explicitly configured local engine, not a shell.
            for name in ("MEMORY_MAP.md", "MEMORY_MAP.json"):
                _inside(project, project / name)
            try:
                result = subprocess.run([sys.executable, str(script), "--project", str(project), "--full"], capture_output=True, timeout=30, check=False)
                external = result.returncode == 0 and (project / "MEMORY_MAP.md").is_file() and (project / "MEMORY_MAP.json").is_file()
                if not external:
                    warning = "Configured canonical indexer failed; local reference map exported"
            except (OSError, subprocess.TimeoutExpired):
                warning = "Configured canonical indexer unavailable; local reference map exported"
        elif home_path is not None or reason != "No Synapse home configured":
            warning = f"{canonical_reason or reason}; local reference map exported"
        if not external:
            _write_changed(project, project / "MEMORY_MAP.md", "# MEMORY_MAP\n\nLocal schema export; canonical Synapse indexer was not run successfully.\n\n" + "\n".join(references) + "\n")
        _write_changed(project, project / 'TOPOLOGY.json', json.dumps({'nodes': ids, 'edges': graph['edges']}, ensure_ascii=False, indent=2) + '\n')
        result = {"ok": True, "project_dir": str(project), "node_count": len(graph["nodes"]),
                  "map_path": str(project / "MEMORY_MAP.md"), "external_indexed": external,
                  "status": "external-indexed" if external else "local-export"}
        if warning:
            result["warning"] = warning
        return result


def _status(base: str) -> dict:
    home, reason, source = _resolved_synapse(base)
    script, canonical_reason = _canonical_script(home) if home is not None else (None, reason)
    if script is not None and home is not None:
        return {"available": True, "home": str(home)}
    result = {"available": False, "reason": canonical_reason or reason}
    if home is not None:
        result["home"] = str(home)
    return result


def _configure(base: str, payload) -> dict:
    if not isinstance(payload, dict) or set(payload) != {"home"} or not isinstance(payload["home"], str):
        _bad("Expected JSON object {home: string}")
    script, reason = _canonical_script(payload["home"])
    if script is None:
        _bad(reason)
    home = script.parent.parent.parent.resolve()
    root = Path(base).resolve()
    settings = _inside(root, root / "integrations" / "memory" / "settings.json")
    settings.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps({"home": str(home)}, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    fd, temporary = tempfile.mkstemp(prefix="settings.", suffix=".tmp", dir=str(settings.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temporary, settings)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return {"ok": True, "home": str(home)}


def make_router(data_base: str) -> APIRouter:
    router = APIRouter(prefix="/api/memory", tags=["memory"])

    @router.get("/status")
    def status():
        return _status(data_base)

    @router.post("/configure")
    async def configure(request: Request):
        length = request.headers.get("content-length")
        if length and (not length.isdigit() or int(length) > 10000):
            _bad("Configuration body exceeds limit")
        try:
            payload = await request.json()
        except (ValueError, UnicodeDecodeError):
            _bad("Invalid JSON configuration")
        return _configure(data_base, payload)

    @router.get("/{run_id}/graph")
    def graph(run_id: str):
        return build_graph(data_base, run_id)

    @router.get("/{run_id}/search")
    def search(run_id: str, q: str = "", depth: int = 2, width: int = 5):
        return search_graph(data_base, run_id, q, depth, width)

    @router.post("/{run_id}/record")
    async def record(run_id: str, request: Request):
        _run(data_base, run_id)  # Missing takes precedence, without creating a run.
        length = request.headers.get("content-length")
        if length and (not length.isdigit() or int(length) > 100000):
            _bad("Record body exceeds limit")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 100000:
                _bad("Record body exceeds limit")
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            _bad("Invalid JSON record")
        return _record(data_base, run_id, payload)

    @router.post("/{run_id}/snapshot")
    def snapshot(run_id: str):
        event = capture_snapshot(data_base, run_id)
        return {"ok": True, "snapshot_seq": event["seq"]}

    @router.post("/{run_id}/export")
    def export(run_id: str):
        return export_synapse(data_base, run_id)

    return router
