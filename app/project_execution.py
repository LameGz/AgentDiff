"""Bounded project executor extension; all attempts retain Runner's risk gate."""
from __future__ import annotations

import threading
import uuid
from .execution import StepIncomplete

from .project_routing import config, number, select_provider, channel_facts
from .jev import observe_calls

ROUTING_EVIDENCE_TYPES = ('model.routing.decision', 'project.routing.evaluated',
                          'project.cost.reserved', 'project.cost.settled',
                          'project.budget.exhausted', 'step.routed',
                          'project.provider.unavailable')
from . import events, run_control


class ProjectStepCaller:
    def __init__(self, runner, base, run_id, emit=None, jev=None,
                 delivery=None):
        self.runner, self.base, self.run_id = runner, base, run_id
        self.original = runner._call_step
        self.emit = emit or (lambda typ, **k: events.emit(base, run_id, typ, **k))
        self.jev = jev
        self.last_evidence = {}
        self.lock = threading.Lock()
        policy = config(base).get('policy') or {}
        policy = policy if isinstance(policy, dict) else {}
        # 冻结 delivery 策略(T9): run 启动时由调用方传入; 未传则读一次并
        # 校验 — 配置非法立即失败, 不静默回落。缺省=legacy。
        from .project_strategy import normalize_policy
        self.delivery = delivery if delivery is not None else normalize_policy(
            policy.get('delivery'), legacy_budget_usd=number(policy.get('budget_usd')))
        self.budget = number(policy.get('budget_usd')) if isinstance(policy, dict) else None
        count = number(policy.get('max_attempts', 2)) if isinstance(policy, dict) else 2
        self.max_attempts = max(1, min(3, int(count or 1)))
        # Reservations are persisted, including failed attempts. Never reset on
        # resume and pretend the first executor was free.
        self.reserved = sum(number(e.get('estimated_cost_usd')) or 0
                            for e in events.replay(base, run_id)
                            if e.get('type') == 'project.execution.reserved')
        self.unavailable = {e.get('provider') for e in events.replay(base, run_id)
                            if e.get('type') == 'project.provider.unavailable'}
        # 证据快照按 run 冻结(§7.1): 索引在首个 shadow/active 评估时加载一次,
        # 本 run 内不重建 — 防"前面试过的答案喂给后面的评分", 也免去每次
        # 派发全量重扫历史 run 流的开销。
        self._evidence_index = None

    # ── T8/T9: 确定性策略评估(shadow 记录, active 可改派)与预算闸 ──

    def _delivery_candidates(self, providers, role, excluded):
        """legacy 池 → choose_channel 候选(角色边界沿用 legacy 硬过滤)。"""
        cfg = config(self.base)
        want_kind = 'cli' if role == 'worker' else 'api'
        out = []
        for p in providers:
            if p.name in excluded or p.kind != want_kind:
                continue
            f = channel_facts(p, self.base, {}, cfg)
            cost = f.get('estimated_cost_usd')
            out.append({'provider': p.name, 'model': p.model, 'kind': p.kind,
                        'tier': p.tier, 'context_window': f.get('context_tokens'),
                        # 费用未知=None; 有来源的免费是已知 0(channel_facts 语义)
                        'estimated_cost': None if cost is None else f"{cost}",
                        'usable': bool(p.usable) and f.get('availability') != 'unavailable',
                        'role_ok': True})
        return out

    def _evaluate_delivery(self, step, role, providers, legacy_provider,
                           legacy_by, excluded):
        """shadow/active: 同一输入上跑确定性新策略 — 零额外模型调用。

        evidence 只读事件流重建的能力索引; 不再问 Jev。shadow 只记
        project.routing.evaluated 不改派发; active 在 calibrated 且候选
        与 legacy 同池(已过同样角色硬过滤)时才改派。
        """
        from .project_strategy import choose_channel
        from .project_evidence import (channel_identity, evidence_for,
                                       load_evidence_index)
        if self.delivery.get('mode') == 'legacy':
            return legacy_provider
        if self._evidence_index is None:
            self._evidence_index = load_evidence_index(self.base)
        contract = step.get('contract') or {}
        query = {'task_family': contract.get('task_family', 'unclassified'),
                 'max_input_tokens': contract.get('max_input_tokens'),
                 'coupling': contract.get('coupling', 'unknown'),
                 'write_paths': list(contract.get('write_paths') or []),
                 'interfaces': list(contract.get('interfaces') or []),
                 'risk': contract.get('risk', 'normal'),
                 'experimental': False, 'context_control': 'prompt_only',
                 'context_phase': 'initial', 'check_versions': {},
                 'check_fingerprints': {}}
        try:
            from .project_verification import frozen_for_run
            frozen = frozen_for_run(self.base, self.run_id) or {}
            versions = {cid: (frozen.get('checks', {}).get(cid) or {}).get('check_version')
                        for cid in contract.get('check_ids') or []}
            if all(v is not None for v in versions.values()) and versions:
                query['check_versions'] = versions
        except Exception:  # noqa: BLE001 — 无冻结注册(非契约 run)按空版本
            pass
        cfg = config(self.base)
        candidates = self._delivery_candidates(providers, role, excluded)
        index = self._evidence_index
        complete = index.get('source_complete') is True
        evidence = {}
        for cand in candidates:
            provider_obj = next(p for p in providers if p.name == cand['provider'])
            channel = channel_identity(provider_obj, cfg)
            result = evidence_for(index, channel, query, {
                'evidence_max_age_days': int(self.delivery['evidence_max_age_days']),
                'min_distinct_cases': int(self.delivery['min_distinct_cases']),
                'min_project_families': int(self.delivery['min_project_families']),
                'first_pass_lower_bound': float(self.delivery['first_pass_lower_bound'])})
            if not complete:
                # 源流不完整(坏行/符号链接): 不得获得自动派发资格
                result = {**result, 'empirical_eligible': False}
            evidence[cand['provider']] = result
        decision = choose_channel(
            {**query, 'max_input_tokens': contract.get('max_input_tokens', 0)},
            candidates, evidence, None, self.delivery)
        payload = {'step': step['id'], 'mode': self.delivery['mode'],
                   'legacy_selected': legacy_provider.name if legacy_provider else None,
                   'legacy_by': legacy_by,
                   'deterministic_selected': decision.get('selected'),
                   'deterministic_by': decision.get('by'),
                   'reason': decision.get('reason'),
                   'rejected': decision.get('rejected')[:20],
                   'calibrated': decision.get('calibrated')}
        if self.delivery['mode'] == 'active' and decision.get('calibrated') \
                and decision.get('selected'):
            chosen = next((p for p in providers
                           if p.name == decision['selected']), None)
            if chosen is not None and chosen.name != legacy_provider.name:
                payload['override'] = True
                self.emit('project.routing.evaluated', **payload)
                return chosen
        self.emit('project.routing.evaluated', **payload)
        return legacy_provider

    def _budget_gate(self, step, attempt, estimate):
        """delivery 预算闸(T9): 已结算+未结清预留+新预留 vs 限额(事件重放)。

        仅 delivery.budget 配置时启用; 估算必须可表达为限额币种(legacy
        估算口径为 USD), 不可换算即拒(不发请求)。预留/结算落
        project.cost.reserved/settled; 重启后从事件重放恢复, 次数与
        金额不因重启归零, 未知结算不释放。
        """
        budget = self.delivery.get('budget')
        if not budget:
            return None
        if budget.get('currency') != 'USD':
            # 估算口径是 USD, 缺汇率快照不可换算: 记录并放行 legacy 闸
            events.emit(self.base, self.run_id, 'project.budget.skipped',
                        step=step['id'],
                        reason='estimate_currency_not_convertible',
                        budget_currency=budget.get('currency'))
            return None
        limit = {"amount": budget['limit'], "currency": "USD"}
        if estimate is None:
            events.emit(self.base, self.run_id, 'project.budget.exhausted',
                        step=step['id'], reason='unknown_estimate',
                        attempt=attempt + 1, **limit)
            raise RuntimeError('Project budget requires known-cost channels; '
                               'no model call sent')
        from .project_costs import budget_decision
        history = events.replay(self.base, self.run_id)
        reservation_id = f"res-{uuid.uuid4().hex[:12]}"
        decision = budget_decision(history, {"amount": f"{estimate}",
                                             "currency": "USD"}, limit)
        if not decision['allow']:
            events.emit(self.base, self.run_id, 'project.budget.exhausted',
                        step=step['id'], reason=decision['reason'],
                        projected=decision.get('projected_amount'),
                        attempt=attempt + 1, **limit)
            raise RuntimeError(f"Project budget exhausted: {decision['reason']}")
        events.emit(self.base, self.run_id, 'project.cost.reserved',
                    reservation_id=reservation_id, step=step['id'],
                    attempt=attempt + 1, amount=f"{estimate}", currency="USD")
        return reservation_id

    def _settle_reservation(self, reservation_id, step, attempt):
        """attempt 结束即结算: 已知 cost_usd 求和; 任一未知→amount=None
        (未结清, 保守占用)。崩溃未结算的预留由事件重放持续占用。"""
        if reservation_id is None:
            return
        rows = events.replay(self.base, self.run_id)
        res_seq = next((e.get('seq') for e in rows
                        if e.get('type') == 'project.cost.reserved'
                        and e.get('reservation_id') == reservation_id), None)
        if res_seq is None:
            return
        calls = [e for e in rows if e.get('type') == 'model.call'
                 and isinstance(e.get('seq'), int) and e['seq'] > res_seq]
        amounts = [number(e.get('cost_usd')) for e in calls]
        amount = (f"{sum(amounts):.6f}"
                  if amounts and all(a is not None for a in amounts) else None)
        events.emit(self.base, self.run_id, 'project.cost.settled',
                    reservation_id=reservation_id, step=step['id'],
                    attempt=attempt + 1, amount=amount, currency="USD",
                    call_ids=[e.get('call_id') for e in calls if e.get('call_id')][:20],
                    unknown=amount is None)

    def _attach_risk_jev_observer(self, on_event, step) -> object:
        """Scope both routing and lazy risk clients to this step's event sink."""
        step_id = step['id']
        scope = observe_calls(lambda e: on_event({**e, 'step': step_id}))
        scope.__enter__()
        return scope

    def _detach_risk_jev_observer(self, token) -> None:
        if token is not None:
            token.__exit__(None, None, None)

    def __call__(self, run_id, step, tier, context, on_event, err_counts=None):
        token = self._attach_risk_jev_observer(on_event, step)
        try:
            return self._call_observed(run_id, step, tier, context, on_event, err_counts)
        finally:
            self._detach_risk_jev_observer(token)

    def _call_observed(self, run_id, step, tier, context, on_event, err_counts):
        failed = set()
        last_error = None
        reservation_id = None
        role = step.get('node_role', step.get('role', 'worker'))
        for attempt in range(self.max_attempts):
            run_control.check_cancelled(self.base, run_id)
            observed = sum(number(e.get('cost_usd')) or 0
                           for e in events.replay(self.base, run_id)
                           if e.get('type') == 'model.call')
            if self.budget is not None and max(self.reserved, observed) > self.budget:
                self.emit('project.budget.exhausted', step=step['id'], observed_usd=observed,
                          reserved_usd=self.reserved, budget_usd=self.budget)
                raise RuntimeError('Project budget exhausted before routing')
            try:
                packets, context_rejected = {}, {}
                routing_context = context
                if step.get('contract') is not None and 'context_refs_seed' in step:
                    from .project_context import prepare_candidates
                    packets, context_rejected = prepare_candidates(
                        self, run_id, step, list(self.runner.router.providers.values()),
                        config(self.base), failed | self.unavailable)
                    routing_context = next(iter(packets.values()))['prompt']
                provider, evidence = select_provider(
                    list(self.runner.router.providers.values()), step, routing_context, role,
                    self.base, self.jev, excluded=failed | self.unavailable | set(context_rejected))
            except StepIncomplete:
                raise
            except RuntimeError:
                if last_error is not None:
                    raise last_error
                raise
            self.emit('model.routing.decision', step=step['id'], role=role, **evidence)
            self.last_evidence = evidence
            # T8: shadow 只记录, active 可在 calibrated 时改派; 零额外模型调用
            provider = self._evaluate_delivery(
                step, role, list(self.runner.router.providers.values()),
                provider, evidence.get('by'), failed | self.unavailable)
            estimate = evidence['estimated_cost_usd']
            with self.lock:
                run_control.check_cancelled(self.base, run_id)
                reservation_id = None
                if self.delivery.get('budget'):
                    # T9 预算闸: 事件重放口径(结算替换预留, 未知不释放)
                    reservation_id = self._budget_gate(step, attempt, estimate)
                elif self.budget is not None and (estimate is None or max(self.reserved,observed)+estimate > self.budget):
                    self.emit('project.budget.exhausted', step=step['id'],
                              reserved_usd=self.reserved, next_estimate_usd=estimate,
                              budget_usd=self.budget)
                    raise RuntimeError('Project estimated budget exhausted; no model call sent')
                self.emit('project.execution.reserved', step=step['id'], provider=provider.name,
                          attempt=attempt+1, estimated_cost_usd=estimate)
                self.reserved += estimate or 0
            step['provider'] = provider.name
            execution_context = context
            if packets:
                packet = packets[provider.name]
                execution_context = packet['prompt']
                metadata = {key: value for key, value in packet.items() if key != 'prompt'}
                step['context_packet'] = metadata
                step['no_pack'] = True
                self.emit('project.context.packet', step=step['id'], provider=provider.name,
                          rejected=context_rejected, **metadata)
                for item in metadata['required_items']:
                    if item['ref'].startswith('skill:'):
                        self.emit('skill.injected', step=step['id'], skill=item['ref'].removeprefix('skill:'),
                                  routed_by='human', p=1.0, packet_id=metadata['packet_id'])
            self.emit('step.routed', step=step['id'], provider=provider.name,
                      by=evidence['by'], p=evidence['decision'].get('confidence'),
                      margin=evidence['decision'].get('margin'))
            try:
                # Original caller owns permission checks, cancel checks and
                # execution. Explicit pin prevents a second hidden routing path.
                if step.get('contract') is not None:
                    from .project_verification import verify_step
                    try:
                        return verify_step(self, run_id, step, tier, execution_context, on_event, err_counts)
                    finally:
                        self._settle_reservation(reservation_id, step, attempt)
                try:
                    return self.original(run_id, step, tier, execution_context, on_event, err_counts)
                finally:
                    self._settle_reservation(reservation_id, step, attempt)
            except Exception as exc:
                from .project_verification import VerificationFailed
                if isinstance(exc, VerificationFailed):
                    raise
                if isinstance(exc, run_control.RunCancelled):
                    raise
                if '风险闸' in str(exc) or 'risk gate' in str(exc).lower():
                    raise
                last_error = exc
                failed.add(provider.name)
                from .orchestrator import classify_error
                if classify_error(exc) == 'fatal':
                    self.unavailable.add(provider.name)
                    self.emit('project.provider.unavailable', provider=provider.name,
                              step=step['id'], error_class=type(exc).__name__)
                if attempt+1 >= self.max_attempts:
                    raise
                self.emit('project.execution.handoff', step=step['id'],
                          failed_provider=provider.name, attempt=attempt+1,
                          error_class=type(exc).__name__, reason=str(exc)[:240])
        raise last_error  # pragma: no cover
