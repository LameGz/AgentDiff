"""User-triggered, trusted free-channel discovery and explicit local adoption.

Kilo protocol verified against dsh-our-free-model (MIT), commit
7e3a1da5407a4206b2c672f6845ada3244fb300e: src/kilo.js and
src/catalog.js. Only literal isFree=true proves catalog pricing, never a
successful completion. OpenCode Zen remains on the existing executor/radar;
this module does not reproduce its fingerprint/session protocols.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Annotated

from .env import setting

import yaml
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .paths import DEFAULT_CONFIG
from .router import KILO_BASE_URL, _KiloNoRedirect, kilo_urlopen

CACHE_TTL_S = 300
MAX_MODELS = 256
MAX_CATALOG_BYTES = 2 * 1024 * 1024
_INSTALL_LOCK = threading.Lock()
_NoRedirect = _KiloNoRedirect
_HINT = (
    "目录已发现不代表调用已测试。公共网关可能有配额、限流或地区限制，不保证无限免费。"
    "接入后提示词会发送至 Kilo 及上游供应商；免费池可能记录输入用于改进服务，请勿发送敏感资料。"
    "OpenCode Zen 免费通道继续使用现有 OpenCode 执行器（仅 worker）。"
)


def _channels() -> list:
    """Kilo 拉取通道: 代理优先 + 直连兜底(出口可达性独立)。

    与 GitHub 导入的 _gh_channels 同序: AGENTDIFF_PROXY > https_proxy/
    HTTPS_PROXY > Windows 系统代理注册表; 都没有时仅直连。
    """
    proxy = (setting("PROXY")
             or os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY"))
    if not proxy and sys.platform == "win32":
        try:
            import winreg  # noqa: PLC0415 — 仅 Windows 探测
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
                if winreg.QueryValueEx(k, "ProxyEnable")[0] == 1:
                    server = str(winreg.QueryValueEx(k, "ProxyServer")[0] or "").strip()
                    if server and "=" not in server:
                        proxy = server if "://" in server else "http://" + server
        except Exception:  # noqa: BLE001 — 注册表读不到按无代理直连
            pass
    chans = []
    if proxy:
        chans.append(urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})))
    chans.append(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    return chans


def _open_catalog(req: urllib.request.Request, timeout: float):
    last: Exception | None = None
    for opener in _channels():
        try:
            return opener.open(req, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 — 单通道失败换下一通道
            last = exc
    raise last  # type: ignore[misc]


def _normalize(payload: object) -> list[dict]:
    if not isinstance(payload, dict) or payload.get("error") or not isinstance(payload.get("data"), list):
        raise ValueError("Kilo catalog has an unknown response shape")
    seen: set[str] = set()
    models = []
    for row in payload["data"]:
        if not isinstance(row, dict) or row.get("isFree") is not True:
            continue
        raw_id = row.get("id")
        if not isinstance(raw_id, str):
            continue
        mid = raw_id.strip()
        if not mid or len(mid) > 512 or mid in seen:
            continue
        seen.add(mid)
        name = row.get("name")
        models.append({
            "id": mid, "name": name.strip()[:200] if isinstance(name, str) and name.strip() else mid,
            "source": "kilo", "endpoint": KILO_BASE_URL,
            "status": "discovered", "tested": False,
            "price_in": 0.0, "price_out": 0.0, "price_cache": 0.0,
            "price_source": "isFree",
        })
        if len(models) == MAX_MODELS:
            break
    return models


def _catalog_result(models: list[dict], status: str = "discovered", error: dict | None = None) -> dict:
    return {"source": "kilo", "endpoint": KILO_BASE_URL,
            "catalog_url": KILO_BASE_URL + "/models", "status": status,
            "tested": False, "models": models, "cached": False,
            "cache_ttl_s": CACHE_TTL_S, "error": error, "hint": _HINT}


def _failure(exc: Exception) -> dict:
    status = exc.code if isinstance(exc, urllib.error.HTTPError) else None
    if status == 429:
        kind = "throttled"
    elif status == 451:
        kind = "region-blocked"
    elif status == 404:
        kind = "unavailable"  # the listing endpoint, not a model completion refusal
    else:
        kind = "unknown"  # network/5xx cannot establish model availability
    # Do not surface arbitrary upstream HTML, credentials, or pretend 403 means geo-blocked.
    message = f"Kilo 目录探测失败（HTTP {status}）" if status else "Kilo 目录探测失败或响应格式未知"
    return _catalog_result([], kind, {"kind": kind, "http_status": status, "message": message})


ModelId = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=512)]


class AdoptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[ModelId] = Field(min_length=1, max_length=MAX_MODELS)


def _read_overlay(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or any(not isinstance(spec, dict) for spec in data.values()):
            raise ValueError("invalid provider storage")
        return data
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "providers.json 无法读取；保留原文件，请先修复") from exc


def _configured() -> dict:
    """Read config.yaml without touching skills or an environment-selected overlay."""
    try:
        with open(setting("CONFIG", DEFAULT_CONFIG), encoding="utf-8") as fh:
            cfg = yaml.safe_load(fh) or {}
        providers = cfg.get("providers") or {}
        if not isinstance(providers, dict):
            raise ValueError("invalid providers")
        return providers
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError, yaml.YAMLError) as exc:
        raise HTTPException(409, "供应商配置无法读取；未修改本地配置") from exc


def _atomic_save(path: Path, providers: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         prefix="providers-", suffix=".tmp", dir=path.parent,
                                         delete=False) as fh:
            temporary = fh.name
            json.dump(providers, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def _adopt(data_base: str, ids: list[str]) -> dict:
    path = Path(data_base) / "providers.json"
    # Serialize our read/merge/replace sequence across router instances in this process.
    with _INSTALL_LOCK:
        old = _read_overlay(path)
        configured = _configured()
        existing = {**configured, **old}
        created, skipped = [], []
        for mid in ids:
            name = "Kilo·" + mid
            already_present = any(
                isinstance(spec, dict) and spec.get("base_url") in (KILO_BASE_URL, KILO_BASE_URL + "/")
                and spec.get("model") == mid for spec in existing.values())
            # Keep tombstones, name collisions, and user-tuned entries, including renamed ones.
            if name in existing or already_present:
                skipped.append(mid)
                continue
            old[name] = {"base_url": KILO_BASE_URL, "model": mid, "api": "kilo",
                         "kind": "api", "api_key": "", "role": "worker", "tier": "light",
                         "price_in": 0.0, "price_out": 0.0, "price_cache": 0.0,
                         "price_source": "isFree", "source": "kilo", "tested": False,
                         "effort": ""}
            created.append(name)
        if created:
            try:
                _atomic_save(path, old)
            except OSError as exc:
                raise HTTPException(500, "供应商配置保存失败；原文件已保留") from exc
    return {"ok": True, "created": created, "skipped_existing": skipped, "tested": False}


def make_router(data_base: str) -> APIRouter:
    """Mount with app.include_router(make_router(DATA_BASE)); no I/O until requested."""
    router = APIRouter(prefix="/api/free-channels", tags=["free-channels"])
    cache: dict = {"expires": 0.0, "data": None}
    lock = threading.Lock()

    def discover(refresh: bool = False) -> dict:
        with lock:
            if not refresh and cache["data"] is not None and time.monotonic() < cache["expires"]:
                return {**cache["data"], "cached": True}
            # A failed refresh must invalidate previously verified model IDs.
            cache.update(expires=0.0, data=None)
            try:
                req = urllib.request.Request(KILO_BASE_URL + "/models", headers={
                    "Accept": "application/json", "User-Agent": "dsh-our-free-model"})
                with _open_catalog(req, timeout=15) as response:
                    raw = response.read(MAX_CATALOG_BYTES + 1)
                if len(raw) > MAX_CATALOG_BYTES:
                    raise ValueError("Kilo catalog too large")
                result = _catalog_result(_normalize(json.loads(raw.decode("utf-8"))))
            except (OSError, ValueError, urllib.error.URLError) as exc:
                return _failure(exc)
            cache.update(expires=time.monotonic() + CACHE_TTL_S, data=result)
            return result

    @router.get("/catalog")
    def catalog(refresh: bool = False):
        result = discover(refresh)
        return JSONResponse(result, status_code=502 if result["error"] else 200)

    @router.post("/adopt")
    def adopt(body: AdoptRequest):
        result = discover()
        if result["error"]:
            return JSONResponse(result, status_code=502)
        ids = list(dict.fromkeys(body.ids))
        verified = {model["id"] for model in result["models"]}
        if any(mid not in verified for mid in ids):
            raise HTTPException(400, "仅可接入当前可信目录中明确标记 isFree 的模型；请重新探测")
        return _adopt(data_base, ids)

    return router
