"""模型路由层：按 provider 表把逻辑角色映射到具体 API。

这就是 Jev 调度判断层的"毫秒分派器"：纯代码、零 LLM、亚秒级——
非思考型路由(该调谁、失败升哪档)永远不烧思考模型的 token。

设计约束（2026-10-03 定版）：
- 贵模型只做"时刻审查"（ASTRA 角色），绝不进热路径；
- 路由表来自 config.yaml 的 providers 段，环境变量可覆盖 key；
- 每次调用写一条 usage 事件到事件流，成本对编排器可见。
- tier 分档（light/mid/heavy）：开跑定档(gate)给 run 判档，本层按档 pick；
  步骤失败沿档升级重试（见 orchestrator）。
- CLI 执行器只承担 worker：planner/reviewer 的兜底链不会静默落到
  有写权限的通道上（key 全缺时直接报错，不假装能审）。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Callable, Optional

from .env import setting

import yaml

# 模型家族档案层: thinking/effort/私有参数"这家怎么发"的声明式分派(见 profiles.py)
from .paths import DEFAULT_CONFIG
from .profiles import clamp_effort, family_for, thinking_kwargs
from .exec_risk import assess_exec_risk
from . import USER_AGENT, cli_observation


KILO_BASE_URL = "https://api.kilo.ai/api/gateway"


def is_trusted_kilo_base(base_url: str) -> bool:
    """Only this literal HTTPS gateway may use the Kilo no-auth dialect."""
    return base_url in (KILO_BASE_URL, KILO_BASE_URL + "/")


class _KiloNoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Kilo redirect denied", headers, fp)


def kilo_urlopen(req: urllib.request.Request, timeout: float):
    """Keep keyless requests on the verified gateway, including after redirects."""
    if req.full_url not in (KILO_BASE_URL + "/models", KILO_BASE_URL + "/chat/completions"):
        raise ValueError("Kilo requires the trusted gateway")
    return urllib.request.build_opener(_KiloNoRedirect()).open(req, timeout=timeout)


def _openai_headers(provider: Provider) -> dict:
    if provider.api == "kilo":
        if provider.kind != "api" or not is_trusted_kilo_base(provider.base_url):
            raise ValueError("Kilo requires the trusted gateway")
        return {"Content-Type": "application/json", "Accept": "application/json",
                "User-Agent": "dsh-our-free-model"}
    return {"Authorization": f"Bearer {provider.api_key}", "Content-Type": "application/json",
            "User-Agent": USER_AGENT}


@dataclass
class Provider:
    name: str
    base_url: str
    api_key: str
    model: str
    role: str = "worker"          # planner | worker | reviewer | free
    tier: str = "mid"             # light | mid | heavy —— Jev 研判按档 pick
    max_tokens: int = 4096
    temperature: float = 0.4
    kind: str = "api"             # api | cli | image
    api: str = "openai"           # openai | anthropic | kilo(固定网关免 key)
    cmd: str = ""                 # kind=cli: 命令模板, prompt 走 stdin
    timeout: int = 600
    allow_risky: bool = False     # kind=cli: true 时执行器风险闸放行破坏模式(自担)
    price_in: float = 0.0         # $ / 1M input tokens(0=未标价,主卡成本栏显示 —)
    price_out: float = 0.0        # $ / 1M output tokens
    price_cache: float = 0.0      # $ / 1M cache-hit input tokens(0=未标价)
    effort: str = ""              # 思考程度(low/medium/high)——配了才随 payload 下发
    extra: dict = field(default_factory=dict)  # 各家私有参数透传(如智谱 thinking.type)

    @property
    def usable(self) -> bool:
        if self.api == "kilo":
            return self.kind == "api" and is_trusted_kilo_base(self.base_url)
        if self.kind == "cli":
            return bool(self.cmd)
        return bool(self.api_key)


def load_providers(config_path: str = DEFAULT_CONFIG) -> dict[str, Provider]:
    cfg = {}
    if os.path.exists(config_path):
        with open(config_path, encoding="utf-8") as fh:
            cfg = yaml.safe_load(fh) or {}
    providers: dict[str, Provider] = {}

    def _build(name: str, spec: dict, key_override: Optional[str] = None) -> None:
        key = key_override or os.environ.get(spec.get("key_env", ""), "") or str(spec.get("api_key") or "")
        providers[name] = Provider(
            name=name,
            base_url=spec.get("base_url", ""),
            api_key=key.strip(),
            model=spec.get("model", ""),
            role=spec.get("role", "worker"),
            tier=str(spec.get("tier", "mid")).lower(),
            max_tokens=int(spec.get("max_tokens", 4096)),
            temperature=float(spec.get("temperature", 0.4)),
            kind=spec.get("kind", "api"),
            api=str(spec.get("api", "openai") or "openai").strip().lower(),
            cmd=spec.get("cmd", ""),
            timeout=int(spec.get("timeout", 600)),
            allow_risky=bool(spec.get("allow_risky", False)),  # YAML 未加引号的 true/false 才是布尔
            price_in=float(spec.get("price_in", 0.0) or 0.0),
            price_out=float(spec.get("price_out", 0.0) or 0.0),
            price_cache=float(spec.get("price_cache", 0.0) or 0.0),
            effort=str(spec.get("effort", "") or "").strip().lower(),
            extra=(spec.get("extra") or {}) if isinstance(spec.get("extra"), dict) else {},
        )

    for name, spec in (cfg.get("providers") or {}).items():
        _build(name, spec)
    # 网页设置页写入的覆盖层(优先于 config.yaml)
    overlay = os.path.join(setting("DATA", "/data"), "providers.json")
    if os.path.exists(overlay):
        try:
            with open(overlay, encoding="utf-8") as fh:
                extra = json.load(fh) or {}
            for name, spec in extra.items():
                if spec.get("deleted"):
                    providers.pop(name, None)  # 网页里删掉的: 墓碑生效, 即使 config.yaml 还有
                    continue
                _build(name, spec, key_override=str(spec.get("api_key") or "") or None)
        except Exception:  # noqa: BLE001 — 覆盖层损坏时回退 config.yaml
            pass
    return providers


class Router:
    """按档位+成本选 provider——角色不绑在模型上, 由主脑编排决定。

    编排层说"这一步是什么角色、什么档", 本层只管从对应 tier 池里挑
    距离最近、同档最便宜的可用模型。provider 配置里的 role 字段已退役
    (仅供人阅读)。红线保留: CLI 执行器只对 worker 开放(不代办研判/审查),
    出图模态不参与文本步骤的挑选。
    """

    TIER_ORDER = {"light": 0, "mid": 1, "heavy": 2, "ultra": 3}

    def __init__(self, providers: dict[str, Provider]):
        self.providers = providers

    def pick(self, requested: Optional[str], role: str = "worker",
             tier: Optional[str] = None) -> Provider:
        if requested and requested in self.providers and self.providers[requested].usable:
            selected = self.providers[requested]
            if selected.kind == "image" or (role != "worker" and selected.kind != "api"):
                raise RuntimeError(f"{role} 角色不能使用 {selected.kind} provider（CLI 只承担 worker）")
            return selected
        cands = self.candidates(role, tier)
        return cands[0]

    def candidates(self, role: str = "worker", tier: Optional[str] = None) -> list:
        """档位池候选(按档距+价排序): 供 pick 与 Jev 步骤级派活共用。"""
        allow_cli = role == "worker"
        want = self.TIER_ORDER.get(tier or "", -1)
        cands = [p for p in self.providers.values()
                 if p.usable and p.kind != "image"
                 and (allow_cli or p.kind == "api")]
        if not cands:
            raise RuntimeError(
                "没有可用的模型 provider"
                if allow_cli else
                f"{role} 角色没有可用的 API provider（CLI 执行器只承担 worker，不代办研判/审查）")
        if want >= 0:  # 档位距离近者优先; 同距离时便宜者优先(成本自洽)
            cands.sort(key=lambda p: (abs(self.TIER_ORDER.get(p.tier, 1) - want),
                                      (p.price_in or 0) + (p.price_out or 0)))
        return cands

    def chat(self, provider: Provider, messages: list[dict],
             on_event: Optional[Callable[[dict], None]] = None) -> str:
        """多轮 messages 调用(会话模式专用), 双方言: openai/anthropic 各走各的格式。"""
        if provider.api == "anthropic":
            system = next((m["content"] for m in messages if m.get("role") == "system"), "")
            turns = [{"role": m["role"], "content": m["content"]}
                     for m in messages if m.get("role") != "system"]
            payload = {"model": provider.model, "max_tokens": provider.max_tokens,
                       "messages": turns}
            if system:
                payload["system"] = system
            else:
                payload.pop("system", None)
            self._anthropic_thinking(payload, provider)  # 家族档案分派 thinking/温度(下同)
            started = time.time()
            last_err: Exception | None = None
            for attempt in range(1, 4):
                try:
                    text, _ = self._anthropic_request(
                        provider, payload, on_event, started, attempt)
                    return text
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    time.sleep(2 * attempt)
            raise RuntimeError(f"会话调用失败({provider.name}): {last_err or 'unknown'}")
        payload = {
            "model": provider.model,
            "messages": messages,
            "max_tokens": provider.max_tokens,
            "temperature": provider.temperature,
        }
        req = urllib.request.Request(
            provider.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=_openai_headers(provider),
            method="POST",
        )
        started = time.time()
        last_err: Exception | None = None
        for attempt in range(1, 4):
            call_id = uuid.uuid4().hex[:16]  # 重试=新请求新归属 ID
            fact_emitted = False
            try:
                opener = kilo_urlopen if provider.api == "kilo" else urllib.request.urlopen
                with opener(req, timeout=300) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                text = body["choices"][0]["message"].get("content") or ""
                if on_event:
                    fact_emitted = True
                    on_event({"type": "model.call", "provider": provider.name,
                              "model": provider.model, "attempt": attempt,
                              "call_id": call_id,
                              "latency_s": round(time.time() - started, 1),
                              "usage": body.get("usage", {}), "outcome": "ok"})
                if not text.strip():
                    raise RuntimeError("空返回")
                return text
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if on_event and not fact_emitted:  # 失败请求也要有调用事实
                    on_event({"type": "model.call", "provider": provider.name,
                              "model": provider.model, "attempt": attempt,
                              "call_id": call_id,
                              "latency_s": round(time.time() - started, 1),
                              "usage": {}, "usage_missing": True,
                              "cost_unknown": True, "outcome": "error",
                              "error_class": type(exc).__name__})
                time.sleep(2 * attempt)
        raise RuntimeError(f"会话调用失败({provider.name}): {last_err or 'unknown'}")

    def call(
        self,
        provider: Provider,
        system: str,
        user: str,
        on_event: Optional[Callable[[dict], None]] = None,
        workspace=None,
        cwd=None,
    ) -> str:
        ws = workspace if workspace is not None else cwd
        if provider.kind == "cli":
            return self._call_cli(provider, system, user, on_event, workspace=ws)
        if provider.kind == "image":
            return self._call_image(provider, user, on_event)
        if provider.api == "anthropic":
            return self._call_anthropic(provider, system, user, on_event)
        return self._call_api(provider, system, user, on_event)

    def _call_cli(self, provider: Provider, system: str, user: str,
                  on_event: Optional[Callable[[dict], None]] = None,
                  workspace=None, cwd=None) -> str:
        """CLI 执行器(hermes/zcode/claude...): prompt=system+user 走 stdin, stdout=结果。

        这是"会干活"的通道——执行器带工具能力, 可在目标机真实读写文件/跑命令,
        不只是产出文本。失败不重试(CLI 调用昂贵且慢), 错误带 stderr 尾部上抛。
        """
        import shlex
        prompt = f"[系统指令]\n{system}\n\n[任务]\n{user}"
        verdict, hits = assess_exec_risk(prompt)
        if verdict == 'blocked' and not provider.allow_risky:
            if on_event:
                on_event({'type': 'step.risk_gate', 'verdict': verdict, 'hits': hits[:5],
                          'provider': provider.name, 'allowed': False, 'boundary': 'cli-send'})
            raise RuntimeError(f'执行器风险闸拦截({provider.name}): 命中破坏模式 {hits[:3]}')
        argv = shlex.split(provider.cmd)
        ws = workspace if workspace is not None else cwd
        child_env = None
        if ws is not None:
            if not isinstance(ws, (str, os.PathLike)) or not os.fspath(ws).strip():
                raise ValueError('CLI workspace must be a nonempty directory')
            ws = os.path.realpath(ws)
            if not os.path.isdir(ws):
                raise ValueError('CLI workspace must be an existing directory')
            child_env = {**os.environ, 'AGENTDIFF_EXECUTION_WORKSPACE': ws, 'AGENT_TREE_EXECUTION_WORKSPACE': ws}
        started = time.time()
        call_id = uuid.uuid4().hex[:16]
        try:
            outcome = cli_observation.run_cli_observed(
                argv, prompt.encode("utf-8"),
                timeout_s=max(1, int(provider.timeout or 600)),
                cwd=ws, env=child_env)
        except OSError as exc:
            raise RuntimeError(f"CLI执行器失败({provider.name}): {exc}") from exc
        latency = round(time.time() - started, 1)
        out = outcome.stdout.strip()

        native = None
        if outcome.usage_messages:
            # 每个实际子请求独立 call_id(parent-n序号, 随事件持久化即稳定),
            # parent_call_id 单列 — 外层占位不与子请求同 ID, 重放才能各自对账
            native = []
            for i, message in enumerate(outcome.usage_messages):
                entry = cli_observation.normalize_native_usage(
                    message, f"{call_id}-n{i + 1}")
                if entry:
                    entry["parent_call_id"] = call_id
                    native.append(entry)
            native = native or None

        def call_fact(outcome_str: str) -> None:
            if not on_event:
                return
            if native:  # 失败/超时前已采到的真实用量也保留, 不因失败清零
                usage_value = {"kind": "cli_native", "native": native}
                usage_missing = False
            else:
                usage_value = {"kind": "cli"}
                usage_missing = True
            on_event({
                "type": "model.call", "provider": provider.name,
                "model": provider.model or "cli", "attempt": 1,
                "call_id": call_id, "latency_s": latency,
                "usage": usage_value,
                "usage_missing": usage_missing, "cost_unknown": True,
                "outcome": outcome_str})

        if outcome.terminal is not None:
            t = outcome.terminal
            if on_event:
                on_event({"type": "cli.terminal_observed",
                          "provider": provider.name,
                          "model": provider.model or "cli", "call_id": call_id,
                          "observer": cli_observation.ADAPTER_VERSION,
                          "latency_s": latency,
                          "returncode": outcome.returncode, **t})
            # B1: 终局错误永远不是成功 — 即便 rc=0 且有部分 stdout, 部分输出
            # 不得当作可交付结果; 观测(含限流与部分输出)已留痕, 这里硬停。
            call_fact("error")
            raise cli_observation.CliTerminalError(
                f"CLI执行器终局错误({provider.name}, rc={outcome.returncode}, "
                f"category={t['category']}): {t['reason'] or '无原因输出'}",
                category=t["category"], status_code=t.get("status_code"))
        if outcome.timed_out:
            call_fact("timeout")
            raise RuntimeError(f"CLI执行器超时({provider.timeout}s): {provider.name}")
        if outcome.returncode != 0 or not out:
            err = (outcome.stderr_tail or "").strip()[-200:]
            call_fact("error")
            raise RuntimeError(f"CLI执行器失败({provider.name}, rc={outcome.returncode}): {err or '空返回'}")
        if on_event:
            on_event({
                "type": "model.call", "provider": provider.name,
                "model": provider.model or "cli", "attempt": 1,
                "call_id": call_id, "latency_s": latency,
                "usage": ({"kind": "cli_native", "native": native}
                          if native else {"kind": "cli"}),
                "usage_missing": native is None,
                "cost_unknown": True, "outcome": "ok"})
        return out

    def _call_image(self, provider: Provider, user: str,
                    on_event: Optional[Callable[[dict], None]] = None) -> str:
        """出图层(OpenAI 兼容 images/generations)。user 尾部 1200 字作出图 prompt,
        返回 markdown 图片引用回流给调用方(skill.result/步骤产物)。"""
        import base64
        import binascii
        prompt = (user or "")[-1200:].strip() or provider.model
        payload = {"model": provider.model, "prompt": prompt, "n": 1}
        req = urllib.request.Request(
            provider.base_url.rstrip("/") + "/images/generations",
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {provider.api_key}",
                     "Content-Type": "application/json", "User-Agent": USER_AGENT},
            method="POST")
        started = time.time()
        call_id = uuid.uuid4().hex[:16]
        try:
            with urllib.request.urlopen(req, timeout=provider.timeout) as resp:
                data = json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001 — 统一成 RuntimeError 走调用方的错误分类
            if on_event:  # 失败请求也要有调用事实
                on_event({"type": "model.call", "provider": provider.name,
                          "model": provider.model, "attempt": 1,
                          "call_id": call_id,
                          "latency_s": round(time.time() - started, 1),
                          "usage": {"kind": "image"}, "usage_missing": True,
                          "cost_unknown": True, "outcome": "error",
                          "error_class": type(exc).__name__})
            raise RuntimeError(f"出图失败({provider.name}): {exc}") from exc
        if on_event:
            on_event({"type": "model.call", "provider": provider.name,
                      "model": provider.model, "attempt": 1,
                      "call_id": call_id,
                      "latency_s": round(time.time() - started, 1),
                      "usage": {"kind": "image"}, "outcome": "ok"})
        return image_markdown(data, provider.name)


    # ── Anthropic 方言(/v1/messages): 与 OpenAI 格式不通用 ──
    # 差异: x-api-key + anthropic-version 头(非 Bearer); system 顶层字段(非 messages 角色);
    # max_tokens 必填; 响应是 content[] 块; usage 叫 input_tokens/output_tokens。
    # base_url 填根(https://api.anthropic.com), 填到 /v1 也兼容。
    ANTHROPIC_THINKING_BUDGET = {"high": 8000, "medium": 4000, "low": 1000}

    def _anthropic_thinking(self, payload: dict, provider: Provider) -> None:
        """按模型家族档案(app/profiles.py)分派 anthropic payload 的 thinking/温度。

        chat() 与 _call_anthropic() 两处调用点共用——原来这份 if 在两边各抄一份。
        家族策略语义(踩坑出处见 profiles.py 各档案的 notes):
        - omit(强制思考模型如 opus): 发 disabled 会 400 → 整个 thinking 键不发,
          服务端按自家默认思考; 没发思考键=普通调用, 温度照发。
        - passthrough: anthropic 方言历史上不消费 provider.extra(私有参数是
          openai 兼容层的概念), 档案也不掺和 → 无 thinking 键, 温度照发。
        - enabled_budget: effort→budget 旧式映射(即本类 ANTHROPIC_THINKING_BUDGET),
          有预算才发键并把 max_tokens 抬到 budget+1000(思考吃 completion 预算);
          没配 effort 退化为温度照发——与档案层上线前行为逐字节一致。
        - between_tools / adaptive: 发对应 type 字面量, thinking 激活 → 温度省略
          (Anthropic 规定 thinking 与 temperature 互斥), max_tokens 不动(无预算可抬)。
        - disabled: 明确关思考 → 发 disabled; 没思考就谈不上互斥, 温度照发。
        """
        profile = family_for(provider.model)
        budget = self.ANTHROPIC_THINKING_BUDGET.get(provider.effort)
        if profile.thinking in ("omit", "passthrough"):
            payload["temperature"] = provider.temperature
            return
        tk = thinking_kwargs(profile, provider, budget)
        if tk:
            payload.update(tk)
            if profile.thinking == "enabled_budget" and budget:
                payload["max_tokens"] = max(provider.max_tokens, budget + 1000)
            if profile.thinking != "disabled":  # disabled=没思考, 温度不算互斥
                payload.pop("temperature", None)
        else:
            payload["temperature"] = provider.temperature

    def _anthropic_url(self, base_url: str, path: str) -> str:
        base = base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        return base + path

    def _anthropic_headers(self, provider: Provider) -> dict:
        return {"x-api-key": provider.api_key,
                "anthropic-version": "2023-06-01",
                "User-Agent": USER_AGENT,
                "Content-Type": "application/json"}

    def _anthropic_request(self, provider: Provider, payload: dict,
                           on_event, started: float, attempt: int = 1) -> tuple[str, dict]:
        req = urllib.request.Request(
            self._anthropic_url(provider.base_url, "/v1/messages"),
            data=json.dumps(payload).encode("utf-8"),
            headers=self._anthropic_headers(provider), method="POST")
        call_id = uuid.uuid4().hex[:16]  # 每次真实请求独立归属
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            if on_event:  # 失败请求也要有调用事实
                on_event({"type": "model.call", "provider": provider.name,
                          "model": provider.model, "attempt": attempt,
                          "call_id": call_id,
                          "latency_s": round(time.time() - started, 1),
                          "usage": {}, "usage_missing": True,
                          "cost_unknown": True, "outcome": "error",
                          "error_class": type(exc).__name__})
            raise
        text = "".join(b.get("text", "") for b in (body.get("content") or [])
                       if b.get("type") == "text")
        u = body.get("usage") or {}
        usage = {"prompt_tokens": int(u.get("input_tokens") or 0),
                 "completion_tokens": int(u.get("output_tokens") or 0),
                 "reasoning_tokens": 0,
                 "cache_read_tokens": int(u.get("cache_read_input_tokens") or 0)}
        if on_event:
            on_event({"type": "model.call", "provider": provider.name,
                      "model": provider.model, "attempt": attempt,
                      "call_id": call_id,
                      "latency_s": round(time.time() - started, 1),
                      "usage": usage, "outcome": "ok"})
        if not text.strip():
            raise RuntimeError("空返回")
        return text, usage

    def _call_anthropic(self, provider: Provider, system: str, user: str,
                        on_event: Optional[Callable[[dict], None]] = None) -> str:
        payload = {"model": provider.model, "max_tokens": provider.max_tokens,
                   "system": system, "messages": [{"role": "user", "content": user}]}
        self._anthropic_thinking(payload, provider)  # 家族档案分派 thinking/温度
        started = time.time()
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                text, _ = self._anthropic_request(provider, payload, on_event, started, attempt)
                return text
            except Exception as exc:  # noqa: BLE001 — 三次内重试一切网络/接口错误
                last_err = exc
                time.sleep(2 * attempt)
        raise RuntimeError(f"模型调用失败({provider.name}): {last_err or 'unknown'}")

    def _call_api(
        self,
        provider: Provider,
        system: str,
        user: str,
        on_event: Optional[Callable[[dict], None]] = None,
    ) -> str:
        payload = {
            "model": provider.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max(provider.max_tokens, 8192),  # 推理模型的思考也吃 max_tokens, 太小→正文为空
            "temperature": provider.temperature,
        }
        profile = family_for(provider.model)  # 家族档案: 这家的 thinking/effort 怎么发
        if provider.effort:  # 思考程度: OpenAI 兼容字段; 端点不认就删掉该 provider 的 effort 配置
            payload["reasoning_effort"] = clamp_effort(profile, provider.effort)
        if provider.extra:  # 各家私有参数透传(智谱 thinking / Kimi / 火山…), config 显式给的优先
            payload.update(provider.extra)
        if profile.thinking == "disabled" and "thinking" not in payload:
            # 档案声明这家默认关思考、而 config 又没显式给 extra 时兜底合并——
            # 新通道忘配 extra 也不再踩"推理器烧光 max_tokens=空返回"的坑
            # (deepseek-v4-pro 实测, 出处见 profiles.py 档案 notes)。config 给了就不动。
            payload.update(thinking_kwargs(profile, provider, None))
        req = urllib.request.Request(
            provider.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=_openai_headers(provider),
            method="POST",
        )
        started = time.time()
        last_err: Exception | None = None
        for attempt in range(1, 4):
            call_id = uuid.uuid4().hex[:16]  # 每次真实请求独立归属; 重试=新请求新 ID
            fact_emitted = False
            try:
                opener = kilo_urlopen if provider.api == "kilo" else urllib.request.urlopen
                with opener(req, timeout=300) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                text = body["choices"][0]["message"].get("content") or ""
                if on_event:
                    fact_emitted = True
                    u = body.get("usage") or {}
                    on_event({
                        "type": "model.call",
                        "provider": provider.name,
                        "model": provider.model,
                        "attempt": attempt,
                        "call_id": call_id,
                        "latency_s": round(time.time() - started, 1),
                        "usage": {
                            "prompt_tokens": int(u.get("prompt_tokens") or 0),
                            "completion_tokens": int(u.get("completion_tokens") or 0),
                            "reasoning_tokens": int(
                                (u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0),
                            **({'cost': u['cost']} if 'cost' in u else {}),
                        },
                        "outcome": "ok",
                    })
                if not text.strip():
                    raise RuntimeError("空返回")
                return text
            except Exception as exc:  # noqa: BLE001 — 三次内重试一切网络/接口错误
                last_err = exc
                if on_event and not fact_emitted:  # 失败请求也要有调用事实
                    on_event({"type": "model.call", "provider": provider.name,
                              "model": provider.model, "attempt": attempt,
                              "call_id": call_id,
                              "latency_s": round(time.time() - started, 1),
                              "usage": {}, "usage_missing": True,
                              "cost_unknown": True, "outcome": "error",
                              "error_class": type(exc).__name__})
                time.sleep(2 * attempt)
        raise RuntimeError(f"模型调用失败({provider.name}): {last_err or 'unknown'}")


# 模型知识表: probe 拉到模型列表后按前缀匹配,填充"擅长什么/参考价"。
# 价格为编写时的公开参考价($/1M, in/out/cache-hit), 以各家官网实时页为准; 未知=0 请手填。



def image_markdown(resp: dict, provider_name: str) -> str:
    """images/generations 响应 → markdown 引用。url 直接引;b64 落盘到
    $AGENTDIFF_DATA/images/。解析不出抛 RuntimeError(走错误分类)。"""
    import base64
    import binascii
    items = (resp or {}).get("data") or []
    if not items:
        raise RuntimeError(f"出图失败({provider_name}): 空返回")
    first = items[0]
    url = first.get("url")
    if url:
        return f"![image]({url})"
    b64 = first.get("b64_json")
    if b64:
        out_dir = os.path.join(setting("DATA", "/data"), "images")
        os.makedirs(out_dir, exist_ok=True)
        stem = time.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
        try:
            raw = base64.b64decode(b64)
        except (binascii.Error, ValueError) as exc:
            raise RuntimeError(f"出图失败({provider_name}): b64 解码失败") from exc
        path = os.path.join(out_dir, f"{stem}.png")
        with open(path, "wb") as fh:
            fh.write(raw)
        return f"![image](/data/images/{stem}.png)"
    raise RuntimeError(f"出图失败({provider_name}): 响应里既无 url 也无 b64_json")

MODEL_CATALOG = [
    {"match": "glm-5", "family": "智谱", "strengths": "中文/代码/Agentic, 便宜",
     "price_in": 0.6, "price_out": 2.2, "price_cache": 0.11},
    {"match": "glm-4", "family": "智谱", "strengths": "中文通用, 便宜",
     "price_in": 0.5, "price_out": 1.0, "price_cache": 0.06},
    {"match": "cogview", "family": "智谱", "strengths": "文生出图",
     "price_in": 0.0, "price_out": 0.0, "price_cache": 0.0},
    {"match": "kimi", "family": "Kimi", "strengths": "超长上下文/资料研读",
     "price_in": 0.9, "price_out": 3.5, "price_cache": 0.15},
    {"match": "deepseek-chat", "family": "DeepSeek", "strengths": "代码/通用, 极便宜",
     "price_in": 0.27, "price_out": 1.1, "price_cache": 0.07},
    {"match": "deepseek-reasoner", "family": "DeepSeek", "strengths": "深度推理, 便宜档里最强思考",
     "price_in": 0.55, "price_out": 2.2, "price_cache": 0.14},
    {"match": "gpt-5", "family": "OpenAI", "strengths": "综合最强档, 贵",
     "price_in": 2.0, "price_out": 10.0, "price_cache": 0.5},
    {"match": "claude-opus", "family": "Anthropic", "strengths": "Agent 编排/长程任务最强",
     "price_in": 5.0, "price_out": 25.0, "price_cache": 0.5},
    {"match": "claude-sonnet", "family": "Anthropic", "strengths": "编码主力, 中档价",
     "price_in": 1.0, "price_out": 5.0, "price_cache": 0.1},
    {"match": "claude-haiku", "family": "Anthropic", "strengths": "快而便宜的小步活",
     "price_in": 0.3, "price_out": 1.2, "price_cache": 0.03},
    {"match": "qwen", "family": "通义", "strengths": "中文/多语言, 便宜",
     "price_in": 0.4, "price_out": 1.2, "price_cache": 0.08},
    {"match": "gemini", "family": "Google", "strengths": "多模态/长文",
     "price_in": 1.0, "price_out": 4.0, "price_cache": 0.25},
]


def match_model(model_id: str) -> dict:
    mid = (model_id or "").lower()
    from .model_capabilities import profile_for
    profile = profile_for(model_id)
    family = '未知'
    strengths = '—(请手填价格与用途)'
    for e in MODEL_CATALOG:
        if e["match"] in mid:
            family, strengths = e['family'], e['strengths']+' (旧家族标签，具体版本未核实)'
            break
    if profile.get('strengths'):
        strengths = '/'.join(profile['strengths'])
    # A fuzzy family table is never a supplier price source. Probe live prices
    # below can override these unknown values when the API supplies a tariff.
    return {'family':family, 'strengths':strengths, 'price_in':0.0,
            'price_out':0.0, 'price_cache':0.0,
            'sources':profile.get('sources', []), 'checked_at':profile.get('checked_at')}


def probe_models(base_url: str, api_key: str, timeout: float = 8.0,
                 api: str = "openai") -> list[dict]:
    """拉模型列表并附上知识表(擅长/参考价)。双方言:
    openai → GET {base}/models(Bearer); anthropic → GET {base}/v1/models(x-api-key)。
    本地 llama.cpp/ollama/vLLM 都实现 /models, 同一入口可探(key 随意填 local)。
    """
    if api == "anthropic":
        base = base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        url = base + "/v1/models?limit=100"
        req = urllib.request.Request(url, headers={
            "x-api-key": api_key or "", "anthropic-version": "2023-06-01",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) agentdiff/1.0"})
    else:
        url = base_url.rstrip("/") + "/models"
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {api_key or 'local'}", "Content-Type": "application/json",
            # 部分 WAF(Cloudflare, 如 opencode.ai)拒 python-urllib 默认 UA → 403
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) agentdiff/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode())
    items = data.get("data") or data.get("models") or []
    out = []
    for it in items:
        mid = str((it.get("id") if isinstance(it, dict) else it) or "")
        if not mid:
            continue
        e = match_model(mid)
        row = {"id": mid, "family": e["family"], "strengths": e["strengths"],
               "price_in": e["price_in"], "price_out": e["price_out"],
               "price_cache": e["price_cache"], "desc": "", "price_source": "static"}
        # 官方目录(OpenRouter 等) 有真字段: 描述/真价/上下文——知识表是静态参考价(过期风险)
        if isinstance(it, dict):
            if it.get("description"):
                row["desc"] = str(it["description"])[:400]
            pr = it.get("pricing") or {}
            try:
                pin = float(pr.get("prompt") or 0); pout = float(pr.get("completion") or 0)
                if pin or pout:
                    row["price_in"] = round(pin * 1e6, 3)      # OpenRouter 报美元/token, 换算 $/1M
                    row["price_out"] = round(pout * 1e6, 3)
                    row["price_cache"] = round(float(pr.get("input_cache_read") or 0) * 1e6, 3)
                    row["price_source"] = "live"               # 官方目录真价, 覆盖静态参考价
            except (TypeError, ValueError):
                pass
            if it.get("context_length"):
                row["ctx"] = int(it["context_length"])
        out.append(row)
    return out
