"""Free-channel discovery/adoption and Kilo dispatch: entirely offline."""
import importlib
import io
import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.router import Provider, Router, load_providers

KILO_BASE = "https://api.kilo.ai/api/gateway"


class Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, *args):
        return json.dumps(self.body).encode()


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected real network request")
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)
    monkeypatch.setenv("AGENT_TREE_DATA", str(tmp_path))
    monkeypatch.setenv("AGENT_TREE_CONFIG", str(tmp_path / "missing.yaml"))


@pytest.fixture
def channels():
    # Resolve in the test body so an absent implementation is an assertion failure.
    class Channels:
        def __getattr__(self, name):
            assert importlib.util.find_spec("app.free_channels") is not None, "free-channel module missing"
            return getattr(importlib.import_module("app.free_channels"), name)
    if importlib.util.find_spec("app.free_channels") is None:
        return Channels()
    return importlib.import_module("app.free_channels")


def client_for(channels, tmp_path):
    app = FastAPI()
    app.include_router(channels.make_router(str(tmp_path)))
    return TestClient(app)


def listing(monkeypatch, channels, rows):
    calls = []

    def fake_open(req, timeout):
        calls.append(req)
        return Response({"data": rows})

    monkeypatch.setattr(channels, "_open_catalog", fake_open)
    return calls


def test_catalog_strict_free_filter_dedupe_and_no_auth(channels, tmp_path, monkeypatch):
    calls = listing(monkeypatch, channels, [
        {"id": " vendor/a ", "name": "Model A", "isFree": True},
        {"id": "vendor/a", "isFree": True},
        {"id": "zero-priced", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "truthy", "isFree": 1}, {"id": "string", "isFree": "true"},
        {"id": "paid", "isFree": False}, {"id": "  ", "isFree": True},
        {"id": 12, "isFree": True}, None,
    ])
    with client_for(channels, tmp_path) as client:
        result = client.get("/api/free-channels/catalog")
    assert result.status_code == 200
    data = result.json()
    assert data["status"] == "discovered" and data["tested"] is False
    assert data["endpoint"] == KILO_BASE
    assert [m["id"] for m in data["models"]] == ["vendor/a"]
    model = data["models"][0]
    assert model["name"] == "Model A" and model["tested"] is False
    assert model["price_in"] == model["price_out"] == model["price_cache"] == 0
    assert model["price_source"] == "isFree"
    assert calls[0].full_url == KILO_BASE + "/models"
    headers = {k.lower(): v for k, v in calls[0].header_items()}
    assert "authorization" not in headers and headers["accept"] == "application/json"
    assert headers["user-agent"] == "dsh-our-free-model"
    assert not (tmp_path / "providers.json").exists()


