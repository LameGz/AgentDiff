import pytest
"""路由层单测: tier 分档 / CLI 只当 worker(H2 红线) / Jev 输出解析。零网络。"""

from app.orchestrator import parse_jev
from app.router import Provider, Router


def _prov(name, role="worker", tier="mid", kind="api", key="k"):
    return Provider(name=name, base_url="http://x", api_key=key if kind == "api" else "",
                    model="m", role=role, tier=tier, kind=kind,
                    cmd="run-x" if kind == "cli" else "")


def _router(*provs):
    return Router({p.name: p for p in provs})


# ── tier 分档 ─────────────────────────────────────────────

def test_pick_tier_nearest_match():
    r = _router(_prov("w-light", tier="light"), _prov("w-heavy", tier="heavy"))
    assert r.pick(None, "worker", "heavy").name == "w-heavy"
    assert r.pick(None, "worker", "light").name == "w-light"


def test_pick_tier_falls_to_nearest_when_exact_missing():
    r = _router(_prov("w-light", tier="light"))
    # 没有 heavy 可用时取距离最近的(这里只有 light)
    assert r.pick(None, "worker", "heavy").name == "w-light"


def test_pick_without_tier_keeps_config_order():
    r = _router(_prov("first", tier="heavy"), _prov("second", tier="light"))
    assert r.pick(None, "worker").name == "first"


def test_pick_explicit_provider_wins_over_tier():
    r = _router(_prov("pinned", tier="light"), _prov("w-heavy", tier="heavy"))
    assert r.pick("pinned", "worker", "heavy").name == "pinned"


def test_pick_ignores_provider_role():
    # 角色由主脑编排决定: provider 只声明 tier/价格, planner 步骤照挑 worker 池
    r = _router(_prov("only-worker", role="worker", tier="mid"))
    assert r.pick(None, "planner", "heavy").name == "only-worker"


def test_pick_never_grabs_image_provider():
    # 文本步骤永不挑中出图模态(即使它可用且同档)
    img = _prov("image-gen", role="worker", tier="mid")
    from app.router import Provider
    img.kind = "image"
    r = _router(_prov("text-mid", tier="mid"), img)
    assert r.pick(None, "worker", "mid").name == "text-mid"


# ── H2 红线: CLI 执行器只承担 worker ──────────────────────

def test_cli_never_serves_planner():
    r = _router(_prov("exec", kind="cli"))
    try:
        r.pick(None, "planner")
    except RuntimeError as exc:
        assert "CLI" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("planner 静默落到了 CLI 执行器")


def test_cli_never_serves_reviewer():
    r = _router(_prov("exec", kind="cli"))
    try:
        r.pick(None, "reviewer")
    except RuntimeError:
        pass
    else:  # pragma: no cover
        raise AssertionError("reviewer 静默落到了 CLI 执行器")


def test_cli_serves_worker():
    r = _router(_prov("exec", kind="cli"))
    assert r.pick(None, "worker").name == "exec"


def test_cli_explicit_request_honored():
    # 显式指定仍遵守角色约束; worker 可选 CLI。
    r = _router(_prov("exec", kind="cli"), _prov("api-p", role="planner"))
    assert r.pick("exec", "worker").name == "exec"
    with pytest.raises(RuntimeError, match='CLI'):
        r.pick("exec", "planner")


def test_api_missing_keys_are_unusable():
    r = _router(_prov("no-key", key=""), _prov("exec", kind="cli"))
    assert r.pick(None, "worker").name == "exec"  # 无 key 的 API 被跳过


# ── Jev 输出解析 ──────────────────────────────────────────

def test_parse_jev_valid():
    diff, reason, conf = parse_jev(
        '前言 {"difficulty":"heavy","confidence":0.92,"reason":"跨模块架构"} 后记')
    assert diff == "heavy" and "跨模块" in reason and conf == 0.92


def test_parse_jev_garbage_defaults_mid_zero_conf():
    assert parse_jev("这不是 JSON") == ("mid", "研判输出无法解析,按 mid 处理", 0.0)
    assert parse_jev("")[0] == "mid"


def test_parse_jev_unknown_difficulty_defaults_mid():
    assert parse_jev('{"difficulty":"extreme","confidence":0.9}')[0] == "mid"


def test_parse_jev_missing_confidence_is_uncertain():
    # 不写置信度 = 违约 = 不可全信 → 低于重判线,触发升档重判
    assert parse_jev('{"difficulty":"light"}')[2] < 0.7


# ── fork 错误分类(retry-or-stop,纯代码)────────────────────

