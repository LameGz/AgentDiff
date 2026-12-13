# -*- coding: utf-8 -*-
"""密钥供给层(app/secrets) 测试。

纪律: 服务进程可能正被并行测试使用——全部用例用 tmp_path 假 base +
monkeypatch 造/删环境变量, **绝不读真 secrets.env**(连 cwd 都不依赖)。
"""
from __future__ import annotations

import os

import pytest

from app.secrets import ErrorKind, FetchResult, known_key_envs, load_sources, report, resolve


@pytest.fixture
def clean_env(monkeypatch):
    """清掉所有 *_API_KEY(全集都是这个后缀), 让 env 来源内容完全可控。"""
    for k in list(os.environ):
        if k.endswith("_API_KEY"):
            monkeypatch.delenv(k, raising=False)


def _write(base, text: str) -> None:
    (base / "secrets.env").write_text(text, encoding="utf-8")


def _file_result(results: list[FetchResult]) -> FetchResult:
    return next(r for r in results if r.source == "secrets.env")


def _env_result(results: list[FetchResult]) -> FetchResult:
    return next(r for r in results if r.source == "env")


# ── resolve: 真环境变量优先 ──────────────────────────────────────────────

def test_env_wins_over_secrets_env(clean_env, monkeypatch, tmp_path):
    monkeypatch.setenv("ZAI_API_KEY", "from-env")
    _write(tmp_path, "ZAI_API_KEY=from-file\nDEEPSEEK_API_KEY=from-file\n")
    got = resolve(str(tmp_path))
    assert got["ZAI_API_KEY"] == "from-env"        # 真环境变量优先
    assert got["DEEPSEEK_API_KEY"] == "from-file"  # 文件只补缺
    results = load_sources(str(tmp_path))
    assert _env_result(results).values["ZAI_API_KEY"] == "from-env"
    assert _file_result(results).values["ZAI_API_KEY"] == "from-file"
    assert _env_result(results).error is None and _file_result(results).error is None


def test_unknown_api_key_env_also_collected(clean_env, monkeypatch, tmp_path):
    """目录里没有的供应商, 只要叫 *_API_KEY 也算 env 来源供出。"""
    monkeypatch.setenv("SOME_ODDBALL_API_KEY", "x")
    got = resolve(str(tmp_path))
    assert got["SOME_ODDBALL_API_KEY"] == "x"


def test_empty_env_var_does_not_shadow_file(clean_env, monkeypatch, tmp_path):
    """空字符串环境变量不算供出, 不得挡住文件补缺。"""
    monkeypatch.setenv("ZAI_API_KEY", "")
    _write(tmp_path, "ZAI_API_KEY=from-file\n")
    assert resolve(str(tmp_path))["ZAI_API_KEY"] == "from-file"


# ── secrets.env 解析 ─────────────────────────────────────────────────────

def test_parse_key_value_comments_quotes(clean_env, tmp_path):
    _write(tmp_path, "\n".join([
        "# 整行注释",
        "   ",                                    # 空行(含空白)
        "ZAI_API_KEY=plain",
        'KIMI_API_KEY="double quoted"',
        "DEEPSEEK_API_KEY='single quoted'",
        "  ARK_API_KEY = spaced  ",               # 两端空白
        "export DASHSCOPE_API_KEY=exported",      # export 前缀
        "this line has no equals",                # 坏行: 跳过(见 REF_INVALID 用例)
    ]) + "\n")
    res = _file_result(load_sources(str(tmp_path)))
    assert res.values == {
        "ZAI_API_KEY": "plain",
        "KIMI_API_KEY": "double quoted",
        "DEEPSEEK_API_KEY": "single quoted",
        "ARK_API_KEY": "spaced",
        "DASHSCOPE_API_KEY": "exported",
    }
    assert res.error is ErrorKind.REF_INVALID and "第8行" in res.detail  # 坏行被点名


def test_first_occurrence_wins_in_file(clean_env, tmp_path):
    _write(tmp_path, "ZAI_API_KEY=first\nZAI_API_KEY=second\n")
    assert _file_result(load_sources(str(tmp_path))).values["ZAI_API_KEY"] == "first"


def test_empty_value_line_classified_empty(clean_env, tmp_path):
    """KEY= 取到了但值为空 → EMPTY_VALUE 分类, 且不供出空值。"""
    _write(tmp_path, "ZAI_API_KEY=real\nKIMI_API_KEY=\n")
    res = _file_result(load_sources(str(tmp_path)))
    assert res.values == {"ZAI_API_KEY": "real"}
    assert res.error is ErrorKind.EMPTY_VALUE and "KIMI_API_KEY" in res.detail


