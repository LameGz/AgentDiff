# -*- coding: utf-8 -*-
"""密钥供给层(hermes 模式落地)。

供给契约刻意窄(hermes 对齐): **只读 · 启动时 · 同步 · 永不 raise · 永不交互**。
失败不抛异常, 一律装进 FetchResult 按 ErrorKind 分类, 调用方(启动横幅/编排器)
按类施策——NOT_CONFIGURED 是正常态(未配置不是错); NETWORK/TIMEOUT 将来可吃
陈旧缓存; AUTH_FAILED/AUTH_EXPIRED 永不重试永不吞。

当前两来源(顺序即优先级, 后面的不覆盖前面的已供值):
  ① env          真环境变量(AgentDiff 关心的 key_env 全集 + 任意 *_API_KEY)
  ② secrets.env  {base}/secrets.env(gitignored; 单来源损坏只报 REF_INVALID, 不炸整体)

120s 纪律: 本版全部来源天然同步(env 读内存、文件读盘, 毫秒级, 无子进程)。
将来若加 command 型来源(调外部 CLI 取 key), 必须带子进程超时(≤120s):
超时归 TIMEOUT、可执行文件缺失归 BINARY_MISSING、退出码非 0 按 stderr 归
AUTH_* / REF_INVALID, 不得让供给层卡死启动。

红线: 密钥只进环境变量/内存; 子进程传递只走 env 或 stdin, **永不进 argv**
(hermes 惯例: argv 会落 shell 历史/进程列表/日志)。本层任何函数不得把密钥
值写进日志、报告(report 只出 key 名与数量, 不出值)或事件流。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from enum import Enum

__all__ = ["ErrorKind", "FetchResult", "known_key_envs", "load_sources",
           "resolve", "report"]


class ErrorKind(str, Enum):
    """九类分类学(hermes 对齐)。"""
    NOT_CONFIGURED = "not_configured"   # 来源未配置(文件不存在等)——正常态, 不是错
    BINARY_MISSING = "binary_missing"   # 依赖的可执行文件不在(command 型来源预留)
    AUTH_FAILED = "auth_failed"         # 鉴权失败(永不重试永不吞)
    AUTH_EXPIRED = "auth_expired"
    REF_INVALID = "ref_invalid"         # 引用格式坏
    NETWORK = "network"                 # 网络类(可吃陈旧缓存)
    TIMEOUT = "timeout"                 # 超时(可吃陈旧缓存)
    EMPTY_VALUE = "empty_value"         # 取到了但值为空
    INTERNAL = "internal"               # 其他意外


@dataclass
class FetchResult:
    """单来源供给结果。error=None 即干净供出; 错误也照常带出能带的部分。"""
    source: str            # 来源名: env / secrets.env / <command名>(预留)
    values: dict[str, str]  # 本来源供出的 key→value(只进内存, 不落日志)
    error: ErrorKind | None = None
    detail: str = ""


# ── AgentDiff 关心的 key_env 全集 ──────────────────────────────────────
# Jev 决策模型三通道(app/jev.py 的取键顺序) + presets 目录(15 家 API 供应商)。
_JEV_KEY_ENVS = ("JEVMODEL_API_KEY", "JEV_API_KEY", "OPENROUTER_API_KEY")
# presets 导入失败的回落核心集——供给层禁 raise, 目录再坏也得能报"缺哪些"。
_FALLBACK_KEY_ENVS = _JEV_KEY_ENVS + ("ZAI_API_KEY", "DEEPSEEK_API_KEY",
                                      "ANTHROPIC_API_KEY", "OPENAI_API_KEY",
                                      "MINIMAX_CN_API_KEY")


def known_key_envs() -> tuple[str, ...]:
    """AgentDiff 关心的 key_env 全集(presets 目录 key_env + Jev 决策模型)。"""
    try:
        from .presets import PROVIDER_PRESETS
        envs = [str(p.get("key_env") or "") for p in PROVIDER_PRESETS]
    except Exception:  # noqa: BLE001 — 永不 raise
        envs = []
    return tuple(dict.fromkeys([e for e in envs if e] + list(_FALLBACK_KEY_ENVS)))


_API_KEY_SUFFIX = "_API_KEY"
_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _collect_env() -> dict[str, str]:
    """来源①: 真环境变量。关心的全集 + 任意非空 *_API_KEY; 空值不算供出。"""
    out: dict[str, str] = {}
    for k in known_key_envs():
        v = os.environ.get(k)
        if v:
            out[k] = v
    for k, v in os.environ.items():
        if k.endswith(_API_KEY_SUFFIX) and v and k not in out:
            out[k] = v
    return out


def _file_source(path: str) -> FetchResult:
    """来源②: {base}/secrets.env。KEY=VALUE 行式, # 注释, 支持可选 export 前缀。"""
    if not os.path.exists(path):
        return FetchResult("secrets.env", {}, ErrorKind.NOT_CONFIGURED,
                           f"{path} 不存在")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except UnicodeDecodeError as exc:
        return FetchResult("secrets.env", {}, ErrorKind.REF_INVALID,
                           f"不是 UTF-8 文本: {exc}")
    except OSError as exc:  # 存在但读不了(权限/被占用等)
        return FetchResult("secrets.env", {}, ErrorKind.INTERNAL, repr(exc))

    values: dict[str, str] = {}
    bad: list[str] = []
    empty: list[str] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue  # 空行 / 整行注释
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            bad.append(f"第{lineno}行缺'='")
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip().strip('"').strip("'")  # 与旧 run._load_secrets 同款剥引号
        if not _KEY_RE.fullmatch(k):
            bad.append(f"第{lineno}行 key 非法: {k!r}")
            continue
        if not v:
            empty.append(k)
            continue
        values.setdefault(k, v)  # 文件内先到先得(与 setdefault 语义一致)

    if bad:  # 结构损坏: 合法行照常供出(不炸整体), 但来源要亮 REF_INVALID
        return FetchResult("secrets.env", values, ErrorKind.REF_INVALID,
                           "; ".join(bad) + f"(合法的 {len(values)} 把仍已供出)")
    if not values:  # 空文件 / 只有注释 → 等价未配置
        return FetchResult("secrets.env", {}, ErrorKind.NOT_CONFIGURED,
                           "空文件或只有注释")
    if empty:
        return FetchResult("secrets.env", values, ErrorKind.EMPTY_VALUE,
                           f"空值未供出: {', '.join(empty)}")
    return FetchResult("secrets.env", values)