def test_catalog_cache_expires_and_refresh_is_explicit(channels, tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(channels.time, "monotonic", lambda: now[0])
    calls = listing(monkeypatch, channels, [{"id": "a", "isFree": True}])
    with client_for(channels, tmp_path) as client:
        assert not calls  # constructing router never discovers in background
        assert client.get("/api/free-channels/catalog").json()["cached"] is False
        assert client.get("/api/free-channels/catalog").json()["cached"] is True
        assert len(calls) == 1
        now[0] += channels.CACHE_TTL_S + 1
        client.get("/api/free-channels/catalog")
        assert len(calls) == 2
        client.get("/api/free-channels/catalog?refresh=true")
        assert len(calls) == 3


@pytest.mark.parametrize("status,kind", [
    (404, "unavailable"), (429, "throttled"), (451, "region-blocked"),
    (503, "unknown"), (401, "unknown"), (403, "unknown"),
])
def test_catalog_http_failure_is_not_success_or_working(channels, tmp_path, monkeypatch, status, kind):
    def fail(req, timeout):
        raise urllib.error.HTTPError(req.full_url, status, "upstream error", {}, io.BytesIO())
    monkeypatch.setattr(channels, "_open_catalog", fail)
    with client_for(channels, tmp_path) as client:
        response = client.get("/api/free-channels/catalog")
        assert response.status_code == 502
        data = response.json()
        assert data["status"] == data["error"]["kind"] == kind
        assert data["error"]["http_status"] == status
        assert data["models"] == [] and data["tested"] is False
        assert client.post("/api/free-channels/adopt", json={"ids": ["a"]}).status_code == 502
    assert not (tmp_path / "providers.json").exists()


@pytest.mark.parametrize("payload", [{"error": "bad"}, {"data": {}}, [], {"data": None}])
def test_malformed_catalog_is_unknown(channels, tmp_path, monkeypatch, payload):
    monkeypatch.setattr(channels, "_open_catalog", lambda req, timeout: Response(payload))
    with client_for(channels, tmp_path) as client:
        response = client.get("/api/free-channels/catalog")
    assert response.status_code == 502
    assert response.json()["status"] == "unknown"


def test_timeout_is_unknown_not_model_unavailable(channels, tmp_path, monkeypatch):
    def fail(req, timeout):
        raise TimeoutError("timed out")
    monkeypatch.setattr(channels, "_open_catalog", fail)
    with client_for(channels, tmp_path) as client:
        response = client.get("/api/free-channels/catalog")
    assert response.status_code == 502 and response.json()["status"] == "unknown"
    assert response.json()["models"] == [] and response.json()["tested"] is False


def test_network_failure_is_unknown_not_model_unavailable(channels, tmp_path, monkeypatch):
    def fail(req, timeout):
        raise urllib.error.URLError("offline")
    monkeypatch.setattr(channels, "_open_catalog", fail)
    with client_for(channels, tmp_path) as client:
        response = client.get("/api/free-channels/catalog")
    assert response.status_code == 502
    assert response.json()["status"] == "unknown" and response.json()["models"] == []


def test_empty_verified_listing_is_success_without_phantom_models(channels, tmp_path, monkeypatch):
    listing(monkeypatch, channels, [{"id": "paid", "isFree": False}])
    with client_for(channels, tmp_path) as client:
        response = client.get("/api/free-channels/catalog")
    assert response.status_code == 200 and response.json()["models"] == []


@pytest.mark.parametrize("body", [{"ids": []}, {}, {"ids": [""]}, {"ids": [1]},
                                    {"ids": ["a"], "base_url": "https://evil.test"}])
def test_adopt_requires_explicit_valid_selection(channels, tmp_path, body):
    with client_for(channels, tmp_path) as client:
        assert client.post("/api/free-channels/adopt", json=body).status_code == 422
    assert not (tmp_path / "providers.json").exists()


def test_adopt_only_server_verified_models_and_all_or_nothing(channels, tmp_path, monkeypatch):
    listing(monkeypatch, channels, [{"id": "a", "isFree": True}, {"id": "paid"}])
    with client_for(channels, tmp_path) as client:
        response = client.post("/api/free-channels/adopt", json={"ids": ["a", "paid"]})
    assert response.status_code == 400
    assert not (tmp_path / "providers.json").exists()


def test_adopt_idempotent_preserves_existing_and_deleted(channels, tmp_path, monkeypatch):
    listing(monkeypatch, channels, [{"id": mid, "isFree": True} for mid in ("a", "b", "c", "d")])
    before = {
        "mine": {"base_url": "https://mine.test", "api_key": "keep", "tier": "heavy"},
        "Kilo·b": {"deleted": True},
        "custom-kilo": {"base_url": KILO_BASE, "model": "c", "tier": "heavy", "api_key": "keep"},
        "Kilo·d": {"base_url": "https://mine.test", "model": "different"},
    }
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(before), encoding="utf-8")
    with client_for(channels, tmp_path) as client:
        first = client.post("/api/free-channels/adopt", json={"ids": ["a", "a", "b", "c", "d"]})
        assert first.status_code == 200
        assert first.json()["created"] == ["Kilo·a"]
        assert set(first.json()["skipped_existing"]) == {"b", "c", "d"}
        second = client.post("/api/free-channels/adopt", json={"ids": ["a"]})
        assert second.json()["created"] == []
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert {key: saved[key] for key in before} == before
    assert saved["Kilo·a"]["api"] == "kilo"
    assert saved["Kilo·a"]["price_source"] == "isFree"
    assert saved["Kilo·a"]["tested"] is False
    providers = load_providers(str(tmp_path / "missing.yaml"))
    assert providers["Kilo·a"].usable and providers["Kilo·a"].price_in == 0
    assert not list(tmp_path.glob("*.tmp"))