def test_classify_error_three_routes():
    from app.orchestrator import classify_error
    assert classify_error(TimeoutError("timed out")) == "transient"
    assert classify_error(RuntimeError("429 rate limit")) == "transient"
    assert classify_error(RuntimeError("连接超时,请稍后重试")) == "transient"
    assert classify_error(RuntimeError("401 unauthorized: invalid api key")) == "fatal"
    assert classify_error(RuntimeError("model not found: glm-9.9")) == "fatal"
    assert classify_error(RuntimeError("空返回")) == "quality"
    assert classify_error(RuntimeError("乱七八糟的错误")) == "quality"


# ── 出图层(kind=image) ────────────────────────────────────

def test_image_markdown_url_response():
    from app.router import image_markdown
    md = image_markdown({"data": [{"url": "https://x/img.png"}]}, "p")
    assert md == "![image](https://x/img.png)"


def test_image_markdown_b64_saved_to_disk(tmp_path, monkeypatch):
    import base64
    from app.router import image_markdown
    monkeypatch.setenv("AGENT_TREE_DATA", str(tmp_path))
    png = base64.b64encode(b"\x89PNG-fake").decode()
    md = image_markdown({"data": [{"b64_json": png}]}, "p")
    assert md.startswith("![image](/data/images/")
    saved = list((tmp_path / "images").glob("*.png"))
    assert len(saved) == 1 and saved[0].read_bytes() == b"\x89PNG-fake"


def test_image_markdown_bad_responses(tmp_path, monkeypatch):
    import pytest
    from app.router import image_markdown
    monkeypatch.setenv("AGENT_TREE_DATA", str(tmp_path))
    with pytest.raises(RuntimeError):
        image_markdown({}, "p")
    with pytest.raises(RuntimeError):
        image_markdown({"data": [{}]}, "p")
    with pytest.raises(RuntimeError):
        image_markdown({"data": [{"b64_json": "!!not-b64!!"}]}, "p")


def test_config_image_provider_loads():
    from app.router import load_providers
    ps = load_providers("config.yaml")
    img = ps.get("image-gen")
    assert img is not None and img.kind == "image"
    assert not img.usable  # ZAI_API_KEY 未注入测试环境 → 不可用(配置本身合法)


# ── 用户自建技能库(新建/分类/删除) ─────────────────────────

def test_make_skill_and_persist(tmp_path):
    from app import skills as skills_mod
    base = str(tmp_path / "data")
    entry = skills_mod.make_skill("我的出图风", "绘画", "pack",
                                  "插画风格规范", "出图时遵守: 水彩风, 暖光。")
    reg = skills_mod.load_skills(base)
    reg[entry["id"]] = entry
    skills_mod.save_skills(base, reg)
    reg2 = skills_mod.load_skills(base)
    assert reg2[entry["id"]]["mode"] == "pack"
    assert "水彩" in reg2[entry["id"]]["triggers"][0] or entry["triggers"]


def test_delete_seed_skill_tombstone(tmp_path):
    from app import skills as skills_mod
    base = str(tmp_path / "data")
    reg = skills_mod.load_skills(base)  # 首载生成种子
    sid = "frontend"
    reg[sid] = {"id": sid, "deleted": True}
    skills_mod.save_skills(base, reg)
    reg2 = skills_mod.load_skills(base)  # 种子合并不得复活
    assert reg2[sid].get("deleted") is True
    cats = skills_mod.categorized(reg2)
    assert not any(it["id"] == sid for c in cats for it in c["items"])


def test_user_cats_persist_and_order(tmp_path):
    from app import skills as skills_mod
    base = str(tmp_path / "data")
    skills_mod.save_user_cats(base, ["绘画", "剪辑"])
    assert skills_mod.load_user_cats(base) == ["绘画", "剪辑"]
    reg = {"a": {"id": "a", "name": "A", "cat": "绘画"},
           "b": {"id": "b", "name": "B", "cat": "规划"}}
    cats = skills_mod.categorized(reg, skills_mod.load_user_cats(base))
    order = [c["cat"] for c in cats]
    assert order.index("规划") < order.index("绘画")  # 内置类在前,用户类按插入序随后


def test_make_skill_empty_body_rejected():
    from app import skills as skills_mod
    import pytest
    with pytest.raises(ValueError):
        skills_mod.make_skill("空技能", "自定义", "call", "", "  ")


# ── 模型超市: 探测/知识表/成本自洽/Jev key ─────────────────

def test_match_model_catalog():
    from app.router import match_model
    e = match_model("kimi-k2-turbo")
    assert e["family"] == "Kimi" and "长上下文" in e["strengths"]
    e2 = match_model("deepseek-reasoner-v2")
    assert e2["strengths"].startswith("深度推理")
    assert match_model("mystery-model-9000")["family"] == "未知"


