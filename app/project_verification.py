"""Independent task evidence. Worker text is never a quality label."""
from __future__ import annotations

import uuid
import os

from . import events, project_delivery, run_control
from .execution import StepIncomplete
from .project_check_registry import digest, hash_file, safe_path


class VerificationFailed(StepIncomplete):
    """A recorded check/scope failure; do not create a hidden repair loop."""


def verification_summary(results: list[dict], trusted: bool) -> dict:
    if trusted and any(r.get('trusted') is True and r.get('ok') is False for r in results):
        return {'status': 'fail', 'trusted': True, 'checks': results}
    independent = bool(results) and trusted and all(r.get('trusted') is True for r in results)
    status = ('pass' if all(r.get('ok') is True for r in results) else 'fail') if independent else 'unverified'
    return {'status': status, 'trusted': independent, 'checks': results}


def classify_outcome(attempt: dict, verification: dict | None) -> dict:
    status = attempt.get('execution_status')
    if status != 'completed':
        return {'outcome': status or 'unverified', 'evidence_grade': 'execution', 'first_pass': None}
    if not verification or not verification.get('trusted'):
        return {'outcome': 'unverified', 'evidence_grade': 'unverified', 'first_pass': None}
    if verification.get('status') == 'scope_violation':
        outcome = 'scope_violation'
    elif verification.get('status') == 'fail':
        outcome = 'quality_fail'
    elif verification.get('status') == 'pass':
        outcome = 'pass_first' if attempt.get('attempt_index') == 1 else 'pass_after_repair'
    else:
        return {'outcome': 'unverified', 'evidence_grade': 'unverified', 'first_pass': None}
    return {'outcome': outcome, 'evidence_grade': 'independent',
            'first_pass': outcome == 'pass_first'}


def frozen_for_run(base, run_id):
    rows = [e['registry'] for e in events.replay(base, run_id)
            if e['type'] == 'project.acceptance_registry.frozen']
    return rows[0] if rows else None


def is_contract_run(base, run_id):
    return any(e['type'] == 'project.contract.plan.validated' for e in events.replay(base, run_id))


def integration_checks(base, run_id, workspace):
    registry = frozen_for_run(base, run_id)
    if registry is None:
        return verification_summary([], False)
    ids = [i for i, check in registry['checks'].items() if check['scope'] == 'integration']
    result = run_registered_checks(registry, ids, workspace,
                                   lambda: run_control.check_cancelled(base, run_id))
    events.emit(base, run_id, 'project.integration.verified', registry_digest=registry['digest'], **result)
    return result


def run_registered_checks(registry, identifiers, workspace, check_cancelled):
    # Reuse the final-delivery execution facility; never accept model argv.
    from .projects import _run_checks
    from .exec_risk import assess_exec_risk
    results = []
    for ident in identifiers:
        check_cancelled()
        check = registry['checks'][ident]
        cwd = safe_path(workspace, check['cwd'], allow_root=True)
        files = check.get('files', {})
        def intact():
            return all(hash_file(safe_path(workspace, p)) == value for p, value in files.items())
        trusted = check.get('trusted') is True and intact()
        if check.get('trusted') and not trusted:
            result = {'ok': False, 'returncode': None, 'output': 'trusted check source changed; execution skipped'}
        elif assess_exec_risk(' '.join(check['argv']))[0] == 'blocked':
            result = {'ok': False, 'returncode': None, 'output': 'deterministic risk gate blocked'}
        else:
            result = _run_checks([check['argv']], cwd, timeout=check['timeout'],
                                 check_cancelled=check_cancelled)[0]
        check_cancelled()
        result.update(check_id=ident, check_version=check['check_version'],
                      definition_digest=check.get('definition_digest'),
                      trusted=trusted and intact(), registry_digest=registry['digest'])
        result['evidence_grade'] = 'independent' if result['trusted'] else 'worker_self_test'
        results.append(result)
    return verification_summary(results, True)


def _allowed(path, prefixes):
    path = os.path.normcase(path).replace('\\', '/')
    normalized = [os.path.normcase(p).replace('\\', '/') for p in prefixes]
    return any(path == p or path.startswith(p + '/') for p in normalized)


def _delta(before, after, contract):
    changed = sorted(p for p, h in after['files'].items() if before['files'].get(p) != h)
    removed = sorted(set(before['files']) - set(after['files'])) if after['complete'] else []
    return changed, removed, [p for p in changed + removed if not _allowed(p, contract['write_paths'])]