def test_adopt_preserves_config_yaml_provider(channels, tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("providers:\n  Kilo·a:\n    model: a\n    base_url: https://mine.test\n", encoding="utf-8")
    monkeypatch.setattr(channels, "DEFAULT_CONFIG", str(tmp_path / "unused.yaml"))
    monkeypatch.setenv("AGENT_TREE_CONFIG", str(cfg))
    listing(monkeypatch, channels, [{"id": "a", "isFree": True}])
    with client_for(channels, tmp_path) as client:
        response = client.post("/api/free-channels/adopt", json={"ids": ["a"]})
    assert response.json()["created"] == []
    assert not (tmp_path / "providers.json").exists()


def test_failed_refresh_invalidates_cached_adoption(channels, tmp_path, monkeypatch):
    listing(monkeypatch, channels, [{"id": "a", "isFree": True}])
    with client_for(channels, tmp_path) as client:
        client.get("/api/free-channels/catalog")
        def fail(req, timeout):
            raise TimeoutError("offline")
        monkeypatch.setattr(channels, "_open_catalog", fail)
        assert client.get("/api/free-channels/catalog?refresh=true").status_code == 502
        assert client.post("/api/free-channels/adopt", json={"ids": ["a"]}).status_code == 502
    assert not (tmp_path / "providers.json").exists()


def test_adopt_corrupt_storage_never_overwrites(channels, tmp_path, monkeypatch):
    listing(monkeypatch, channels, [{"id": "a", "isFree": True}])
    path = tmp_path / "providers.json"
    path.write_text("broken", encoding="utf-8")
    with client_for(channels, tmp_path) as client:
        assert client.post("/api/free-channels/adopt", json={"ids": ["a"]}).status_code == 409
    assert path.read_text(encoding="utf-8") == "broken"


def test_atomic_replace_failure_leaves_original(channels, tmp_path, monkeypatch):
    listing(monkeypatch, channels, [{"id": "a", "isFree": True}])
    path = tmp_path / "providers.json"
    path.write_text('{"old": {"deleted": true}}', encoding="utf-8")
    original = path.read_bytes()
    def fail(*args):
        raise OSError("disk unavailable")
    monkeypatch.setattr(channels.os, "replace", fail)
    with client_for(channels, tmp_path) as client:
        assert client.post("/api/free-channels/adopt", json={"ids": ["a"]}).status_code == 500
    assert path.read_bytes() == original and not list(tmp_path.glob("*.tmp"))


def test_concurrent_adoption_merges_both_selections(channels, tmp_path, monkeypatch):
    listing(monkeypatch, channels, [{"id": mid, "isFree": True} for mid in ("a", "b")])
    with client_for(channels, tmp_path) as client:
        client.get("/api/free-channels/catalog")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda mid: client.post("/api/free-channels/adopt", json={"ids": [mid]}), ("a", "b")))
    assert all(response.status_code == 200 for response in results)
    assert set(json.loads((tmp_path / "providers.json").read_text(encoding="utf-8"))) == {"Kilo·a", "Kilo·b"}


def test_catalog_redirects_are_denied(channels):
    req = urllib.request.Request(KILO_BASE + "/models")
    with pytest.raises(urllib.error.HTTPError):
        channels._NoRedirect().redirect_request(req, None, 302, "redirect", {}, "https://evil.test/models")


@pytest.mark.parametrize("method", ["call", "chat"])
def test_trusted_kilo_no_auth_dispatch(monkeypatch, method):
    captured = []
    def fake(req, timeout):
        captured.append(req)
        return Response({"choices": [{"message": {"content": "ok"}}]})
    from app import router as router_mod
    monkeypatch.setattr(router_mod, "kilo_urlopen", fake, raising=False)
    p = Provider("kilo", KILO_BASE, "", "vendor/a", api="kilo", tier="light")
    assert p.usable
    router = Router({p.name: p})
    assert router.pick(None, "planner", "light") is p
    assert router.pick(None, "reviewer", "light") is p
    output = router.call(p, "s", "u") if method == "call" else router.chat(p, [{"role": "user", "content": "u"}])
    assert output == "ok"
    assert captured[0].full_url == KILO_BASE + "/chat/completions"
    assert "authorization" not in {k.lower() for k, _ in captured[0].header_items()}


@pytest.mark.parametrize("base", [
    "https://api.kilo.ai.evil.test/api/gateway", "https://api.kilo.ai@evil.test/api/gateway",
    "http://api.kilo.ai/api/gateway", "https://api.kilo.ai/api/other",
    KILO_BASE + "?redirect=evil", KILO_BASE + "#fragment", KILO_BASE + "/../other",
    "https://api.kilo.ai:443/api/gateway",
])
@pytest.mark.parametrize("method", ["call", "chat"])
def test_kilo_lookalike_denied_before_dispatch(base, method):
    p = Provider("bad", base, "", "a", api="kilo")
    assert not p.usable
    r = Router({p.name: p})
    with pytest.raises(ValueError, match="Kilo"):
        if method == "call":
            r.call(p, "s", "u")
        else:
            r.chat(p, [{"role": "user", "content": "u"}])


@pytest.mark.parametrize("api,base,key,usable", [
    ("openai", KILO_BASE, "", False), ("openai", "https://mine.test", "", False),
    ("openai", "https://mine.test", "key", True),
    ("kilo", "https://evil.test", "key", False),
])
def test_no_auth_exception_never_applies_to_other_gateways(api, base, key, usable):
    assert Provider("p", base, key, "a", api=api).usable is usable


def test_openai_auth_unchanged_even_on_kilo_host(monkeypatch):
    captured = []
    def fake(req, timeout):
        captured.append(req)
        return Response({"choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    p = Provider("keyed", KILO_BASE, "key", "a")
    assert Router({p.name: p}).call(p, "s", "u") == "ok"
    assert dict(captured[0].header_items())["Authorization"] == "Bearer key"
