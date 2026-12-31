"""Minimal, stdlib-only, SSRF-hardened API client for explicit `--provider` semantic comparison.

Default AgentDiff operation is 100% offline. This module is only invoked when the
CLI user explicitly passes `--provider <name>` to `agentdiff team compare`.

Configuration file (JSON, default `<user_home>/providers.json`, override with
`AGENTDIFF_PROVIDERS` or `AGENTDIFF_CONFIG`):
  {
    "providers": {
      "my-api": {
        "base_url": "https://api.example.com/v1",
        "model": "model-id",
        "key_env": "MY_API_KEY",
        "api": "openai"
      }
    }
  }
Flat `{name: spec}` JSON objects are also accepted.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from . import USER_AGENT
from .env import setting
from .paths import user_home

_MAX_RESPONSE_BYTES = 512 * 1024
_TIMEOUT_S = 90
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Redirect denied", headers, fp)


def _valid_base_url(url: str) -> str:
    error = "API base_url 必须使用 https（或本机 loopback http），不能含凭据、查询或片段"
    if not isinstance(url, str) or re.search(r"[\x00-\x20\x7f\\?#]", url):
        raise ValueError(error)
    try:
        parsed = urllib.parse.urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise ValueError(error) from None
    if not host or port == 0 or parsed.scheme not in ("http", "https"):
        raise ValueError(error)
    # urllib's request parser unquotes the authority. Accept only a literal
    # host and optional numeric port, with no userinfo or bracket suffixes.
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    if (authority != parsed.netloc.lower() or "%" in host or not host.isascii()
            or (":" not in host and not re.fullmatch(r"[a-z0-9.-]+", host))
            or (parsed.scheme == "http" and host not in _LOOPBACK_HOSTS)):
        raise ValueError(error)
    return parsed.geturl().rstrip("/")


@dataclass(frozen=True)
class ApiProvider:
    name: str
    base_url: str = field(repr=False)
    api_key: str = field(repr=False)
    model: str
    api: str = "openai"  # openai | anthropic
    kind: str = "api"
    max_tokens: int = 4096

    @property
    def usable(self) -> bool:
        if (self.kind != "api" or self.api not in ("openai", "anthropic")
                or not isinstance(self.model, str) or not self.model.strip()
                or not isinstance(self.api_key, str) or not re.fullmatch(r"[!-~]+", self.api_key)):
            return False
        try:
            _valid_base_url(self.base_url)
            return True
        except ValueError:
            return False


def _config_path(explicit: str | None = None) -> Path:
    raw = explicit or setting("PROVIDERS") or setting("CONFIG")
    if raw:
        return Path(raw).expanduser()
    return Path(user_home()) / "providers.json"


def _load_raw(path: Path) -> dict:
    if not path.is_file():
        return {}

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError("providers 配置顶层必须是对象")
    providers = data.get("providers", data)
    if not isinstance(providers, dict):
        raise ValueError("providers 必须是对象")
    return providers


def load_providers(config_path: str | None = None) -> dict[str, ApiProvider]:
    try:
        raw = _load_raw(_config_path(config_path))
    except (OSError, RuntimeError, ValueError):
        raise ValueError("无法读取 providers 配置，请使用 UTF-8 JSON") from None
    out: dict[str, ApiProvider] = {}
    for name, spec in raw.items():
        if not isinstance(name, str) or not isinstance(spec, dict) or spec.get("deleted"):
            continue
        if any(not isinstance(spec.get(k, ""), str)
               for k in ("kind", "api", "key_env", "api_key", "base_url", "model")):
            continue
        api = spec.get("api", "openai").strip().lower()
        if spec.get("kind", "api").strip().lower() != "api" or api not in ("openai", "anthropic"):
            continue
        key_env = spec.get("key_env", "").strip()
        key = os.environ.get(key_env, "") if key_env else spec.get("api_key", "")
        try:
            max_tokens = int(spec.get("max_tokens", 4096))
        except (TypeError, ValueError, OverflowError):
            continue
        out[name] = ApiProvider(
            name=name,
            base_url=spec.get("base_url", ""),
            api_key=key.strip(),
            model=spec.get("model", "").strip(),
            api=api,
            max_tokens=max(256, min(32768, max_tokens)),
        )
    return out


_SAFE_ERROR_PREFIXES = (
    "API 请求失败",
    "API 请求超时",
    "API 网络连接失败",
    "API 响应过大",
    "API 响应不是有效 UTF-8 JSON",
    "API 返回空内容",
)


def call_api(provider: ApiProvider, system: str, user: str, timeout: float = _TIMEOUT_S) -> str:
    """Single read-only API call with strict URL validation and no redirect following."""
    if not isinstance(provider, ApiProvider) or not provider.usable:
        raise ValueError("无效或不可用的 API provider")
    try:
        return _request(provider, system, user, timeout)
    except urllib.error.HTTPError as exc:
        code = exc.code if isinstance(getattr(exc, "code", None), int) else 0
        raise ValueError(f"API 请求失败（HTTP {code}）") from None
    except (TimeoutError, socket.timeout):
        raise ValueError("API 请求超时") from None
    except urllib.error.URLError:
        raise ValueError("API 网络连接失败") from None
    except (json.JSONDecodeError, UnicodeError):
        raise ValueError("API 响应不是有效 UTF-8 JSON") from None
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith(_SAFE_ERROR_PREFIXES):
            raise ValueError(msg) from None
        raise ValueError("API 请求失败或响应无效") from None
    except Exception:
        # Transport errors, response bodies and even header errors can contain keys.
        raise ValueError("API 请求失败或响应无效") from None


def _request(provider: ApiProvider, system: str, user: str, timeout: float) -> str:
    base = _valid_base_url(provider.base_url)
    if provider.api == "anthropic":
        if base.endswith("/v1"):
            base = base[:-3]
        url = base + "/v1/messages"
        payload = {
            "model": provider.model,
            "max_tokens": provider.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        headers = {
            "x-api-key": provider.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
    else:
        url = base + "/chat/completions"
        payload = {
            "model": provider.model,
            "max_tokens": provider.max_tokens,
            "temperature": 0.0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        headers = {
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    # Never send cleartext localhost traffic via an environment proxy.
    handlers = [_NoRedirect()]
    if base.startswith("http://"):
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(_MAX_RESPONSE_BYTES + 1)
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("API 响应过大")
    body = json.loads(raw.decode("utf-8"))
    if provider.api == "anthropic":
        text = "".join(
            block.get("text", "")
            for block in (body.get("content") or [])
            if isinstance(block, dict) and block.get("type") == "text"
        )
    else:
        choices = body.get("choices") or []
        msg = choices[0].get("message") if choices and isinstance(choices[0], dict) else {}
        text = (msg or {}).get("content") or ""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("API 返回空内容")
    return text
