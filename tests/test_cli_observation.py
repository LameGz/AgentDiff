"""CLI 终局错误观测回归(2026-10-20 T2: 限流及时返回, 调用可归属)。

先导实验(2026-10-19)缺陷: 免费通道限流后 CLI 挂住, 外层等满 600s 总超时才
接手; 失败的 CLI 尝试没有任何 model.call 事实, 计量从此缺位。

本文件锁定的新契约(零网络, 全部本地子进程仿真):
- 结构化(stderr JSON)或错误标记行(stderr 纯文本)的终局错误 → 只清理本调用
  创建的进程树, 立即返回分类, 不等总超时;
- 普通进度日志(含 rate-limit 字样但非错误形态)不误判, 调用继续成功;
- status_code 只在确实采到数字时出现, 永不从文本猜 429;
- 每次真实 CLI 尝试(成功/失败/超时)都有带 call_id 的 model.call 事实,
  usage 缺失保持 missing, 不补零;
- 日志去敏限长; 并发调用互不误杀。
"""
from __future__ import annotations

import json
import sys
import time

import pytest

from app import cli_observation as co
from app.router import Provider, Router


# ── 仿真 CLI 脚本工厂 ──────────────────────────────────────────────


def _script(tmp_path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return str(path)


def _hang_cli_emit(tmp_path, emit: str, hang_s: int = 120) -> list[str]:
    """输出错误行后保持运行的仿真 CLI — 先导失败模式。"""
    body = (
        "import sys, time\n"
        f"sys.stderr.write({emit!r} + '\\n'); sys.stderr.flush()\n"
        f"time.sleep({hang_s})\n")
    return [sys.executable, _script(tmp_path, "hang_cli.py", body)]


def _ok_cli(tmp_path, stderr_lines: list[str], delay_s: float = 0.0) -> list[str]:
    lines = "".join(f"sys.stderr.write({ln!r} + '\\n');\n" for ln in stderr_lines)
    body = (
        "import sys, time\n"
        f"{lines}sys.stderr.flush()\n"
        f"time.sleep({delay_s})\n"
        "print('cli-ok')\n")
    return [sys.executable, _script(tmp_path, "ok_cli.py", body)]


# ── 1. 纯分类: classify_terminal_message ───────────────────────────


def test_classify_structured_rate_limit_without_status_code():
    obs = co.classify_terminal_message(
        {"type": "error", "error": {"message": "Rate limit exceeded"}})
    assert obs and obs["category"] == "rate_limited"
    assert obs["terminal"] is True and obs["retryable"] is True
    assert obs["status_code"] is None, "没采到数字状态码必须是 None, 不许猜 429"


def test_classify_captured_numeric_status_code_only_from_fields():
    obs = co.classify_terminal_message(
        {"type": "error", "error": {"code": 429, "message": "too many requests"}})
    assert obs["status_code"] == 429
    obs = co.classify_terminal_message(
        {"level": "error", "status_code": "503", "message": "upstream down"})
    assert obs["category"] == "unavailable" and obs["status_code"] == 503


def test_classify_all_required_categories():
    cases = [
        ({"type": "error", "message": "Rate limit exceeded, slow down"}, "rate_limited"),
        ({"type": "error", "message": "maximum context length exceeded"}, "context_insufficient"),
        ({"type": "error", "message": "upstream request timeout after 30s"}, "timeout"),
        ({"type": "error", "message": "service unavailable, overloaded"}, "unavailable"),
        ({"type": "error", "message": "tool run failed: exit status 1"}, "tool_error"),
    ]
    for message, category in cases:
        obs = co.classify_terminal_message(message)
        assert obs and obs["category"] == category, (message, obs)


def test_classify_progress_and_info_return_none():
    # 普通日志含 rate-limit 字样但非错误形态 → 不判终局(不能误判)
    assert co.classify_terminal_message(
        {"type": "info", "message": "rate-limit window, backing off"}) is None
    assert co.classify_terminal_message(
        {"level": "debug", "message": "saw 429 once, retry internally"}) is None
    assert co.classify_terminal_message({"type": "usage", "usage": {"input_tokens": 5}}) is None
    assert co.classify_terminal_message("not a dict") is None


def test_classify_error_shape_with_retry_marker_is_not_terminal():
    obs = co.classify_terminal_message(
        {"type": "error", "message": "rate limit hit, retrying in 30s", "retry": True})
    assert obs is None, "适配器自己会重试的错误日志不是终局, 不得早停"


def test_classify_explicit_terminal_flag_on_unknown_error():
    obs = co.classify_terminal_message(
        {"type": "error", "terminal": True, "message": "weird adapter failure"})
    assert obs and obs["terminal"] is True and obs["category"] == "error"
    assert obs["retryable"] is None


def test_classify_unflagged_unknown_error_is_not_terminal():
    assert co.classify_terminal_message(
        {"type": "error", "message": "something odd"}) is None


def test_classify_reason_is_redacted_and_bounded():
    obs = co.classify_terminal_message(
        {"type": "error", "message": "Rate limit exceeded key=sk-abcdefgh12345678 " * 20})
    assert obs["category"] == "rate_limited"
    assert "sk-abcdefgh12345678" not in obs["reason"]
    assert len(obs["reason"]) <= 200


# ── 2. 纯归一: normalize_native_usage ──────────────────────────────


def test_normalize_native_usage_openai_and_anthropic_shapes():
    a = co.normalize_native_usage(
        {"type": "result", "usage": {"prompt_tokens": 11, "completion_tokens": 7}}, "c1")
    assert a == {"call_id": "c1", "usage_source": "cli_native",
                 "input_tokens": 11, "output_tokens": 7,
                 "cached_input_tokens": None, "cache_write_tokens": None,
                 "reasoning_tokens": None, "total_tokens": None}
    b = co.normalize_native_usage(
        {"usage": {"input_tokens": 3, "output_tokens": 4, "cache_read_input_tokens": 2,
                   "total_tokens": 7}}, "c2")
    assert b["input_tokens"] == 3 and b["output_tokens"] == 4
    assert b["cached_input_tokens"] == 2 and b["total_tokens"] == 7


def test_normalize_native_usage_missing_stays_none():
    n = co.normalize_native_usage({"usage": {"input_tokens": 9}}, "c3")
    assert n["output_tokens"] is None and n["total_tokens"] is None
    assert co.normalize_native_usage({"message": "no usage"}, "c4") is None
    assert co.normalize_native_usage({"usage": {}}, "c5") is None
    assert co.normalize_native_usage("junk", "c6") is None


# ── 3. 进程观测: 终局错误不等总超时 ────────────────────────────────


def test_structured_terminal_error_ends_before_total_timeout(tmp_path):
    argv = _hang_cli_emit(tmp_path, json.dumps(
        {"type": "error", "error": {"message": "Rate limit exceeded"}}))
    started = time.monotonic()
    outcome = co.run_cli_observed(argv, b"prompt", timeout_s=90)
    elapsed = time.monotonic() - started
    assert outcome.terminal and outcome.terminal["category"] == "rate_limited"
    assert outcome.terminal["status_code"] is None
    assert outcome.timed_out is False
    assert elapsed < 30, f"必须远早于 90s 总超时, 实际 {elapsed:.1f}s"
    assert outcome.returncode is not None, "进程树必须被清理并回收"


def test_plain_text_error_line_also_detected(tmp_path):
    argv = _hang_cli_emit(tmp_path, "ERROR: Rate limit exceeded")
    outcome = co.run_cli_observed(argv, b"prompt", timeout_s=90)
    assert outcome.terminal and outcome.terminal["category"] == "rate_limited"


def test_progress_words_then_success_not_misjudged(tmp_path):
    argv = _ok_cli(tmp_path, [
        json.dumps({"type": "info", "message": "rate-limit window, backing off"}),
        "handling rate limit backoff for slot 3",
        json.dumps({"usage": {"input_tokens": 5, "output_tokens": 2}})])
    outcome = co.run_cli_observed(argv, b"prompt", timeout_s=30)
    assert outcome.terminal is None and outcome.timed_out is False
    assert outcome.returncode == 0 and outcome.stdout.strip() == "cli-ok"
    assert len(outcome.usage_messages) == 1, "非错误 JSON 行里的 usage 仍要采集"


def test_unrecognized_error_then_success_not_killed(tmp_path):
    argv = _ok_cli(tmp_path, [
        json.dumps({"type": "error", "message": "something odd but continuing"})])
    outcome = co.run_cli_observed(argv, b"prompt", timeout_s=30)
    assert outcome.terminal is None and outcome.returncode == 0


def test_total_timeout_kills_owned_tree_and_reports(tmp_path):
    body = "import time\ntime.sleep(120)\n"
    argv = [sys.executable, _script(tmp_path, "hang_silent.py", body)]
    started = time.monotonic()
    outcome = co.run_cli_observed(argv, b"prompt", timeout_s=2)
    elapsed = time.monotonic() - started
    assert outcome.timed_out is True and outcome.terminal is None
    assert elapsed < 20
    assert outcome.returncode is not None


def test_concurrent_calls_do_not_kill_each_other(tmp_path):
    """A 限流挂住被早停, B 照常跑完 — 只管理本次创建的进程树。"""
    argv_a = _hang_cli_emit(tmp_path, json.dumps(
        {"type": "error", "error": {"message": "Rate limit exceeded"}}))
    argv_b = _ok_cli(tmp_path, [], delay_s=2.0)
    import threading
    results = {}

    def run_a():
        results["a"] = co.run_cli_observed(argv_a, b"p", timeout_s=90)

    def run_b():
        results["b"] = co.run_cli_observed(argv_b, b"p", timeout_s=60)

    ta = threading.Thread(target=run_a)
    tb = threading.Thread(target=run_b)
    ta.start(); tb.start(); ta.join(60); tb.join(60)
    assert results["a"].terminal and results["a"].terminal["category"] == "rate_limited"
    assert results["b"].returncode == 0 and results["b"].stdout.strip() == "cli-ok"


def test_stderr_tail_is_bounded_and_redacted(tmp_path):
    argv = _ok_cli(tmp_path, [
        f"noise line {i} with sk-abcdefgh12345678" for i in range(80)])
    outcome = co.run_cli_observed(argv, b"prompt", timeout_s=30)
    assert "sk-abcdefgh12345678" not in outcome.stderr_tail
    assert len(outcome.stderr_tail) <= 4000


# ── 4. Router 接线: 失败有调用事实, 消息可分类 ─────────────────────


def _cli_provider(script: str) -> Provider:
    return Provider(name="clix", base_url="", api_key="", model="local",
                    kind="cli", cmd=f'"{sys.executable}" "{script}"', timeout=90)


def test_router_terminal_rate_limit_raises_fast_with_call_fact(tmp_path):
    argv = _hang_cli_emit(tmp_path, json.dumps(
        {"type": "error", "error": {"message": "Rate limit exceeded"}}))
    emitted = []
    started = time.monotonic()
    with pytest.raises(RuntimeError) as ei:
        Router({}).call(_cli_provider(argv[1]), "execute", "task",
                        on_event=emitted.append, workspace=str(tmp_path))
    elapsed = time.monotonic() - started
    assert "rate limit" in str(ei.value).lower()
    assert elapsed < 30
    obs = [e for e in emitted if e["type"] == "cli.terminal_observed"]
    assert obs and obs[0]["category"] == "rate_limited"
    assert obs[0]["status_code"] is None and obs[0]["observer"] == co.ADAPTER_VERSION
    calls = [e for e in emitted if e["type"] == "model.call"]
    assert calls and calls[0]["call_id"] and calls[0]["usage_missing"] is True
    assert calls[0]["cost_unknown"] is True and calls[0]["outcome"] == "error"


def test_router_success_emits_call_id_and_native_usage(tmp_path):
    argv = _ok_cli(tmp_path, [
        json.dumps({"usage": {"input_tokens": 5, "output_tokens": 2}})])
    emitted = []
    out = Router({}).call(_cli_provider(argv[1]), "execute", "task",
                          on_event=emitted.append, workspace=str(tmp_path))
    assert out == "cli-ok"
    calls = [e for e in emitted if e["type"] == "model.call"]
    assert calls and calls[0]["outcome"] == "ok" and calls[0]["call_id"]
    native = calls[0]["usage"].get("native")
    assert native and native[0]["usage_source"] == "cli_native"
    assert native[0]["input_tokens"] == 5
    assert calls[0]["usage_missing"] is False


def test_router_timeout_message_keeps_transient_marks(tmp_path):
    body = "import time\ntime.sleep(120)\n"
    argv = _script(tmp_path, "hang2.py", body)
    emitted = []
    provider = Provider(name="clix", base_url="", api_key="", model="local",
                        kind="cli", cmd=f'"{sys.executable}" "{argv}"', timeout=2)
    with pytest.raises(RuntimeError, match="超时"):
        Router({}).call(provider, "execute", "task",
                        on_event=emitted.append, workspace=str(tmp_path))
    calls = [e for e in emitted if e["type"] == "model.call"]
    assert calls and calls[0]["outcome"] == "timeout"


# ── 5. PR-B 复核回归(2026-10-20): 成败判定/子调用归属/OpenCode 协议 ──


def test_terminal_error_is_not_success_even_with_zero_exit_and_partial_stdout(tmp_path):
    """B1: rc=0 + 部分 stdout + 显式 terminal 错误 → 必须失败, 不得当成功。"""
    message = {"type": "error", "terminal": True, "message": "Rate limit exceeded"}
    body = ("import sys\n"
            "print('partial',flush=True)\n"
            f"print({json.dumps(message)!r},file=sys.stderr,flush=True)\n")
    argv = [sys.executable, _script(tmp_path, "terminal_zero_rc.py", body)]
    emitted = []
    provider = Provider(name="clix", base_url="", api_key="", model="local",
                        kind="cli", cmd=f'"{argv[0]}" "{argv[1]}"', timeout=30)
    with pytest.raises(RuntimeError):
        Router({}).call(provider, "execute", "task",
                        on_event=emitted.append, workspace=str(tmp_path))
    obs = [e for e in emitted if e["type"] == "cli.terminal_observed"]
    assert obs and obs[0]["terminal"] is True, "观测(限流+部分输出)必须留痕"
    calls = [e for e in emitted if e["type"] == "model.call"]
    assert calls and calls[0]["outcome"] == "error"


def _native_fact(tmp_path):
    """两条真实原生 usage(stderr JSONL)+ 正常完成的仿真 CLI → 成功事实。"""
    messages = [{"usage": {"input_tokens": 5, "output_tokens": 2}},
                {"usage": {"input_tokens": 7, "output_tokens": 4}}]
    body = ("import sys, json\n"
            + "".join(f"print({json.dumps(m)!r}, file=sys.stderr, flush=True)\n"
                      for m in messages)
            + "print('done', flush=True)\n")
    argv = [sys.executable, _script(tmp_path, "native_cli.py", body)]
    emitted = []
    provider = Provider(name="worker", base_url="", api_key="", model="local",
                        kind="cli", cmd=f'"{argv[0]}" "{argv[1]}"', timeout=30)
    out = Router({"worker": provider}).call(provider, "worker", "task",
                                            on_event=emitted.append,
                                            workspace=str(tmp_path))
    assert out == "done"
    fact = next(e for e in emitted if e["type"] == "model.call")
    return provider, fact


def test_each_native_call_has_a_child_id_distinct_from_parent(tmp_path):
    """B2: 每个实际子请求独立 call_id, parent_call_id 单列 — 不共用父 ID。"""
    _, fact = _native_fact(tmp_path)
    ids = [c["call_id"] for c in fact["usage"]["native"]]
    assert len(ids) == 2 and len(set(ids)) == 2
    assert fact["call_id"] not in ids
    assert all(c.get("parent_call_id") == fact["call_id"]
               for c in fact["usage"]["native"])


def test_real_native_tokens_reach_usage_ledger(tmp_path):
    """B2: 原生子调用 token 必须进真实账本, 不许在嵌套结构里丢失。"""
    from app.accounting import UsageLedger
    provider, fact = _native_fact(tmp_path)
    ledger = UsageLedger(Router({"worker": provider}))
    ledger.record(fact)
    assert ledger.snapshot()["usage"]["prompt"] == 12
    assert ledger.snapshot()["usage"]["completion"] == 6


def test_opencode_step_finish_shape_has_observable_usage():
    """B8: OpenCode --format json 的 step_finish.part.tokens(与
    benchmarks/worker.py 消费的真实协议一致)可归一为用量增量。"""
    message = {"type": "step_finish",
               "part": {"type": "step-finish", "reason": "stop",
                        "tokens": {"input": 12, "output": 6, "reasoning": 2,
                                   "cache": {"read": 3, "write": 0}}}}
    n = co.normalize_native_usage(message, "child-1")
    assert n is not None
    assert n["input_tokens"] == 12 and n["output_tokens"] == 6
    assert n["reasoning_tokens"] == 2 and n["cached_input_tokens"] == 3
    assert n["cache_write_tokens"] == 0


def test_opencode_stdout_jsonl_is_scanned_and_result_preserved(tmp_path):
    """B8: OpenCode 协议走 stdout JSONL — usage/错误要被扫到, stdout 原样保留。"""
    rows = [
        {"type": "step_start", "sessionID": "s1"},
        {"type": "step_finish", "part": {"type": "step-finish", "reason": "stop",
                                         "tokens": {"input": 9, "output": 4,
                                                    "cache": {"read": 1, "write": 2}}}},
    ]
    body = ("import sys, json\n"
            + "".join(f"print({json.dumps(r)!r}, flush=True)\n" for r in rows))
    argv = [sys.executable, _script(tmp_path, "opencode_cli.py", body)]
    outcome = co.run_cli_observed(argv, b"prompt", timeout_s=30)
    assert outcome.returncode == 0 and outcome.terminal is None
    assert len(outcome.usage_messages) == 1, "stdout 上的 step_finish 用量要采集"
    assert outcome.stdout.strip().startswith("{"), "stdout 原样作为结果"
    n = co.normalize_native_usage(outcome.usage_messages[0], "c-1")
    assert n["input_tokens"] == 9 and n["cached_input_tokens"] == 1
    assert n["cache_write_tokens"] == 2
