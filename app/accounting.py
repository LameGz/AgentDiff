"""Cumulative usage projection reconstructed from model.call facts."""
from __future__ import annotations

import threading
import math


class UsageLedger:
    def __init__(self, router, history=()):
        self.providers = getattr(router, 'providers', {})
        self.usage = {'prompt': 0, 'completion': 0, 'reasoning': 0}
        self.cost = 0.0
        self.lock = threading.Lock()
        self._seen_calls = set()
        for event in history:
            self.record(event)

    def record(self, event):
        if event.get('type') != 'model.call':
            return dict(event)
        call_id = event.get('call_id')
        if call_id:
            # 重复上报保留原 ID 只记一次; 重试是新请求新 ID, 照常累计。
            if call_id in self._seen_calls:
                return dict(event)
            self._seen_calls.add(call_id)
        usage = event.get('usage') or {}
        native = usage.get('native') if isinstance(usage.get('native'), list) else None
        pt = int(usage.get('prompt_tokens') or 0)
        ct = int(usage.get('completion_tokens') or 0)
        rt = int(usage.get('reasoning_tokens') or 0)
        cached = int(usage.get('cache_read_tokens') or 0)
        if native:
            # CLI 原生子请求各自带独立 call_id: token 从子调用展开入账,
            # 外层占位本身没有 token, 不与子调用双计; 子 ID 去重后全已
            # 记过 → 整条是重复上报。
            fresh = []
            for entry in native:
                if not isinstance(entry, dict):
                    continue
                child_id = entry.get('call_id')
                if child_id:
                    if child_id in self._seen_calls:
                        continue
                    self._seen_calls.add(child_id)
                fresh.append(entry)
            if not fresh and call_id:
                return dict(event)
            pt += sum(int(e.get('input_tokens') or 0) for e in fresh)
            ct += sum(int(e.get('output_tokens') or 0) for e in fresh)
            rt += sum(int(e.get('reasoning_tokens') or 0) for e in fresh)
            cached += sum(int(e.get('cached_input_tokens') or 0) for e in fresh)
        cost = event.get('cost_usd')
        reported = usage.get('cost')
        if (cost is None and isinstance(reported, (int, float))
                and not isinstance(reported, bool) and math.isfinite(reported) and reported >= 0):
            cost = float(reported)
            event = {**event, 'cost_source': 'provider'}
        if cost is None and event.get('usage_missing') is True:
            # 缺 usage 的调用(失败/CLI 占位/决策通道)不伪造 cost_usd —
            # 新口径由 project_costs 按 unknown 统计, 缺失不归零。
            with self.lock:
                self.usage['prompt'] += pt
                self.usage['completion'] += ct
                self.usage['reasoning'] += rt
            return {**event, 'cost_source': str(event.get('cost_source') or 'unknown')}
        if cost is None:
            provider = self.providers.get(event.get('provider')) if isinstance(self.providers, dict) else None
            cost = ((pt * getattr(provider, 'price_in', 0) + ct * getattr(provider, 'price_out', 0)
                     + cached * getattr(provider, 'price_cache', 0)) / 1e6)
            event = {**event, 'cost_source': 'legacy_estimate'}
        with self.lock:
            self.usage['prompt'] += pt
            self.usage['completion'] += ct
            self.usage['reasoning'] += rt
            self.cost += cost
        # Persist this call's price so later config edits don't reprice history.
        return {**event, 'cost_usd': cost}

    def snapshot(self):
        with self.lock:
            payload = {'usage': dict(self.usage)}
            if self.cost > 0:
                payload['cost_usd'] = round(self.cost, 4)
            return payload
