"""CLI 执行器观测层: 终局错误早识别、独占进程树管理、原生用量归一。

先导实验(2026-10-19)暴露两个缺口: 免费通道限流后 CLI 原生错误已出现在
stderr, 外层却等满 600s 总超时才接手; 失败的 CLI 尝试没有 model.call
事实, 计量从此缺位。本模块补上确定性观测边界:

- 只识别"本次调用独占"的输出流 — 结构化 JSON 行或显式错误标记的纯文本行;
  不读共享日志, 不从任意文本猜终局。
- 识别为终局错误后只清理本调用创建的进程树(POSIX 新会话 / Windows 进程组),
  立即返回分类, 不等总超时; 并发调用互不波及。
- status_code 只在确实采到数字字段时出现, 永不从 "rate limit" 文本推断 429。
- 日志去敏(sk-/Bearer/密钥字段)并限长; usage 缺失保持 None, 不补零。

分类/归一是纯函数(表驱动可测); 进程管理集中在 run_cli_observed, 由
Router._call_cli 作为唯一 CLI 调用边界使用 — 事件仍由执行器(router)发出。
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

ADAPTER_VERSION = "cli_observation/2"
_MAX_OBSERVED_LINE_BYTES = 64 * 1024

# ── 纯分类边界 ─────────────────────────────────────────────────────
# 顺序即优先级: 限流/上下文先于笼统的 unavailable, 最泛的 tool 最后。

_CATEGORY_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("rate_limited", ("rate limit", "rate_limit", "ratelimit", "too many requests",
                      "quota exceeded", "insufficient quota", "限流")),
    ("context_insufficient", ("context length", "context_length", "maximum context",
                              "token limit", "too many tokens", "prompt is too long",
                              "上下文长度")),
    ("timeout", ("timeout", "timed out", "deadline exceeded", "超时")),
    ("unavailable", ("unavailable", "overloaded", "service unavailable",
                     "internal server error", "capacity", "temporarily",
                     "服务不可用")),
    ("tool_error", ("tool", "command failed", "exit status", "工具")),
)

_RETRY_MARKERS = ("retrying", "retry in", "backing off", "backoff", "will retry")

_PLAIN_ERROR_LINE = re.compile(
    r"^\s*(?:\[[^\]]{0,32}\]\s*)?(?:fatal|error|err)\b[\s:|\-]", re.IGNORECASE)

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)(api[_-]?key|access[_-]?token|secret|password)"
               r"['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9._\-]{8,}"),
)


def redact_text(text: str, limit: int = 4000) -> str:
    """去敏并限长: 掩掉密钥形态 token, 总长(含截断后缀)不超过 limit。"""
    out = str(text or "")
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub("***", out)
    if len(out) > limit:
        suffix = "…[truncated]"
        out = out[:max(0, limit - len(suffix))] + suffix
    return out


def _is_error_shaped(message: object) -> bool:
    if not isinstance(message, dict):
        return False
    kind = str(message.get("type") or message.get("level")
               or message.get("severity") or "").lower()
    if kind in ("error", "fatal"):
        return True
    if message.get("terminal") is True or message.get("fatal") is True:
        return True
    err = message.get("error")
    if isinstance(err, dict) and err:
        return True
    if isinstance(err, str) and err.strip():
        return True
    return False


def _capture_status_code(message: dict) -> Optional[int]:
    """只从结构化字段采数字状态码; 100-599 之外的当无效。绝不从文本猜。"""
    candidates = [message]
    err = message.get("error")
    if isinstance(err, dict):
        candidates.append(err)
    for obj in candidates:
        for key in ("status_code", "status", "code"):
            value = obj.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, int) and 100 <= value <= 599:
                return value
            if isinstance(value, str) and value.strip().isdigit():
                code = int(value.strip())
                if 100 <= code <= 599:
                    return code
    return None


def _error_text(message: dict) -> str:
    parts: list[str] = []
    err = message.get("error")
    if isinstance(err, str) and err.strip():
        parts.append(err)
    for obj in (message, err if isinstance(err, dict) else None):
        if not isinstance(obj, dict):
            continue
        for key in ("code", "message", "reason", "detail", "error"):
            value = obj.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(value)
    return " ".join(parts)[:600]


def _retry_in_progress(message: dict, text: str) -> bool:
    for key in ("retry", "retrying", "will_retry"):
        if message.get(key) is True:
            return True
    low = text.lower()
    return any(marker in low for marker in _RETRY_MARKERS)


def classify_terminal_message(message: object) -> Optional[dict]:
    """结构化消息 → 终局观测; 非终局(含普通进度日志)返回 None。

    返回 {category, terminal, retryable, status_code, reason}:
    - category: rate_limited/unavailable/tool_error/timeout/context_insufficient,
      未识别但有显式终局标记时为 "error";
    - retryable: 已知类别给确定值(限流/不可用/超时可重试), "error" 为 None;
    - status_code: 只在采到数字时非 None。
    """
    if not _is_error_shaped(message):
        return None
    assert isinstance(message, dict)
    text = _error_text(message)
    status = _capture_status_code(message)
    category: Optional[str] = None
    low = text.lower()
    for name, markers in _CATEGORY_PATTERNS:
        if any(marker in low for marker in markers):
            category = name
            break
    if category is None and status is not None:
        if status == 429:
            category = "rate_limited"
        elif 500 <= status <= 599:
            category = "unavailable"
    flagged = (message.get("terminal") is True or message.get("fatal") is True
               or message.get("final") is True)
    if _retry_in_progress(message, text):
        return None  # 适配器自己会重试的错误不是终局
    terminal = bool(flagged or (status is not None and status >= 400)
                    or category is not None)
    if not terminal:
        return None
    retryable = {"rate_limited": True, "unavailable": True, "timeout": True,
                 "context_insufficient": False, "tool_error": False}.get(
                     category if category else "error")
    return {"category": category or "error", "terminal": True,
            "retryable": retryable, "status_code": status,
            "reason": redact_text(text, 200)}


def _first_int(usage: dict, keys: tuple[str, ...]) -> Optional[int]:
    for key in keys:
        value = usage.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and value >= 0:
            return value
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    return None


def _usage_payload(message: dict) -> Optional[dict]:
    """结构化消息里的用量负载: 通用 usage/token_usage + OpenCode step_finish。

    OpenCode --format json 在 stdout 出 JSONL, 用量挂在 step_finish.part.tokens
    (input/output/reasoning/cache.read/cache.write) — 与 benchmarks/worker.py
    消费的真实协议一致; 这里归一成统一字段名, 不在嵌套结构里藏 Token。
    """
    for key in ("usage", "token_usage"):
        value = message.get(key)
        if isinstance(value, dict):
            return value
    kind = str(message.get("type") or "").replace("_", "-")
    part = message.get("part")
    if isinstance(part, dict):
        part_kind = str(part.get("type") or "").replace("_", "-")
        if "step-finish" in (kind, part_kind):
            tokens = part.get("tokens")
            if isinstance(tokens, dict):
                cache = tokens.get("cache")
                cache = cache if isinstance(cache, dict) else {}
                return {"input_tokens": tokens.get("input"),
                        "output_tokens": tokens.get("output"),
                        "reasoning_tokens": tokens.get("reasoning"),
                        "cached_input_tokens": cache.get("read"),
                        "cache_write_tokens": cache.get("write")}
    return None


def _has_usage_payload(message: dict) -> bool:
    return _usage_payload(message) is not None


def normalize_native_usage(message: object, call_id: str) -> Optional[dict]:
    """CLI 原生结构化输出里的 usage → model.call 增量; 缺失项保持 None。

    兼容通用 usage/token_usage(OpenAI/Anthropic 字段名)与 OpenCode
    step_finish.part.tokens; 没有可用 usage 结构返回 None, 不编造零值。
    """
    if not isinstance(message, dict):
        return None
    usage = _usage_payload(message)
    if not isinstance(usage, dict):
        return None
    result = {
        "call_id": str(call_id),
        "usage_source": "cli_native",
        "input_tokens": _first_int(usage, ("input_tokens", "prompt_tokens")),
        "output_tokens": _first_int(usage, ("output_tokens", "completion_tokens")),
        "reasoning_tokens": _first_int(usage, ("reasoning_tokens",)),
        "cached_input_tokens": _first_int(
            usage, ("cached_input_tokens", "cache_read_tokens",
                    "cache_read_input_tokens", "prompt_tokens_cached")),
        "cache_write_tokens": _first_int(
            usage, ("cache_write_tokens", "cache_creation_input_tokens")),
        "total_tokens": _first_int(usage, ("total_tokens",)),
    }
    if all(result[key] is None for key in
           ("input_tokens", "output_tokens", "total_tokens")):
        return None
    return result


# ── 进程观测边界 ───────────────────────────────────────────────────


class CliTerminalError(RuntimeError):
    """总超时之前观测到的终局错误; 进程树已清理, 附分类与状态码。"""

    def __init__(self, message: str, *, category: Optional[str] = None,
                 status_code: Optional[int] = None):
        super().__init__(message)
        self.category = category
        self.status_code = status_code


@dataclass
class CliOutcome:
    returncode: Optional[int]
    stdout: str
    stderr_tail: str
    terminal: Optional[dict] = None
    timed_out: bool = False
    duration_s: float = 0.0
    usage_messages: list = field(default_factory=list)


def _process_group_options() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def _terminate_tree(proc: subprocess.Popen) -> None:
    """只终止本次创建的进程树; POSIX 用独立会话, Windows 用 taskkill /T。"""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True, timeout=15,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover - 兜底再杀一次
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _maybe_json_line(line: str) -> Optional[dict]:
    stripped = line.strip()
    if not stripped.startswith("{"):
        return None
    try:
        data = json.loads(stripped)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def run_cli_observed(argv: list, prompt: bytes, *, timeout_s: float,
                     cwd=None, env=None, poll_s: float = 0.2) -> CliOutcome:
    """运行一次 CLI 调用并观测其独占输出流; 终局错误/超时立即清理返回。

    - stdin 一次性写入 prompt 后关闭; stdout 全量回收作为结果;
    - stdout/stderr 逐行扫: JSON 行参与终局分类与 usage 采集, 纯文本行仅在
      显式错误标记(ERROR/FATAL 行首)时参与分类;
    - 观测行最多 64KiB; 超长行整行跳过, stdout 结果仍完整保留;
    - 终局错误或总超时 → 只杀本调用创建的进程树。
    """
    argv = [str(part) for part in argv]
    started = time.monotonic()
    proc = subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, cwd=cwd, env=env,
        **_process_group_options())
    terminal: list[dict] = []
    usage_messages: list[dict] = []
    stderr_lines: deque = deque(maxlen=64)

    def scan_structured_line(line: str) -> None:
        """stderr 与 stdout 共用的结构化行扫描: 采 usage、判终局。"""
        message = _maybe_json_line(line)
        if message is not None:
            if _has_usage_payload(message):
                usage_messages.append(message)
            obs = classify_terminal_message(message)
        elif _PLAIN_ERROR_LINE.match(line):
            obs = classify_terminal_message(
                {"type": "error", "message": line})
        else:
            obs = None
        if obs is not None and not terminal:
            terminal.append(obs)

    def pump_stdin() -> None:
        try:
            if proc.stdin is not None:
                proc.stdin.write(prompt)
                proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    def pump_output(stream, buffer=None) -> None:
        pending = bytearray()
        oversized = False

        def finish_line() -> None:
            if not oversized:
                line = pending.decode("utf-8", "replace").rstrip("\r")
                if buffer is None:
                    stderr_lines.append(redact_text(line))
                scan_structured_line(line)
            elif buffer is None:
                stderr_lines.append("[oversized CLI observation line skipped]")
            pending.clear()

        try:
            while True:
                # read(size) waits for size bytes or EOF on a pipe. read1 returns
                # available bytes, so a flushed JSON error reaches the monitor.
                chunk = stream.read1(1 << 16)
                if not chunk:
                    if pending or oversized:
                        finish_line()  # JSONL also permits a final line at EOF.
                    break
                if buffer is not None:
                    buffer.extend(chunk)
                parts = chunk.split(b"\n")
                for index, part in enumerate(parts):
                    if not oversized:
                        if len(pending) + len(part) <= _MAX_OBSERVED_LINE_BYTES:
                            pending.extend(part)
                        else:
                            pending.clear()
                            oversized = True
                    if index < len(parts) - 1:
                        finish_line()
                        oversized = False
        except OSError:
            pass

    stdout_buf = bytearray()
    threads = [threading.Thread(target=pump_stdin, daemon=True),
               threading.Thread(target=pump_output, args=(proc.stdout, stdout_buf), daemon=True),
               threading.Thread(target=pump_output, args=(proc.stderr,), daemon=True)]
    for thread in threads:
        thread.start()

    deadline = started + max(1.0, float(timeout_s))
    returncode: Optional[int] = None
    timed_out = False
    while True:
        try:
            returncode = proc.wait(timeout=poll_s)
            break
        except subprocess.TimeoutExpired:
            pass
        if terminal:
            _terminate_tree(proc)
            returncode = proc.returncode
            break
        if time.monotonic() >= deadline:
            timed_out = True
            _terminate_tree(proc)
            returncode = proc.returncode
            break
    for thread in threads:
        thread.join(timeout=5)
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
    return CliOutcome(
        returncode=returncode,
        stdout=stdout_buf.decode("utf-8", "replace"),
        stderr_tail=redact_text("\n".join(stderr_lines)),
        terminal=terminal[0] if terminal else None,
        timed_out=timed_out,
        duration_s=round(time.monotonic() - started, 2),
        usage_messages=usage_messages)
