"""Jev 决策模型客户端(app/jev.py)的离线单测: 伪造 urllib.request.urlopen, 全程零网络。

覆盖契约: choose_full 完整分布/险胜 margin、score 双响应形状、batch 多问题、
choose 向后兼容、无 key 与 urlopen 异常下的全线 fail-open、模型版本钉死。
"""
import importlib
import json
import os
import urllib.request

import pytest

from app import jev as jev_mod  # 一律经模块取属性(测试里会 reload, 保持引用一致)


@pytest.fixture(autouse=True)
def _no_jev_keys(monkeypatch):
    """清掉 Jev 的三个 key 环境变量: 本文件自洽, 不依赖 conftest 的 autouse 清理。"""
    for key in ("JEVMODEL_API_KEY", "JEV_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)


class _FakeResp:
    """最小 urlopen 应答: 支持 with 协议与 read()。"""

    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fake_urlopen(monkeypatch, payload=None, error=None, calls=None):
    """把 app.jev 实际调用的 urllib.request.urlopen 换成假货; calls 收集请求体。"""
    def fake(req, timeout=None):
        if calls is not None:
            calls.append(json.loads(req.data.decode()))
        if error is not None:
            raise error
        return _FakeResp(payload)
    monkeypatch.setattr(urllib.request, "urlopen", fake)


def _client():
    # data_base 缺省为空串: 不读 data/jev.json, key 只来自环境变量
    return jev_mod.JevClient()


# ── choose_full: 完整分布与 margin ──────────────────────────

def test_choose_full_parses_full_distribution(monkeypatch):
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    calls = []
    _fake_urlopen(monkeypatch, calls=calls, payload={"answers": {"route": {
        "choice": "heavy", "confidence": 0.81,
        "probabilities": {"light": 0.05, "mid": 0.14, "heavy": 0.81}}}})
    ch = _client().choose_full({"requirement": "做个官网"}, "判难度",
                               {"light": "小", "mid": "中", "heavy": "大"})
    assert isinstance(ch, jev_mod.Choice)
    assert ch.choice == "heavy" and ch.confidence == pytest.approx(0.81)
    assert ch.probabilities == {"light": 0.05, "mid": 0.14, "heavy": 0.81}
    assert ch.margin == pytest.approx(0.81 - 0.14)  # 第一名减第二名
    # 请求体: 钉死版本号的模型 + choice 型问题三件套
    assert calls[0]["model"] == jev_mod.JEV_MODEL
    q = calls[0]["questions"]["route"]
    assert q["type"] == "choice" and q["instructions"] == "判难度"
    assert q["criteria"] == {"light": "小", "mid": "中", "heavy": "大"}


def test_choose_full_close_race_gives_small_margin(monkeypatch):
    """险胜: 前两名概率贴得近 → margin 很小, 供调用方拉险胜警报。"""
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    _fake_urlopen(monkeypatch, payload={"answers": {"route": {
        "choice": "a", "confidence": 0.51,
        "probabilities": {"a": 0.51, "b": 0.49}}}})
    ch = _client().choose_full({}, "二选一", {"a": "甲", "b": "乙"})
    assert ch.margin == pytest.approx(0.02)
    assert ch.margin < 0.15  # 编排层的险胜线以下


def test_choose_full_fewer_than_two_candidates_margin_is_one(monkeypatch):
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    _fake_urlopen(monkeypatch, payload={"answers": {"route": {
        "choice": "only", "confidence": 0.9, "probabilities": {"only": 0.9}}}})
    ch = _client().choose_full({}, "x", {"only": "唯一"})
    assert ch.margin == 1.0  # 候选<2 谈不上险胜
    # 宽松形状: 服务端连分布都没给, 也按单候选处理, margin=1.0
    _fake_urlopen(monkeypatch, payload={"answers": {"route": {
        "choice": "x", "confidence": 0.6}}})
    ch2 = _client().choose_full({}, "x", {"x": "y"})
    assert ch2.margin == 1.0 and ch2.probabilities == {}
    assert ch2.confidence == pytest.approx(0.6)


def test_choose_full_parse_failures_return_none(monkeypatch):
    """解析失败与异常同路: 一律 None(fail-open)。"""
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    _fake_urlopen(monkeypatch, payload={"answers": {}})  # 没有 route 题
    assert _client().choose_full({}, "x", {"a": "b"}) is None
    _fake_urlopen(monkeypatch, payload={"answers": {"route": {"confidence": 0.5}}})  # 选项缺失
    assert _client().choose_full({}, "x", {"a": "b"}) is None
    _fake_urlopen(monkeypatch, payload={"answers": {"route": {  # 概率不是数
        "choice": "a", "probabilities": {"a": "很确定"}}}})
    assert _client().choose_full({}, "x", {"a": "b"}) is None
    # 旧兼容键 decisions 也认(ask 层行为, 顺带锁住)
    _fake_urlopen(monkeypatch, payload={"decisions": {"route": {
        "choice": "mid", "confidence": 0.7, "probabilities": {"mid": 0.7}}}})
    ch = _client().choose_full({}, "x", {"mid": "中"})
    assert ch.choice == "mid" and ch.margin == 1.0


# ── score: 两种响应形状 + 宽松形状 ──────────────────────────

def test_score_accepts_score_and_value_shapes(monkeypatch):
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    calls = []
    legend = {"0": "单文件", "1": "多文件", "2": "生产"}
    _fake_urlopen(monkeypatch, calls=calls, payload={"answers": {"q": {"score": 1.8}}})
    assert _client().score({"cmd": "rm"}, "可撤销程度", legend) == pytest.approx(1.8)
    # {"q":{"value":x}} 形状
    _fake_urlopen(monkeypatch, payload={"answers": {"q": {"value": 0.5}}})
    assert _client().score({}, "x", legend) == pytest.approx(0.5)
    # 官方 Score 输入是有序 criteria; legend 是响应字段。
    assert calls[0]["questions"]["q"] == {"type": "score",
                                          "instructions": "可撤销程度", "criteria": list(legend.values())}


def test_score_loose_shapes_and_no_evidence(monkeypatch):
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    _fake_urlopen(monkeypatch, payload={"answers": {"q": 1.2}})  # q 下面是裸数值
    assert _client().score({}, "x", {"0": "y"}) == pytest.approx(1.2)
    _fake_urlopen(monkeypatch, payload={"answers": {"q": {"score": "2"}}})  # 数字串
    assert _client().score({}, "x", {"0": "y"}) == 2.0
    _fake_urlopen(monkeypatch, payload={"answers": {"score": 0.3}})  # 没有 q 包装
    assert _client().score({}, "x", {"0": "y"}) == pytest.approx(0.3)
    _fake_urlopen(monkeypatch, payload={"answers": {"q": {"nonsense": True}}})  # 无证据不猜
    assert _client().score({}, "x", {"0": "y"}) is None


# ── batch: 一整组一次发 ─────────────────────────────────────

def test_batch_sends_all_questions_in_one_request(monkeypatch):
    """多问题装进一次请求(服务端并行、问题间隔离), 应答按问题名透传。"""
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    calls = []
    questions = {"route": {"type": "choice", "instructions": "派给谁",
                           "criteria": {"m1": "便宜", "m2": "快"}},
                 "needs_review": {"type": "noul", "instructions": "要人审吗"}}
    _fake_urlopen(monkeypatch, calls=calls, payload={"answers": {
        "route": {"choice": "m2", "confidence": 0.9,
                  "probabilities": {"m2": 0.9}, "margin": 1.0},
        "needs_review": {"noul": 0.8}}})
    out = _client().batch({"step": "写文案"}, questions)
    assert len(calls) == 1  # 一整组一次发, 不是一题一发
    assert set(calls[0]["questions"]) == {"route", "needs_review"}
    assert set(out) == {"route", "needs_review"}
    assert out["route"]["choice"] == "m2" and out["needs_review"]["noul"] == 0.8


# ── choose: 向后兼容(内部委托 choose_full) ──────────────────

def test_choose_backward_compatible(monkeypatch):
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    # 分布齐全: 返回选中项的校准概率(与旧版语义一致, 自报置信只是兜底)
    _fake_urlopen(monkeypatch, payload={"answers": {"route": {
        "choice": "heavy", "confidence": 0.55,
        "probabilities": {"light": 0.05, "mid": 0.14, "heavy": 0.81}}}})
    assert _client().choose({}, "x", {"heavy": "大"}) == ("heavy", pytest.approx(0.81))
    # 旧式应答没有分布: 退回模型自报置信
    _fake_urlopen(monkeypatch, payload={"answers": {"route": {
        "choice": "mid", "confidence": 0.7}}})
    assert _client().choose({}, "x", {"mid": "中"}) == ("mid", pytest.approx(0.7))
    # 分布里没有选中项: 同样退自报置信
    _fake_urlopen(monkeypatch, payload={"answers": {"route": {
        "choice": "mid", "confidence": 0.7, "probabilities": {"x": 0.9}}}})
    assert _client().choose({}, "x", {"mid": "中"}) == ("mid", pytest.approx(0.7))


def test_pick_skill_routes_via_choose(monkeypatch):
    """pick_skill 走 choose 委托链: 目录截断进 criteria, 空目录不触网。"""
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    calls = []
    _fake_urlopen(monkeypatch, calls=calls, payload={"answers": {"route": {
        "choice": "pdf", "confidence": 0.9, "probabilities": {"pdf": 0.9}}}})
    catalog = {"pdf": {"task": "处理PDF文档", "name": "pdf"}, "web": {"name": "网页"}}
    assert _client().pick_skill("把发票合并成一个PDF", catalog) == ("pdf", pytest.approx(0.9))
    assert calls[0]["questions"]["route"]["criteria"] == {"pdf": "处理PDF文档", "web": "网页"}
    calls.clear()
    assert _client().pick_skill("x", {}) == ("", 0.0)  # 空目录直接空手而归
    assert calls == []


# ── noul: 语义保持不变(顺带锁住) ────────────────────────────

def test_noul_semantics_unchanged(monkeypatch):
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    calls = []
    _fake_urlopen(monkeypatch, calls=calls, payload={"answers": {"q": {"noul": 0.42}}})
    assert _client().noul({"x": 1}, "要不要") == pytest.approx(0.42)
    assert calls[0]["questions"]["q"] == {"type": "noul", "instructions": "要不要"}
    # dict 形状 {"true": p, "false": q} 也认
    _fake_urlopen(monkeypatch, payload={"answers": {"q": {"noul": {"true": 0.9, "false": 0.1}}}})
    assert _client().noul({}, "x") == pytest.approx(0.9)


# ── 无 key / 异常: 全线 fail-open ───────────────────────────

def test_no_key_everything_fails_open(monkeypatch):
    """三个 key 环境变量都被清掉 → available=False, 各方法按契约给空值且绝不触网。"""
    dialed = []

    def _must_not_dial(req, timeout=None):
        dialed.append(req)
        raise AssertionError("无 key 不应发起网络请求")

    monkeypatch.setattr(urllib.request, "urlopen", _must_not_dial)
    c = _client()
    assert c.available() is False
    assert c.choose_full({}, "x", {"a": "b"}) is None
    assert c.score({}, "x", {"0": "y"}) is None
    assert c.noul({}, "x") == -1.0
    assert c.choose({}, "x", {"a": "b"}) == ("", 0.0)
    assert c.batch({}, {"q": {"type": "noul"}}) == {}
    assert dialed == []


def test_urlopen_error_every_method_fails_open(monkeypatch):
    """key 齐但 urlopen 抛异常 → 同一条 fail-open 路, 任何方法都不 raise。"""
    monkeypatch.setenv("JEVMODEL_API_KEY", "k")
    _fake_urlopen(monkeypatch, error=OSError("连接被拒"))
    c = _client()
    assert c.choose_full({}, "x", {"a": "b"}) is None
    assert c.score({}, "x", {"0": "y"}) is None
    assert c.noul({}, "x") == -1.0
    assert c.choose({}, "x", {"a": "b"}) == ("", 0.0)
    assert c.batch({}, {"q": {"type": "noul"}}) == {}


# ── 版本钉死 ────────────────────────────────────────────────

def test_jev_model_default_pinned_to_release():
    """默认模型钉在具体版本号(而非 jev-latest 浮动指针): 删环境变量重载模块验证。"""
    saved = os.environ.get("JEV_MODEL")
    try:
        os.environ.pop("JEV_MODEL", None)
        mod = importlib.reload(jev_mod)
        assert mod.JEV_MODEL == "jev-1.13.0"
        assert "版本钉死" in (mod.__doc__ or "")      # 模块 docstring 带版本钉死说明
        assert "批量问询" in (mod.__doc__ or "")      # 以及批量问询设计说明
        src = open(mod.__file__, encoding="utf-8").read()  # 常量旁的注释也在
        lines = src.splitlines()
        idx = next(i for i, ln in enumerate(lines) if ln.startswith("JEV_MODEL"))
        assert any("版本钉死" in lines[j] for j in range(max(0, idx - 3), idx))
    finally:
        if saved is not None:
            os.environ["JEV_MODEL"] = saved
        importlib.reload(jev_mod)  # 用真实环境把模块常量恢复原状
