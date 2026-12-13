"""Dream Layer adapter.

The adapter owns only the boundary to the public Dream Layer CLI.  It does not
implement dreaming, scheduling, or feedback interpretation.  Every action is
explicit, synchronous, bounded, and recorded in the run event stream.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path
from typing import Any

from .env import setting

from fastapi import APIRouter, HTTPException

from . import events, graph_memory

try:
    import yaml
except ImportError:  # pragma: no cover - project dependency, kept import-safe
    yaml = None


_RUN_ID = re.compile(r"[\w-]{1,160}", re.ASCII)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DREAM_ID = re.compile(r"\d{4}-\d{2}-\d{2}(?:-[a-f0-9]{12})?-\d{2,}")
_VERDICTS = {"recall", "trend", "cross_time"}
_TAGS = {"rejected", "discarded", "hesitated"}
_CONFIG_NAMES = ("weights.yaml", "rhythm.yaml", "privacy.yaml", "engine.yaml")
_MAX_FRAGMENT = 800
_MAX_OUTPUT = 12000
_TIMEOUT = 120
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()
_SECRET = re.compile(r"(?i)(?:sk-[A-Za-z0-9]{12,}|ghp_[A-Za-z0-9]{12,}|AKIA[0-9A-Z]{12,}|(?:password|passwd|secret|token|api[_ -]?key|bearer)\s*[:=]\s*\S+)")


def _lock_for(base: str) -> threading.RLock:
    key = str(Path(base).resolve())
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


def _safe_run_dir(base: str, run_id: str) -> Path:
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise _error(400, "invalid_request", "非法 run_id")
    data_root = Path(base).resolve()
    root = (data_root / "runs").resolve()
    if not root.is_relative_to(data_root):
        raise _error(400, "invalid_request", "运行目录越过数据根")
    target = (root / run_id).resolve()
    if target.parent != root or not target.is_dir() or not (target / "events.jsonl").is_file():
        raise _error(404, "run_not_found", "运行记录不存在")
    return target


def _settings_path(data_base: str) -> Path:
    root = Path(data_base).resolve()
    return graph_memory._inside(root, root / "integrations" / "dream" / "settings.json")


def _read_settings(data_base: str) -> dict[str, str]:
    path = _settings_path(data_base)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in ("home", "python") if isinstance(value.get(key), str) and value[key].strip()}


def _home(data_base: str | None = None) -> Path | None:
    value = setting("DREAM_HOME", "").strip()
    if not value and data_base is not None:
        value = _read_settings(data_base).get("home", "")
    return Path(value).expanduser().resolve() if value else None


def _python(data_base: str | None = None) -> str:
    configured = setting("DREAM_PYTHON", "").strip()
    if not configured and data_base is not None:
        configured = _read_settings(data_base).get("python", "")
    return configured or sys.executable


def _valid_interpreter(value: str) -> str | None:
    candidate = str(value or "").strip()
    if not candidate:
        return None
    resolved = shutil.which(candidate)
    if resolved:
        return str(Path(resolved).resolve())
    path = Path(candidate).expanduser()
    if path.is_file() and os.access(path, os.X_OK):
        return str(path.resolve())
    return None


def _source_config(home: Path | None) -> Path | None:
    if home is None:
        return None
    config = home / "config"
    return config if all((config / name).is_file() for name in _CONFIG_NAMES) else None


def _valid_config(config: Path | None) -> bool:
    if config is None or yaml is None:
        return False
    try:
        for name in _CONFIG_NAMES:
            value = yaml.safe_load((config / name).read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                return False
    except (OSError, ValueError, yaml.YAMLError):
        return False
    return True


def _process_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # 外发闸: 上游的晨报 webhook 是可选推流, 梦内容不经用户在本适配器里
    # 明确配置不得外发——即使宿主环境恰好带有该变量也不透传。
    env.pop("DREAM_WEBHOOK_URL", None)
    return env


def _probe_python_modules(interpreter: str, modules: tuple[str, ...]) -> dict[str, bool]:
    """Probe imports in the selected interpreter without importing user code here."""
    script = (
        "import importlib.util,sys; "
        "missing=[m for m in sys.argv[1:] if importlib.util.find_spec(m) is None]; "
        "raise SystemExit(1 if missing else 0)"
    )
    try:
        result = subprocess.run(
            [interpreter, "-c", script, *modules],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=_process_env(),
            timeout=10,
            check=False,
            shell=False,
        )
        present = result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        present = False
    return {module: present for module in modules}


def _availability(data_base: str | None = None) -> dict[str, Any]:
    home = _home(data_base)
    configured_python = _python(data_base)
    py = _valid_interpreter(configured_python)
    config = _source_config(home)
    source_ok = bool(
        home
        and home.is_dir()
        and (home / "dreamlayer" / "__init__.py").is_file()
        and (home / "dreamlayer" / "__main__.py").is_file()
    )
    config_ready = _valid_config(config)
    py_ok = py is not None
    imports = _probe_python_modules(py, ("yaml",)) if py_ok else {"yaml": False}
    cli_ready = bool(source_ok and config_ready and py_ok and imports["yaml"])
    key_name = "DREAM_LLM_API_KEY"
    if config_ready and config is not None:
        try:
            engine = yaml.safe_load((config / "engine.yaml").read_text(encoding="utf-8")) or {}
            key_name = str(engine.get("api_key_env") or key_name)
        except (OSError, ValueError, yaml.YAMLError):
            pass
    real_imports = _probe_python_modules(py, ("openai",)) if py_ok else {"openai": False}
    real_ready = bool(cli_ready and real_imports["openai"] and os.environ.get(key_name))
    if home is None:
        reason = "未配置 Dream Layer 源码目录；请调用 configure 或设置 AGENTDIFF_DREAM_HOME"
    elif not source_ok:
        reason = "Dream Layer 源码不完整：缺少 dreamlayer/__main__.py"
    elif not config_ready:
        reason = "Dream Layer 四份 YAML 配置不存在或不是有效映射"
    elif not py_ok:
        reason = "找不到 Dream Layer Python 解释器；请调用 configure 或设置 AGENTDIFF_DREAM_PYTHON"
    elif not imports["yaml"]:
        reason = "所选 Python 缺少 PyYAML；请由宿主准备 Dream Layer 运行时"
    elif not real_imports["openai"]:
        reason = f"真实模式缺少 openai 依赖；fake 模式仍可用，且需要环境变量 {key_name}"
    elif not os.environ.get(key_name):
        reason = f"真实模式需要环境变量 {key_name}；fake 模式不需要密钥"
    else:
        reason = None
    return {
        "available": cli_ready,
        "home": str(home) if home else None,
        "python": py,
        "reason": reason,
        "real_ready": real_ready,
        "config_ready": config_ready,
    }


def _ensure_ready(data_base: str) -> tuple[Path, str]:
    status = _availability(data_base)
    if not status["available"]:
        raise _error(503, "missing_dependency", status["reason"] or "Dream Layer 不可用")
    return Path(status["home"]), str(status["python"])


def _integration(base: str) -> tuple[Path, Path]:
    data_root = Path(base).resolve()
    root = graph_memory._inside(data_root, data_root / "integrations" / "dream")
    config = graph_memory._inside(data_root, root / "config")
    data = graph_memory._inside(data_root, root / "data")
    config.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    return config, data


def _write_configs(base: str, home: Path) -> tuple[Path, Path]:
    source = _source_config(home)
    if source is None:
        raise _error(503, "missing_dependency", "Dream Layer 四份 YAML 配置不可用")
    config, data = _integration(base)
    for name in _CONFIG_NAMES:
        src = source / name
        if not src.is_file():
            raise _error(503, "missing_dependency", f"缺少 Dream Layer 配置 {name}")
        try:
            payload = yaml.safe_load(src.read_text(encoding="utf-8")) if yaml else None
        except (OSError, ValueError, yaml.YAMLError) as exc:
            raise _error(503, "not_ready", f"无法读取 Dream Layer 配置 {name}") from exc
        if not isinstance(payload, dict):
            raise _error(503, "not_ready", f"Dream Layer 配置 {name} 顶层必须是对象")
        if name == "rhythm.yaml":
            # The upstream CLI does not retarget collector paths from --data-dir.
            # Keep only this adapter's drop source: no demo seed or user read_disk.
            drop = payload.get("collectors", {}).get("drop", []) if isinstance(payload.get("collectors"), dict) else []
            if not isinstance(drop, list) or not drop:
                drop = [{"name": "agentdiff", "path": ""}]
            safe_drop = []
            for item in drop:
                if isinstance(item, dict):
                    safe_drop.append({"name": str(item.get("name") or "agentdiff"), "path": str(data / "drop")})
            payload["collectors"] = {"drop": safe_drop or [{"name": "agentdiff", "path": str(data / "drop")}]}
            # 外发闸: 剥离 webhook——梦的内容(即使 fake)不经用户明确配置不得推送任何外部 URL。
            payload.pop("webhook_url_env", None)
        # YAML contains only configuration and environment-variable names; no
        # secret values are copied.  Reject suspicious scalar secret material.
        dumped = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
        if _SECRET.search(dumped):
            raise _error(503, "not_ready", f"拒绝复制可能包含密钥的配置 {name}")
        (config / name).write_text(dumped, encoding="utf-8", newline="\n")
    (data / "drop").mkdir(parents=True, exist_ok=True)
    return config, data


def _safe_excerpt(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = graph_memory._redact(text)
    return text[:_MAX_FRAGMENT]


def _safe_output(value: Any) -> tuple[str, bool]:
    text = str(value or "")
    sanitized = graph_memory._redact(text)
    return sanitized[:_MAX_OUTPUT], len(sanitized) > _MAX_OUTPUT


def _fragment_id(run_id: str, tag: str, text: str, source: Any = None) -> str:
    raw = json.dumps({"run": run_id, "tag": tag, "text": text, "source": source}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _existing_submissions(history: list[dict]) -> set[str]:
    return {str(e.get("fragment_id")) for e in history if e.get("type") == "dream.rem.submitted" and e.get("fragment_id")}


def _fragments(history: list[dict], body: dict, run_id: str) -> list[dict]:
    explicit = body.get("fragments") if isinstance(body, dict) else None
    out = []
    if explicit is not None:
        if not isinstance(explicit, list) or len(explicit) > 30:
            raise _error(400, "invalid_request", "fragments 必须是至多 30 条对象")
        for item in explicit:
            if not isinstance(item, dict) or item.get("tag") not in _TAGS:
                raise _error(400, "invalid_request", "fragment tag 只能是 rejected、discarded 或 hesitated")
            text = _safe_excerpt(item.get("text"))
            if not text:
                raise _error(400, "invalid_request", "fragment text 不能为空")
            out.append({"text": text, "tag": item["tag"], "source": "caller"})
        return out
    for event in history:
        typ = event.get("type", "")
        if typ.startswith("dream.") or typ in {"dream.rem.requested", "dream.rem.failed"}:
            continue
        tag = None
        if typ in {"step.failed", "run.failed"} or (typ == "step.tests" and event.get("ok") is False):
            tag = "rejected"
        elif typ == "step.rework":
            tag = "hesitated"
        elif typ == "prd.audited" and event.get("status") in {"failed", "needs_review"}:
            tag = "rejected" if event.get("status") == "failed" else "hesitated"
        if tag:
            fields = (event.get("error"), event.get("reason"), event.get("review"), event.get("output"), event.get("message"))
            text = _safe_excerpt(next((v for v in fields if v), f"{typ} step={event.get('step', '')}"))
            if text:
                source = {"seq": event.get("seq"), "type": typ, "step": event.get("step"), "item_id": event.get("item_id")}
                out.append({"text": text, "tag": tag, "source": source})
    return out


def _run_cli(argv: list[str], home: Path, timeout: int = _TIMEOUT) -> tuple[str, str]:
    env = _process_env()
    # Avoid leaking unrelated repository Python path settings into the external
    # process while still allowing the checked-out module to load from cwd.
    try:
        proc = subprocess.run(
            argv,
            cwd=str(home),
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            shell=False,
        )
    except FileNotFoundError as exc:
        raise _error(503, "missing_dependency", "找不到 Dream Layer Python 解释器；请设置 AGENTDIFF_DREAM_PYTHON") from exc
    except subprocess.TimeoutExpired as exc:
        raise _error(504, "timeout", "Dream Layer 操作超时，未确认其是否完成") from exc
    stdout, _ = _safe_output(getattr(proc, "stdout", ""))
    stderr, _ = _safe_output(getattr(proc, "stderr", ""))
    if getattr(proc, "returncode", 1) != 0:
        detail = _safe_excerpt(stderr) or "Dream Layer CLI 返回失败"
        if "No module named" in detail or "ModuleNotFoundError" in detail:
            raise _error(503, "missing_dependency", "Dream Layer 依赖不可用；请在隔离环境安装其依赖或使用 fake=true")
        raise _error(502, "cli_failed", detail)
    return stdout, stderr


def _result_event(base: str, run_id: str, event_type: str, **fields) -> dict:
    return events.emit(base, run_id, event_type, **fields)


def _morning(data: Path, day: str) -> tuple[str, bool]:
    if not _DATE.fullmatch(day):
        raise _error(400, "invalid_request", "date 必须为 YYYY-MM-DD")
    try:
        date.fromisoformat(day)
    except ValueError as exc:
        raise _error(400, "invalid_request", "date 不是有效日期") from exc
    path = data / "morning" / f"{day}.md"
    if not path.is_file():
        raise _error(404, "morning_not_found", "晨报不存在")
    text = path.read_text(encoding="utf-8")
    return _safe_output(text)


def _dream_exists(data: Path, dream_id: str) -> bool:
    if not _DREAM_ID.fullmatch(dream_id):
        raise _error(400, "invalid_request", "dream_id 必须为 YYYY-MM-DD-NN")
    try:
        date.fromisoformat(dream_id[:10])
    except ValueError as exc:
        raise _error(400, "invalid_request", "dream_id 日期无效") from exc
    parts = dream_id.split('-')
    if len(parts) == 5:
        path = data / "dreams" / "attempts" / dream_id[:10] / f"{parts[3]}.jsonl"
    else:
        legacy = data / "dreams" / "attempts" / dream_id[:10] / "legacy.jsonl"
        path = legacy if legacy.is_file() else data / "dreams" / f"{dream_id[:10]}.jsonl"
    if not path.is_file():
        return False
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            if json.loads(line).get("dream_id") == dream_id:
                return True
        except (ValueError, AttributeError):
            continue
    return False


def make_router(data_base: str) -> APIRouter:
    api = APIRouter(prefix="/api/dream", tags=["Dream Layer"])

    @api.get("/status")
    def status():
        return _availability(data_base)

    @api.post("/configure")
    def configure(body: dict):
        if not isinstance(body, dict) or not isinstance(body.get("home"), str) or not body["home"].strip():
            raise _error(400, "invalid_request", "home 必须是 Dream Layer 源码目录路径")
        home = Path(body["home"]).expanduser().resolve()
        if (
            not home.is_dir()
            or not (home / "dreamlayer" / "__init__.py").is_file()
            or not (home / "dreamlayer" / "__main__.py").is_file()
            or _source_config(home) is None
        ):
            raise _error(400, "invalid_request", "home 不是包含 dreamlayer CLI 与四份 YAML 的有效源码目录")
        requested_python = body.get("python", sys.executable)
        if not isinstance(requested_python, str):
            raise _error(400, "invalid_request", "python 必须是解释器路径或 PATH 名称")
        interpreter = _valid_interpreter(requested_python)
        if interpreter is None:
            raise _error(400, "invalid_request", "python 不是可执行文件，也不是 PATH 中的解释器")
        settings = _settings_path(data_base)
        settings.parent.mkdir(parents=True, exist_ok=True)
        temp = settings.with_suffix(".tmp")
        temp.write_text(json.dumps({"home": str(home), "python": interpreter}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, settings)
        return {"ok": True, "status": _availability(data_base)}

    @api.post("/{run_id}/nrem")
    def nrem(run_id: str):
        _safe_run_dir(data_base, run_id)
        with _lock_for(data_base):
            requested = _result_event(data_base, run_id, "dream.nrem.requested", mode="local-consolidation")
            try:
                from . import graph_memory
                snapshot = graph_memory.capture_snapshot(data_base, run_id)
                exported = graph_memory.export_synapse(data_base, run_id)
                done = _result_event(data_base, run_id, "dream.nrem.completed", mode="local-consolidation", node_count=exported.get("node_count"))
            except Exception as exc:  # adapter failures are isolated from orchestration
                _result_event(data_base, run_id, "dream.nrem.failed", mode="local-consolidation", error=_safe_excerpt(exc))
                raise _error(502, "local_consolidation_failed", "本地 NREM 图记忆整理失败") from exc
        return {"ok": True, "seq": done["seq"], "mode": "local-consolidation", "message": "已完成本地图记忆整理", "snapshot": snapshot, "export": exported}

    @api.post("/{run_id}/rem")
    def rem(run_id: str, body: dict | None = None):
        _safe_run_dir(data_base, run_id)
        body = body or {}
        with _lock_for(data_base):
            home, py = _ensure_ready(data_base)
            config, data = _write_configs(data_base, home)
            history = events.replay(data_base, run_id)
            fragments = _fragments(history, body, run_id)
            seen = _existing_submissions(history)
            submitted = skipped = 0
            last_seq = 0
            for fragment in fragments:
                fid = _fragment_id(run_id, fragment["tag"], fragment["text"], fragment["source"])
                if fid in seen:
                    skipped += 1
                    continue
                requested = _result_event(data_base, run_id, "dream.rem.requested", fragment_id=fid, tag=fragment["tag"], mode="drop")
                last_seq = requested["seq"]
                argv = [py, "-m", "dreamlayer", "drop", fragment["text"], "--tag", fragment["tag"], "--origin", "agentdiff", "--data-dir", str(data)]
                try:
                    _run_cli(argv, home)
                except HTTPException as exc:
                    _result_event(data_base, run_id, "dream.rem.failed", fragment_id=fid, tag=fragment["tag"], error=str(exc.detail.get("code", "cli_failed")) if isinstance(exc.detail, dict) else "cli_failed")
                    raise
                ack = _result_event(data_base, run_id, "dream.rem.submitted", fragment_id=fid, tag=fragment["tag"], mode="drop")
                last_seq = ack["seq"]
                seen.add(fid)
                submitted += 1
            return {"ok": True, "seq": last_seq or (history[-1]["seq"] if history else 0), "submitted": submitted, "skipped": skipped, "message": f"已投递 {submitted} 条废料，跳过 {skipped} 条重复项"}

    @api.post("/{run_id}/run")
    def run_once(run_id: str, body: dict | None = None):
        _safe_run_dir(data_base, run_id)
        body = body or {}
        fake = body.get("fake", False)
        if not isinstance(fake, bool):
            raise _error(400, "invalid_request", "fake 必须是布尔值")
        with _lock_for(data_base):
            home, py = _ensure_ready(data_base)
            config, data = _write_configs(data_base, home)
            if not fake and not _availability(data_base)["real_ready"]:
                raise _error(409, "not_ready", "真实模式需要已配置的 Dream LLM 密钥环境变量")
            mode = "fake" if fake else "real"
            requested = _result_event(data_base, run_id, "dream.run.requested", mode=mode)
            argv = [py, "-m", "dreamlayer", "run", "--once"]
            if fake:
                argv.append("--fake")
            argv += ["--config-dir", str(config), "--data-dir", str(data)]
            try:
                stdout, stderr = _run_cli(argv, home)
            except HTTPException as exc:
                _result_event(data_base, run_id, "dream.run.failed", mode=mode, error=exc.detail.get("code", "cli_failed") if isinstance(exc.detail, dict) else "cli_failed")
                raise
            output, truncated = _safe_output(stdout)
            truncated = truncated or len(stdout) >= _MAX_OUTPUT
            done = _result_event(data_base, run_id, "dream.run.completed", mode=mode, output_chars=len(output))
            return {"ok": True, "seq": done["seq"], "mode": mode, "message": f"已完成 {mode} 模式的一次 Dream Layer 运行", "output": output, "truncated": truncated}

    @api.get("/{run_id}/morning")
    def morning(run_id: str, date: str):
        _safe_run_dir(data_base, run_id)
        with _lock_for(data_base):
            requested = _result_event(data_base, run_id, "dream.morning.requested", date=date)
            _, data = _integration(data_base)
            try:
                content, truncated = _morning(data, date)
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, dict) else {}
                _result_event(data_base, run_id, "dream.morning.failed", date=date, error=detail.get("code", "morning_not_found"))
                raise
            evt = _result_event(data_base, run_id, "dream.morning.read", date=date, content_chars=len(content))
        return {"ok": True, "seq": evt["seq"], "date": date, "content": content, "truncated": truncated}

    @api.post("/{run_id}/confirm")
    def confirm(run_id: str, body: dict):
        _safe_run_dir(data_base, run_id)
        if not isinstance(body, dict) or body.get("verdict") not in _VERDICTS:
            raise _error(400, "invalid_request", "verdict 只能是 recall、trend 或 cross_time")
        dream_id = body.get("dream_id")
        if not isinstance(dream_id, str):
            raise _error(400, "invalid_request", "dream_id 必须为 YYYY-MM-DD-NN")
        with _lock_for(data_base):
            history = events.replay(data_base, run_id)
            if any(e.get("type") == "dream.confirm.completed" and e.get("dream_id") == dream_id for e in history):
                raise _error(409, "already_confirmed", "该 dream_id 已确认过")
            requested = _result_event(data_base, run_id, "dream.confirm.requested", dream_id=dream_id, verdict=body["verdict"])
            home, py = _ensure_ready(data_base)
            _, data = _write_configs(data_base, home)
            if not _dream_exists(data, dream_id):
                _result_event(data_base, run_id, "dream.confirm.failed", dream_id=dream_id, verdict=body["verdict"], error="dream_not_found")
                raise _error(404, "dream_not_found", "找不到指定 dream_id")
            reflux = data / "reflux_log.jsonl"
            if reflux.is_file() and any(json.loads(line).get("dream_id") == dream_id for line in reflux.read_text(encoding="utf-8").splitlines() if line.strip()):
                _result_event(data_base, run_id, "dream.confirm.failed", dream_id=dream_id, verdict=body["verdict"], error="already_confirmed")
                raise _error(409, "already_confirmed", "该 dream_id 已确认过")
            argv = [py, "-m", "dreamlayer", "confirm", dream_id, body["verdict"], "--data-dir", str(data)]
            try:
                stdout, _ = _run_cli(argv, home)
            except HTTPException as exc:
                _result_event(data_base, run_id, "dream.confirm.failed", dream_id=dream_id, verdict=body["verdict"], error=exc.detail.get("code", "cli_failed") if isinstance(exc.detail, dict) else "cli_failed")
                raise
            done = _result_event(data_base, run_id, "dream.confirm.completed", dream_id=dream_id, verdict=body["verdict"])
        return {"ok": True, "seq": done["seq"], "dream_id": dream_id, "verdict": body["verdict"], "message": "已登记人工确认"}

    return api
