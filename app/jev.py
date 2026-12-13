"""真·Jev 接入层：jevmodel.org 的 System One 决策模型。

它不是 LLM——是专做判断的小模型：喂 state + 问题(Choice/Noul/Score),
返回校准概率,毫秒级。LLM 自报的 confidence 是著名的不准,校准概率才是
fork 层 sharp/split 路由该有的输入。

fail-open：无 key、超时、任何异常一律返回空——调用方回退到 LLM 研判,
决策模型不可用永远不挡编排。

版本钉死：默认模型钉在具体版本号(jev-1.13.0)而非 jev-latest 浮动指针——
模型/评分规则变更可重放,同一份输入永远判出同一份分布。

批量问询是设计单元：一个问题是一次 demo,一整组一次发才是专业用法——
batch() 把多道问题装进一次请求,服务端并行作答且问题间互不污染。
"""
from __future__ import annotations

import json
import os
import urllib.request
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Optional
from . import USER_AGENT

# 版本钉死：模型/评分规则变更可重放——升级版本是显式动作,不是被动漂移
JEV_URL = os.environ.get("JEV_BASE_URL", "https://jevmodel.org/v1/systemone")
JEV_MODEL = os.environ.get("JEV_MODEL", "jev-1.13.0")

_call_observer = ContextVar("jev_call_observer", default=None)


@contextmanager
def observe_calls(observer):
    """Bind attribution to this invocation, never mutate a shared Jev client.

    Nested calls restore the previous binding, including on cancellation. Thread
    workers must enter their own scope; callbacks are not shared across threads.
    """
    token = _call_observer.set(observer)
    try:
        yield
    finally:
        _call_observer.reset(token)


@dataclass
class Choice:
    """choose_full 的完整应答: 不止选项,还有整张分布与险胜警报。"""

    choice: str          # 选中的选项
    confidence: float    # 模型自报置信
    probabilities: dict  # {选项: 概率}
    margin: float        # 前两名概率差(险胜警报); 候选<2 时为 1.0