def test_bad_line_is_skipped_not_fatal(clean_env, tmp_path):
    """坏行跳过: 非法 key(带空格/奇怪字符)不进环境, 其余照常供出。"""
    _write(tmp_path, "ZAI_API_KEY=ok\nnot a key!=x\n")
    res = _file_result(load_sources(str(tmp_path)))
    assert res.values == {"ZAI_API_KEY": "ok"}
    assert res.error is ErrorKind.REF_INVALID


# ── 来源级隔离: 损坏不拖垮整体 ───────────────────────────────────────────

def test_corrupt_file_ref_invalid_env_unaffected(clean_env, monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "env-key")
    _write(tmp_path, "\n".join([
        "# 顶部注释还是好的",
        "DEEPSEEK_API_KEY=still-fine",
        "彻底损坏的一行",
        "=no-key-at-all",
    ]) + "\n")
    results = load_sources(str(tmp_path))
    env_res, file_res = _env_result(results), _file_result(results)
    assert env_res.error is None and env_res.values == {"OPENAI_API_KEY": "env-key"}
    assert file_res.error is ErrorKind.REF_INVALID
    # 合法行仍供出, env 部分原样在合并视图里
    merged = resolve(str(tmp_path))
    assert merged["OPENAI_API_KEY"] == "env-key"
    assert merged["DEEPSEEK_API_KEY"] == "still-fine"


def test_missing_file_not_configured(clean_env, tmp_path):
    res = _file_result(load_sources(str(tmp_path / "no" / "such" / "dir")))
    assert res.error is ErrorKind.NOT_CONFIGURED and res.values == {}


def test_empty_secrets_env_not_configured(clean_env, tmp_path):
    _write(tmp_path, "")  # 0 字节
    res = _file_result(load_sources(str(tmp_path)))
    assert res.error is ErrorKind.NOT_CONFIGURED and res.values == {}


def test_comments_only_file_not_configured(clean_env, tmp_path):
    _write(tmp_path, "# 只有注释\n\n# 还是注释\n")
    assert _file_result(load_sources(str(tmp_path))).error is ErrorKind.NOT_CONFIGURED


# ── 永不 raise ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "",
    "\n\n\n",
    "=novalue",
    "novalue",
    "K=V=W=X",                       # 多余 '=': 第一个 '=' 分割, 值含 '='
    "K=\xff".replace("K=", ""),      # 由 write_bytes 另测; 这里测纯文本边角
    "A_B_C=x9-_. ok\nOK2='q'",
])
def test_resolve_never_raises(clean_env, tmp_path, text):
    _write(tmp_path, text)
    assert isinstance(resolve(str(tmp_path)), dict)


def test_resolve_never_raises_on_binary_and_dirs(clean_env, tmp_path, monkeypatch):
    (tmp_path / "secrets.env").write_bytes(b"\xff\xfe\x00\x81binary")  # 非 UTF-8
    assert isinstance(resolve(str(tmp_path)), dict)
    assert _file_result(load_sources(str(tmp_path))).error is ErrorKind.REF_INVALID

    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "secrets.env").mkdir()          # secrets.env 是个目录
    assert isinstance(resolve(str(tmp_path / "sub")), dict)

    monkeypatch.chdir(tmp_path)                          # 空 base → 相对路径也不读到真仓库
    assert isinstance(resolve(""), dict)


def test_known_key_envs_from_presets():
    envs = known_key_envs()
    assert "ZAI_API_KEY" in envs and "JEVMODEL_API_KEY" in envs
    assert len(envs) == len(set(envs))  # 无重复


# ── report ───────────────────────────────────────────────────────────────

def test_report_counts_and_missing(clean_env, monkeypatch, tmp_path):
    _write(tmp_path, "ZAI_API_KEY=VALUE_MUST_NOT_LEAK\nDEEPSEEK_API_KEY=d\n")
    monkeypatch.setenv("OPENROUTER_API_KEY", "env")
    text = report(str(tmp_path))
    assert "2 来源" in text and "env 1 把" in text and "secrets.env 2 把" in text
    assert "缺" in text and "KIMI_API_KEY" in text          # 报缺, 指名道姓
    assert "VALUE_MUST_NOT_LEAK" not in text                # 永不出值(只出 key 名)


def test_report_all_present(clean_env, monkeypatch, tmp_path):
    envs = known_key_envs()
    for k in envs:
        monkeypatch.setenv(k, f"v-{k}")
    text = report(str(tmp_path))
    assert "关心的 key 全齐" in text
    assert "缺" not in text