def verify_step(caller, run_id, step, tier, context, on_event, err_counts):
    """One dispatch attempt → complete snapshots → checks → immutable evidence."""
    base, workspace = caller.base, step['workspace']
    registry = frozen_for_run(base, run_id)
    if registry is None or registry['digest'] != step.get('registry_digest'):
        raise ValueError('contract: frozen acceptance registry missing or mismatched')
    contract = step['contract']
    for field in ('read_paths', 'write_paths'):
        for path in contract[field]:
            safe_path(workspace, path)
    prior = [e for e in events.replay(base, run_id)
             if e['type'] == 'project.task.attempt.started' and e.get('step') == step['id']]
    attempt = {'attempt_id': uuid.uuid4().hex, 'attempt_index': len(prior) + 1,
               'step': step['id'], 'task_id': step['id'].removeprefix('t-'),
               'contract_digest': digest(contract), 'registry_digest': registry['digest']}
    events.emit(base, run_id, 'project.task.attempt.started', **attempt)
    before = project_delivery.snapshot_report(workspace)
    from .project_evidence import channel_identity
    from .project_routing import config
    provider = caller.runner.router.providers.get(step.get('provider'))
    packet = step.get('context_packet') or {}
    policy = config(base).get('policy') or {}
    delivery_policy = policy.get('delivery') if isinstance(policy, dict) else None
    delivery_policy = delivery_policy if isinstance(delivery_policy, dict) else {}
    attempt.update(
        channel=channel_identity(provider, config(base)) if provider is not None else {},
        project_id=step.get('project_id'), task_family=contract['task_family'],
        risk=contract['risk'], experimental=delivery_policy.get('experimental') is True,
        context_control=packet.get('context_control', 'prompt_only'),
        coupling=contract['coupling'], write_path_count=len(contract['write_paths']),
        interfaces_complete=bool(contract['interfaces']),
        check_versions={ident: registry['checks'][ident]['check_version'] for ident in contract['check_ids']},
        check_fingerprints={ident: registry['checks'][ident].get('definition_digest') for ident in contract['check_ids']},
        context_phase='initial' if attempt['attempt_index'] == 1 and not step.get('has_repair_feedback') else 'repair',
        input_tokens=packet.get('estimated_input_tokens', contract['max_input_tokens']),
        input_estimate_kind=packet.get('estimate_kind', 'declared'), packet_id=packet.get('packet_id'),
        task_fingerprint=digest({'contract': contract, 'prompt': digest(context),
                                 'inputs': {p: before['files'].get(p) for p in contract['read_paths'] + contract['write_paths']}}))
    if not packet:
        attempt['channel']['prompt_version'] = 'contract-delivery/1'
    call_ids = []
    def observe(event):
        if event.get('type') == 'model.call' and event.get('call_id'):
            call_ids.append(event['call_id'])
            native = (event.get('usage') or {}).get('native') or []
            call_ids.extend(row['call_id'] for row in native if isinstance(row, dict) and row.get('call_id'))
        on_event({**event, 'attempt_id': attempt['attempt_id'], 'task_id': attempt['task_id']})
    try:
        from .jev import observe_calls
        with observe_calls(lambda e: observe({**e, 'step': step['id']})):
            result = caller.original(run_id, step, tier, context, observe, err_counts)
    except BaseException as exc:
        after = project_delivery.snapshot_report(workspace)
        changed, removed, violations = _delta(before, after, contract)
        status = ('cancelled' if isinstance(exc, run_control.RunCancelled) else
                  (getattr(exc, 'category', None) or ('timeout' if isinstance(exc, TimeoutError) else 'tool_error')))
        if violations and status != 'cancelled':
            status = 'scope_violation'
        events.emit(base, run_id, 'project.task.verified', **attempt,
                    **classify_outcome({'execution_status': status}, None),
                    call_ids=list(dict.fromkeys(call_ids)), error_class=type(exc).__name__,
                    files={p: after['files'][p] for p in changed}, removed=removed,
                    scope_violations=violations, coverage_complete=before['complete'] and after['complete'])
        if status == 'scope_violation':
            raise VerificationFailed(f"{step['id']}: scope_violation on failed attempt") from exc
        raise
    after = project_delivery.snapshot_report(workspace)
    changed, removed, violations = _delta(before, after, contract)
    complete = before['complete'] and after['complete']
    check_cancelled = lambda: run_control.check_cancelled(base, run_id)
    try:
        if violations:
            verification = {'status': 'scope_violation', 'trusted': True, 'checks': []}
        elif complete:
            verification = run_registered_checks(registry, contract['check_ids'], workspace, check_cancelled)
        else:
            verification = verification_summary([], False)
    except BaseException as exc:
        status = 'cancelled' if isinstance(exc, run_control.RunCancelled) else 'contract_invalid'
        events.emit(base, run_id, 'project.task.verified', **attempt,
                    **classify_outcome({'execution_status': status}, None), phase='verification',
                    call_ids=list(dict.fromkeys(call_ids)), error_class=type(exc).__name__,
                    files={p: after['files'][p] for p in changed}, removed=removed)
        if status == 'contract_invalid':
            raise VerificationFailed(f"{step['id']}: contract_invalid during verification") from exc
        raise
    outcome = classify_outcome({**attempt, 'execution_status': 'completed'}, verification)
    files = {p: after['files'][p] for p in changed if _allowed(p, contract['write_paths'])}
    events.emit(base, run_id, 'project.task.verified', **attempt, **outcome,
                provider=result[1].name, model=getattr(result[1], 'model', None),
                call_ids=list(dict.fromkeys(call_ids)), checks=verification['checks'], coverage_complete=complete,
                input_files=before['files'], files=files, removed=removed,
                scope_violations=violations, verification_status=verification['status'])
    if outcome['outcome'] in ('quality_fail', 'scope_violation'):
        raise VerificationFailed(f"{step['id']}: {outcome['outcome']}; independent evidence recorded")
    return result