def test_probe_models_parses_and_attaches_catalog(monkeypatch):
    import io
    from app import router as r
    fake = {"data": [{"id": "kimi-k2"}, {"id": "glm-5.3-flash"}, {"id": "llama-q4"}]}
    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return __import__("json").dumps(fake).encode()
    monkeypatch.setattr(r.urllib.request, "urlopen", lambda req, timeout: R())
    out = r.probe_models("http://x/v1", "sk-test")
    by = {m["id"]: m for m in out}
    assert by["kimi-k2"]["family"] == "Kimi"
    assert by["glm-5.3-flash"]["price_out"] == 0  # unpriced API response must not inherit a family tariff
    assert by["llama-q4"]["family"] == "未知"


def test_pick_prefers_cheaper_on_tie(tmp_path):
    from app.router import Provider, Router
    a = Provider(name="贵", base_url="x", api_key="k", model="m", role="worker",
                 tier="mid", price_in=5.0, price_out=20.0)
    b = Provider(name="便宜", base_url="x", api_key="k", model="m", role="worker",
                 tier="mid", price_in=0.27, price_out=1.1)
    r = Router({"贵": a, "便宜": b})
    assert r.pick(None, "worker", "mid").name == "便宜"  # 同档低价优先


def test_jev_key_file_roundtrip(tmp_path, monkeypatch):
    import json as _json
    from app.jev import JevClient
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    base = tmp_path / "data"
    base.mkdir()
    c = JevClient(data_base=str(base))
    assert not c.available()
    (base / "jev.json").write_text('{"api_key":"vck_123"}', encoding="utf-8")
    c2 = JevClient(data_base=str(base))
    assert c2.available() and c2.api_key == "vck_123"


# ── Anthropic 方言(/v1/messages) ──────────────────────────

def test_call_anthropic_request_format(monkeypatch):
    """x-api-key+version 头 / system 顶层 / max_tokens 必填 / content[] 解析 / usage 映射。"""
    import json as _json
    from app.router import Provider, Router
    captured = {}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            return _json.dumps({
                "content": [{"type": "text", "text": "你好"},
                            {"type": "text", "text": "!"}],
                "usage": {"input_tokens": 120, "output_tokens": 45,
                          "cache_read_input_tokens": 60}}).encode()

    def fake_urlopen(req, timeout):
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        captured["body"] = _json.loads(req.data.decode())
        return R()
    from app import router as rmod
    monkeypatch.setattr(rmod.urllib.request, "urlopen", fake_urlopen)

    p = Provider(name="claude", base_url="https://api.anthropic.com", api_key="sk-ant-x",
                 model="claude-sonnet-4-5", api="anthropic", max_tokens=1024,
                 temperature=0.4, effort="medium")
    out = Router({"claude": p}).call(p, "你是审查员", "审查这段")
    assert out == "你好!"

    assert captured["url"].endswith("/v1/messages")
    hdrs = {k.lower(): v for k, v in captured["headers"].items()}
    assert hdrs["x-api-key"] == "sk-ant-x" and hdrs["anthropic-version"] == "2023-06-01"
    assert "authorization" not in hdrs
    b = captured["body"]
    assert b["system"] == "你是审查员"                      # system 顶层,不在 messages
    assert b["max_tokens"] >= 4000 + 1000                   # effort=medium → thinking budget
    assert b["thinking"]["budget_tokens"] == 4000
    assert "temperature" not in b                           # thinking 与 temperature 互斥
    assert b["messages"] == [{"role": "user", "content": "审查这段"}]


def test_call_anthropic_no_effort_plain(monkeypatch):
    """不配 effort → 不带 thinking, temperature 正常, base 带 /v1 也兼容。"""
    import json as _json
    from app.router import Provider, Router
    captured = {}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            return _json.dumps({"content": [{"type": "text", "text": "ok"}],
                                "usage": {"input_tokens": 10, "output_tokens": 2}}).encode()

    def fake_urlopen(req, timeout):
        captured["url"] = req.full_url
        captured["body"] = _json.loads(req.data.decode())
        return R()
    from app import router as rmod
    monkeypatch.setattr(rmod.urllib.request, "urlopen", fake_urlopen)

    p = Provider(name="c", base_url="https://api.anthropic.com/v1", api_key="k",
                 model="claude-haiku-4-5", api="anthropic")
    assert Router({"c": p}).call(p, "s", "u") == "ok"
    assert captured["url"].endswith("/v1/messages")         # /v1 结尾不重复
    assert captured["body"]["temperature"] == p.temperature
    assert "thinking" not in captured["body"]