def load_sources(base: str) -> list[FetchResult]:
    """分层供给(顺序即优先级, 后面的不覆盖前面的已供值)。

    每来源一个 FetchResult; 永不 raise; 单来源损坏不拖垮其他来源。
    本版两来源天然同步(env 读内存 / 文件读盘, 毫秒级)——command 型来源
    加进来时必须带超时, 见模块 docstring 的 120s 纪律。
    """
    results: list[FetchResult] = []
    try:
        results.append(FetchResult("env", _collect_env()))
    except Exception as exc:  # noqa: BLE001 — 永不 raise
        results.append(FetchResult("env", {}, ErrorKind.INTERNAL, repr(exc)))
    results.append(_file_source(os.path.join(str(base), "secrets.env")))
    return results


def resolve(base: str) -> dict[str, str]:
    """合并视图(供 run.py 灌环境): 真环境变量优先, secrets.env 补缺。

    等价旧 run._load_secrets 的产出(逐行解析 + os.environ.setdefault)。
    永不 raise: 任意损坏输入下都返回 dict(可能为空)。
    """
    merged: dict[str, str] = {}
    for res in load_sources(base):
        for k, v in res.values.items():
            merged.setdefault(k, v)  # 顺序即优先级: 先到的来源赢
    return merged


def report(base: str) -> str:
    """人读报告(供启动横幅与 /agentdiff 引导)。只出 key 名/数量/错误分类, 不出值。

    首行是单行摘要: 来源数 · 各来源几把 key(或错误分类) · 缺哪些 key;
    后续行(若有)是各来源错误明细与配置提示。
    """
    results = load_sources(base)
    merged = resolve(base)
    missing = [k for k in known_key_envs() if k not in merged]
    parts = []
    for res in results:
        if res.error is None:
            parts.append(f"{res.source} {len(res.values)} 把")
        elif res.error is ErrorKind.NOT_CONFIGURED:
            parts.append(f"{res.source} 未配置")
        else:
            parts.append(f"{res.source} ⚠{res.error.value}")
    head = f"密钥供给: {len(results)} 来源 · " + " · ".join(parts)
    head += f" · 缺 {', '.join(missing)}" if missing else " · 关心的 key 全齐"
    lines = [head]
    for res in results:
        if res.error not in (None, ErrorKind.NOT_CONFIGURED) and res.detail:
            lines.append(f"└ {res.source}: {res.error.value} — {res.detail}")
    if any(r.error is ErrorKind.NOT_CONFIGURED and r.source == "secrets.env"
           for r in results):
        lines.append("└ 提示: cp secrets.env.example secrets.env 填入 key, "
                     "重启/换终端不再裸奔")
    return "\n".join(lines)