def _as_number(v):
    """宽松数值提取: 裸数值/数字串直取, dict 沿 score→value 链下钻。

    取不到证据返回 None——调用方宁可拿 None 也不该猜一个数。
    """
    if v is None:
        return None
    if isinstance(v, dict):
        for k in ("score", "value"):
            if k in v:
                return _as_number(v[k])
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class JevClient:
    """决策模型客户端, 两种形态(2026-10 用户需求: 支持本地决策模型):

    - systemone: jevmodel.org / OpenRouter key, System One 协议(原生校准概率);
    - local:     llama.cpp/vLLM/Ollama/中转站等 OpenAI 兼容端点,
                 data/jev.json = {"mode":"local","base_url":...,"model":...,"api_key":...}。
                 choice/score 靠提示词+JSON 解析, 解析失败一律 fail-open(None/默认)。
    """

    def __init__(self, timeout: float = 4.0, data_base: str = ""):
        self.timeout = timeout
        self.data_base = data_base
        self.mode = "systemone"
        # key 来源优先级: JEVMODEL_API_KEY > JEV_API_KEY > OPENROUTER_API_KEY > /data/jev.json
        self.api_key = (os.environ.get("JEVMODEL_API_KEY")
                        or os.environ.get("JEV_API_KEY")
                        or os.environ.get("OPENROUTER_API_KEY") or "")
        cfg = {}
        if data_base:
            try:
                with open(os.path.join(data_base, "jev.json"), encoding="utf-8") as fh:
                    cfg = json.load(fh) or {}
            except Exception:  # noqa: BLE001 — 无文件/损坏按空配置
                cfg = {}
        if not self.api_key:
            self.api_key = str(cfg.get("api_key") or "")
        if str(cfg.get("mode") or "") == "local" and cfg.get("base_url") and cfg.get("model"):
            self.mode = "local"
            self.base_url = str(cfg["base_url"]).rstrip("/")
            self.model = str(cfg["model"])
            self.local_key = str(cfg.get("api_key") or os.environ.get("JEV_LOCAL_KEY") or "local")

    def available(self) -> bool:
        if self.mode == "local":
            return True
        return bool(self.api_key)

    def ask(self, state: dict, questions: dict) -> dict:
        if self.mode == "local":
            return self._ask_local(state, questions)
        body = json.dumps({"model": JEV_MODEL, "state": state,
                           "questions": questions}).encode()
        req = urllib.request.Request(
            JEV_URL, data=body, method="POST",
            headers={"Authorization": f"Bearer {self.api_key}",
                     "User-Agent": USER_AGENT,
                     "Content-Type": "application/json"})
        call_id = uuid.uuid4().hex[:16]  # 每次真实请求独立归属(Choice/Score/风险 q 同出口)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001 — 先留调用事实再交给上层 fail-open
            self._observe_failure(call_id, JEV_MODEL, exc)
            raise
        self._observe_usage(data, JEV_MODEL, call_id)
        return data.get("answers") or data.get("decisions") or {}

    def _observe_usage(self, data: dict, model: str,
                       call_id: Optional[str] = None) -> None:
        observer = _call_observer.get() or getattr(self, 'on_event', None)
        if not callable(observer):
            return
        usage = data.get('usage') or {}
        try:
            observer({'type':'model.call', 'provider':'jev', 'model':model,
                      'call_id': call_id, 'usage_source': 'jev',
                      'usage': {**usage,
                                'prompt_tokens':usage.get('input_tokens', usage.get('prompt_tokens')),
                                'completion_tokens':usage.get('output_tokens', usage.get('completion_tokens'))},
                      'usage_missing':not bool(usage), 'cost_unknown':True,
                      'cost_source':'unknown-decision-channel', 'outcome':'ok'})
        except Exception:  # Observability must not change Jev fail-open semantics.
            pass

    def _observe_failure(self, call_id: str, model: str, error: Exception) -> None:
        """失败/超时的 Jev 请求也留调用事实(usage 缺失, 不补零), 仍 fail-open。"""
        observer = _call_observer.get() or getattr(self, 'on_event', None)
        if not callable(observer):
            return
        try:
            observer({'type':'model.call', 'provider':'jev', 'model':model,
                      'call_id': call_id, 'usage_source': 'jev',
                      'usage': {}, 'usage_missing': True, 'cost_unknown': True,
                      'cost_source':'unknown-decision-channel', 'outcome':'error',
                      'error_class': type(error).__name__})
        except Exception:
            pass

    def _ask_local(self, state: dict, questions: dict) -> dict:
        """OpenAI 兼容端点上的决策: 题目序列化进 prompt, 约定 JSON 回答。

        解析失败抛异常, 与 systemone 网络异常同路(上层 fail-open)。
        """
        prompt = (
            "你是决策路由模型。根据 state 与题目做选择/评分, 只输出一个 JSON 对象,\n"
            '形如 {"answers": {题目id: {"choice": 选项, "score": 0到1小数}}}, 不要多余文字。\n'
            "choice 型题: 从该题 criteria 里选最贴切的键; score 型题: 给 0-1 概率分。\n\n"
            "state: " + json.dumps(state, ensure_ascii=False) + "\n"
            "questions: " + json.dumps(questions, ensure_ascii=False))
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
        }).encode()
        req = urllib.request.Request(
            self.base_url + "/chat/completions", data=body, method="POST",
            headers={"Authorization": f"Bearer {self.local_key}",
                     "User-Agent": USER_AGENT,
                     "Content-Type": "application/json"})
        call_id = uuid.uuid4().hex[:16]
        try:
            with urllib.request.urlopen(req, timeout=max(self.timeout, 30)) as resp:
                data = json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001 — 先留调用事实再交给上层 fail-open
            self._observe_failure(call_id, self.model, exc)
            raise
        self._observe_usage(data, self.model, call_id)
        text = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("本地决策模型没回 JSON")
        answers = (json.loads(text[start:end + 1]) or {}).get("answers") or {}
        return answers

    def choose_full(self, state: dict, instructions: str,
                    criteria: dict[str, str]) -> Optional[Choice]:
        """Choice 型问题 → 完整分布 Choice(不止选项,还有整张概率与险胜警报)。

        margin = probabilities 排序后第一名减第二名; 候选<2 时为 1.0
        (只有一个候选就谈不上险胜)。不可用/异常/解析失败 → None(fail-open 不变)。
        """
        if not self.available():
            return None
        try:
            answers = self.ask(state, {"route": {
                "type": "choice", "instructions": instructions, "criteria": criteria}})
            a = (answers or {}).get("route") or {}
            choice = str(a.get("choice") or "")
            if not choice:  # 解析不出选项 = 解析失败, 与异常同路
                return None
            probs = {str(k): float(v)
                     for k, v in (a.get("probabilities") or {}).items()}
            try:  # 自报置信缺失/损坏 → 拿选中项的校准概率兜底(宽松形状)
                conf = float(a.get("confidence"))
            except (TypeError, ValueError):
                conf = float(probs.get(choice, 0.0) or 0.0)
            vals = sorted(probs.values(), reverse=True)
            margin = (vals[0] - vals[1]) if len(vals) >= 2 else 1.0
            return Choice(choice=choice, confidence=conf,
                          probabilities=probs, margin=margin)
        except Exception:  # noqa: BLE001 — fail-open
            return None

    def choose(self, state: dict, instructions: str,
               criteria: dict[str, str]) -> tuple[str, float]:
        """Choice 型问题 → (选项, 校准概率)。不可用/异常返回 ("", 0.0)。

        向后兼容签名: 内部委托 choose_full 取完整分布, 语义与旧版一致——
        选中项的校准概率优先, 分布缺失/没这项才退回模型自报置信。
        """
        ch = self.choose_full(state, instructions, criteria)
        if ch is None:
            return "", 0.0
        p = float(ch.probabilities.get(ch.choice, ch.confidence) or ch.confidence)
        return ch.choice, p

    def score(self, state: dict, instructions: str,
              legend: dict[str, str]) -> Optional[float]:
        """Score 型问题 → float 分值(legend 锚定量表含义)。不可用/异常 → None。

        响应解析兼容 {"q":{"score":x}} 与 {"q":{"value":x}}, 也兼容 q 下面
        直接是裸数值/数字串、应答没有 q 包装等宽松形状——拿不到证据返回 None。
        """
        if not self.available():
            return None
        try:
            levels = [v for _, v in sorted(legend.items(), key=lambda item: int(item[0]))]
            answers = self.ask(state, {"q": {"type": "score", "instructions": instructions,
                                             "criteria": levels}})
            v = _as_number((answers or {}).get("q"))
            if v is None:  # 宽松形状: 没有 q 包装时把整个应答当题面负载再试一次
                v = _as_number(answers)
            return v
        except Exception:  # noqa: BLE001 — fail-open
            return None

    def noul(self, state: dict, instructions: str) -> float:
        """是非型问题 → p(是)。不可用/异常返回 -1(调用方须区分"不可用"与"否")。"""
        if not self.available():
            return -1.0
        try:
            answers = self.ask(state, {"q": {"type": "noul", "instructions": instructions}})
            v = (answers.get("q") or {}).get("noul")
            if isinstance(v, dict):  # 某些返回形状是 {"true": p, "false": q}
                return float(v.get("true", 0.0))
            return float(v or 0.0)
        except Exception:  # noqa: BLE001 — fail-open
            return -1.0

    def batch(self, state: dict, questions: dict) -> dict:
        """批量问询(ask 的语义别名): 一次请求带多道问题, 服务端并行作答且问题间隔离。

        批量问询是设计单元：一个问题是一次 demo，一整组一次发才是专业用法。
        返回 {问题名: 答案}; 不可用/异常 → {}(fail-open), 绝不 raise。
        """
        if not self.available():
            return {}
        try:
            return self.ask(state, questions)
        except Exception:  # noqa: BLE001 — fail-open
            return {}

    def pick_skill(self, context: str, catalog: dict[str, dict]) -> tuple[str, float]:
        """技能路由(编排层的核心 fork): 在技能目录上做 Choice。

        catalog: {skill_id: skill},候选项=技能 id+任务描述。sharp 由调用方按
        阈值判定。不可用/异常/目录为空 → ("", 0.0),调用方回退主模型自选。
        """
        if not self.available() or not catalog:
            return "", 0.0
        # 文件夹描述进 criteria: 用户给分类写的"这个文件夹管什么"是路由最强信号
        cat_descs = {}
        if self.data_base:
            try:
                with open(os.path.join(self.data_base, "skill_cats_desc.json"),
                          encoding="utf-8") as fh:
                    cat_descs = json.load(fh) or {}
            except Exception:  # noqa: BLE001
                cat_descs = {}

        def _crit(sid: str, s: dict) -> str:
            base = (s.get("task") or s.get("name") or sid)[:120]
            cat = str(s.get("cat") or "")
            desc = str(cat_descs.get(cat) or "").strip()
            if desc:
                return f"[{cat}·{desc}] {base}"
            return f"[{cat}] {base}" if cat else base

        criteria = {sid: _crit(sid, s) for sid, s in catalog.items()}
        return self.choose(
            {"context": context[:1500]},
            "当前任务上下文最需要哪个技能出场? 只选目录里存在的, 拿不准就选最贴近的。",
            criteria)