def test_probe_anthropic_models(monkeypatch):
    from app import router as r
    captured = {}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            return __import__("json").dumps(
                {"data": [{"id": "claude-sonnet-4-5", "display_name": "Sonnet"}]}).encode()

    def fake_urlopen(req, timeout):
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        return R()
    monkeypatch.setattr(r.urllib.request, "urlopen", fake_urlopen)
    out = r.probe_models("https://api.anthropic.com/v1", "sk-ant-x", api="anthropic")
    assert out[0]["id"] == "claude-sonnet-4-5"
    assert out[0]["family"] == "Anthropic"
    hdrs = {k.lower(): v for k, v in captured["headers"].items()}
    assert hdrs["x-api-key"] == "sk-ant-x"
    assert captured["url"].endswith("/v1/models?limit=100")


def test_openai_dialect_untouched(monkeypatch):
    """openai 方言保持 Bearer + chat/completions + choices 解析。"""
    import json as _json
    from app.router import Provider, Router
    captured = {}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            return _json.dumps({"choices": [{"message": {"content": "ok"}}],
                                "usage": {"prompt_tokens": 5, "completion_tokens": 2}}).encode()

    def fake_urlopen(req, timeout):
        captured["headers"] = dict(req.header_items())
        captured["url"] = req.full_url
        return R()
    from app import router as rmod
    monkeypatch.setattr(rmod.urllib.request, "urlopen", fake_urlopen)

    p = Provider(name="g", base_url="http://x/v1", api_key="sk-1", model="m")
    assert Router({"g": p}).call(p, "s", "u") == "ok"
    hdrs = {k.lower(): v for k, v in captured["headers"].items()}
    assert hdrs["authorization"] == "Bearer sk-1"
    assert captured["url"].endswith("/chat/completions")


def test_extra_body_passthrough(monkeypatch):
    """各家私有参数(智谱 thinking.type 等)经 extra 原样透传进 payload。"""
    import json as _json
    from app.router import Provider, Router
    captured = {}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            return _json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()

    def fake_urlopen(req, timeout):
        captured["body"] = _json.loads(req.data.decode())
        return R()
    from app import router as rmod
    monkeypatch.setattr(rmod.urllib.request, "urlopen", fake_urlopen)

    p = Provider(name="glm", base_url="http://x/v1", api_key="k", model="glm-5.3",
                 extra={"thinking": {"type": "enabled"}})
    Router({"glm": p}).call(p, "s", "u")
    assert captured["body"]["thinking"] == {"type": "enabled"}
    assert "reasoning_effort" not in captured["body"]  # 没配 effort 就不发 OpenAI 字段


def test_load_providers_reads_extra(tmp_path):
    from app.router import load_providers
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        "providers:\n  glm:\n    base_url: http://x\n    key_env: K\n    model: m\n"
    "    extra:\n      thinking:\n        type: enabled\n", encoding="utf-8")
    p = load_providers(str(cfg))["glm"]
    assert p.extra == {"thinking": {"type": "enabled"}}


# ── 部署引导: health / setup / 无 key 拦截 ─────────────────

def test_setup_reports_missing_keys(tmp_path, monkeypatch):
    from app import server as srv
    import json as _json
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        "providers:\n  a:\n    base_url: http://x\n    key_env: KEY_A\n    model: m\n"
    "  b:\n    base_url: http://y\n    key_env: KEY_B\n    model: m\n", encoding="utf-8")
    monkeypatch.setattr(srv, "CONFIG_PATH", str(cfg))
    monkeypatch.setattr(srv, "DATA_BASE", str(tmp_path / "data"))
    for k in ("KEY_A", "KEY_B"):
        monkeypatch.delenv(k, raising=False)
    st = srv.setup_status()
    assert st["ready"] is False
    assert set(st["missing_keys"]) == {"KEY_A", "KEY_B"}
    assert "缺模型 key" in st["hint"]
    monkeypatch.setenv("KEY_A", "k")
    st2 = srv.setup_status()
    assert st2["missing_keys"] == ["KEY_B"]


def test_run_rejected_without_any_key(tmp_path, monkeypatch):
    """前置拦截: 一个 key 都没配, /api/run 返回 400+指引, 而不是跑到研判才失败。"""
    from fastapi import HTTPException
    from app import server as srv
    cfg = tmp_path / "c.yaml"
    cfg.write_text("providers:\n  a:\n    base_url: http://x\n    key_env: KA\n    model: m\n",
                   encoding="utf-8")
    monkeypatch.setattr(srv, "CONFIG_PATH", str(cfg))
    monkeypatch.delenv("KA", raising=False)
    with pytest.raises(HTTPException) as ei:
        srv.start_run({"requirement": "需求"})
    assert ei.value.status_code == 400
    assert "/api/setup" in ei.value.detail
    assert "key" in ei.value.detail
