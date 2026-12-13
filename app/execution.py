"""Shared step completion rules for initial work, repairs and revisions."""
from __future__ import annotations

import subprocess

from .run_control import RunCancelled


class StepIncomplete(RuntimeError):
    """The bounded dispatch budget ended without a deliverable; don't restart it."""


def run_step(step, context, call, persist, emit, check, completed='step.completed', **fields):
    has_tests = bool(step.get('test_cmd') or step.get('test_argv'))
    retries = int(step.get('test_retries', 2)) if has_tests else 0
    feedback = context
    try:
        for attempt in range(retries + 1):
            check()
            text, provider, tier = call(feedback)
            check()
            persist(text, provider, tier)
            emit('step.produced', step=step['id'], provider=provider.name, chars=len(text), tier=tier)
            if not has_tests:
                break
            check()
            checks = []
            try:
                ws = step.get('workspace', step.get('cwd'))
                commands = step.get('test_argv') or [step['test_cmd']]
                tail, ok = '', True
                for command in commands:
                    result = subprocess.run(command, shell=not bool(step.get('test_argv')),
                                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                                            timeout=int(step.get('test_timeout', 300)), cwd=ws if ws else None)
                    tail = (tail+'\n'+(result.stdout or '')+'\n'+(result.stderr or ''))[-2000:]
                    ok = result.returncode == 0
                    if step.get('test_argv'):
                        checks.append({'argv':list(command), 'ok':ok, 'returncode':result.returncode,
                                       'output':((result.stdout or '')+'\n'+(result.stderr or ''))[-400:]})
                    if not ok:
                        break
            except Exception as exc:
                tail, ok = 'test_cmd 执行失败: ' + str(exc), False
            emit('step.tests', step=step['id'], ok=ok, attempt=attempt, output=tail[-400:],
                 **({'checks':checks} if step.get('test_argv') else {}))
            check()
            if ok:
                break
            if attempt == retries:
                raise RuntimeError('自测未通过(' + str(retries + 1) + ' 次): ' + tail[:300])
            emit('step.rework', step=step['id'], review='selftest', by='machine', budget_left=retries-attempt)
            feedback = context + '\n\n【上一次自测失败输出·必须修复】\n' + tail
        check()
        emit(completed, step=step['id'], provider=provider.name, chars=len(text), tier=tier,
             tests_ok=has_tests, **fields)
        return text, provider, tier
    except RunCancelled:
        raise
    except Exception as exc:
        emit('step.failed', step=step['id'], error=f'{type(exc).__name__}: {exc}')
        raise


def verified_steps(history, steps):
    """Read both legacy completed→tests and current tests→completed event order."""
    tested = {s['id']: False for s in steps if s.get('test_cmd') or s.get('test_argv')}
    for event in history:
        ident = event.get('step')
        if ident not in tested:
            continue
        typ = event.get('type')
        if typ in ('step.started', 'step.rework', 'step.failed', 'step.invalidated'):
            tested[ident] = False
        elif typ == 'step.tests':
            tested[ident] = event.get('ok') is True
        elif typ in ('step.completed', 'step.revised') and event.get('tests_ok') is True:
            tested[ident] = True
    return tested


def invalidated_steps(history):
    """Explicit invalidations also apply to steps without a declared self-test."""
    invalid = set()
    for event in history:
        if event.get('type') == 'step.invalidated':
            invalid.add(event.get('step'))
        elif event.get('type') in ('step.completed', 'step.revised'):
            invalid.discard(event.get('step'))
    return invalid
