"""PRD 需求覆盖与验收记录。清单和审计均追加事件，不改变编排步骤生命周期。"""
from __future__ import annotations

import os
from functools import wraps
import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException

from . import events, run_control


def _serialized(fn):
    @wraps(fn)
    def wrapped(base, run_id, *args, **kwargs):
        run_dir(base, run_id)
        with run_control.lock(base, run_id):
            return fn(base, run_id, *args, **kwargs)
    return wrapped


def run_dir(base: str, run_id: str) -> Path:
    if not re.fullmatch(r'[\w-]{1,160}', run_id, re.ASCII):
        raise HTTPException(400, '非法 run_id')
    data_root = Path(base).resolve()
    root = (data_root / 'runs').resolve()
    if not root.is_relative_to(data_root):
        raise HTTPException(400, '运行目录越过数据根')
    target = (root / run_id).resolve()
    if target.parent != root or not target.is_dir() or not (target / 'events.jsonl').is_file():
        raise HTTPException(404, '运行记录不存在')
    return target


def _state(base: str, run_id: str) -> tuple[Path, list, dict]:
    path = run_dir(base, run_id)
    try:
        state = json.loads((path / 'state.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    return path, events.replay(base, run_id), {s['id']: s for s in state.get('steps', []) if isinstance(s, dict) and s.get('id')}


def _artifact(path: Path, step: str) -> tuple[str, str]:
    if not re.fullmatch(r'[\w-]{1,160}', step, re.ASCII):
        raise HTTPException(400, '非法步骤 ID')
    file = (path / (step + '.md')).resolve()
    if file.parent != path or not file.is_file():
        raise HTTPException(400, f'找不到步骤产物: {step}')
    if file.stat().st_size > 2_000_000:
        raise HTTPException(400, '产物超过审计读取限制')
    with file.open(encoding='utf-8') as stream:
        before = os.fstat(stream.fileno())
        text = stream.read()
        after = os.fstat(stream.fileno())
    version = f'{after.st_mtime_ns}:{after.st_size}'
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise HTTPException(409, '产物读取期间发生变化，请重审')
    return text, version


@_serialized
def define(base: str, run_id: str, items: list) -> dict:
    _, _, steps = _state(base, run_id)
    if not isinstance(items, list) or not 1 <= len(items) <= 60:
        raise HTTPException(400, '需求清单必须有 1–60 项')
    checked, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise HTTPException(400, '需求条目必须是对象')
        ident, title, acceptance = (str(item.get(k) or '').strip() for k in ('id', 'title', 'acceptance'))
        mapped = item.get('steps', [])
        if not ident or ident in seen or len(ident) > 60 or not title or len(title) > 300 or not acceptance or len(acceptance) > 4000:
            raise HTTPException(400, '需求 ID 必须唯一，并填写标题和验收条件')
        if not isinstance(mapped, list) or any(not isinstance(s, str) or s not in steps for s in mapped):
            raise HTTPException(400, '需求关联了不存在的步骤')
        seen.add(ident)
        checked.append({'id': ident, 'title': title, 'acceptance': acceptance, 'steps': list(dict.fromkeys(mapped))})
    evt = events.emit(base, run_id, 'prd.defined', items=checked)
    return {'ok': True, 'seq': evt['seq'], 'items': checked}


def _execution(history: list, mapped: list[str]) -> str:
    if not mapped:
        return 'unmapped'
    status = {s: 'pending' for s in mapped}
    for e in history:
        step = e.get('step')
        if step not in status:
            continue
        typ = e.get('type')
        if typ in ('step.completed', 'step.revised', 'step.skipped') or (typ == 'step.tests' and e.get('ok') is True):
            status[step] = 'completed'
        elif typ in ('step.started', 'step.rework', 'step.retry', 'step.invalidated'):
            status[step] = 'running'
        elif typ in ('step.failed', 'step.error') or (typ == 'step.tests' and not e.get('ok')):
            status[step] = 'failed'
    if 'failed' in status.values():
        return 'failed'
    if all(v == 'completed' for v in status.values()):
        return 'completed'
    return 'running' if 'running' in status.values() else 'pending'


@_serialized
def view(base: str, run_id: str) -> dict:
    path, history, steps = _state(base, run_id)
    definitions = [(i, e) for i, e in enumerate(history) if e.get('type') == 'prd.defined']
    definition_index, definition = definitions[-1] if definitions else (-1, {'seq': None, 'items': []})
    rows = []
    for item in definition['items']:
        mapped = item['steps']
        audits = [(i, e) for i, e in enumerate(history) if i > definition_index and e.get('type') == 'prd.audited' and e.get('item_id') == item['id'] and e.get('definition_seq') == definition['seq']]
        audit_index, record = audits[-1] if audits else (-1, None)
        status = record['status'] if record else 'pending'
        stale = False
        if record:
            stale = any(e.get('step') in mapped and e.get('type') in ('step.started', 'step.completed', 'step.rework', 'step.revised', 'step.tests', 'step.failed', 'step.invalidated', 'step.produced') for e in history[audit_index + 1:])
            for proof in record.get('evidence', []):
                try:
                    _, version = _artifact(path, proof['step'])
                    stale |= version != proof.get('version')
                except HTTPException:
                    stale = True
        if stale:
            status = 'stale'
        relevant = [e for e in history if e.get('step') in mapped]
        rows.append({**item, 'status': status, 'execution': _execution(history, mapped),
                     'providers': sorted({e['provider'] for e in relevant if e.get('provider')}),
                     'skills': sorted({str(e.get('skill') or e.get('name')) for e in relevant if e.get('type') in ('skill.injected', 'skill.activated') and (e.get('skill') or e.get('name'))}),
                     'reason': record.get('reason', '') if record else '', 'evidence': record.get('evidence', []) if record else [],
                     'reviewer': record.get('reviewer', '') if record else ''})
    try:
        requirement = (path / 'requirement.txt').read_text(encoding='utf-8')[:16000]
    except OSError:
        requirement = ''
    return {'run_id': run_id, 'definition_seq': definition['seq'], 'items': rows,
            'available_steps': [{'id': ident, 'title': s.get('title', ident)} for ident, s in steps.items()],
            'requirement': requirement, 'passed': sum(r['status'] == 'passed' for r in rows),
            'total': len(rows), 'unscoped_skills': sorted({str(e.get('skill') or e.get('name')) for e in history if e.get('type') == 'skill.injected' and not e.get('step') and (e.get('skill') or e.get('name'))})}


@_serialized
def audit(base: str, run_id: str, body: dict, reviewer: str = 'caller') -> dict:
    report = view(base, run_id)
    if 'definition_seq' in body and body['definition_seq'] != report['definition_seq']:
        raise HTTPException(409, 'stale: 需求定义已变化，请重审')
    item = next((r for r in report['items'] if r['id'] == body.get('item_id')), None)
    if item is None:
        raise HTTPException(400, '需求条目不存在，请先建立 PRD 清单')
    status = body.get('status')
    reason = str(body.get('reason') or '').strip()
    if status not in ('passed', 'failed', 'needs_review') or not reason or len(reason) > 4000:
        raise HTTPException(400, '审计必须填写有效状态和原因')
    proofs = body.get('evidence', [])
    if not isinstance(proofs, list) or len(proofs) > 20:
        raise HTTPException(400, '证据必须是列表（至多 20 条）')
    if status == 'passed' and (not proofs or item['execution'] != 'completed'):
        raise HTTPException(400, '不能凭步骤结束勾选通过：需完成关联步骤并提供产物原文证据')
    checked = []
    path = run_dir(base, run_id)
    for proof in proofs:
        if not isinstance(proof, dict) or proof.get('step') not in item['steps']:
            raise HTTPException(400, '证据必须来自需求关联步骤')
        quote = str(proof.get('quote') or '').strip()
        text, version = _artifact(path, proof['step'])
        if 'artifact_versions' in body and body['artifact_versions'].get(proof['step']) != version:
            raise HTTPException(409, 'stale: 产物版本已变化，请重审')
        if not quote or len(quote) > 4000 or quote not in text:
            raise HTTPException(400, '证据引文不在真实产物中')
        checked.append({'step': proof['step'], 'quote': quote, 'version': version, 'path': proof['step'] + '.md'})
    event = events.emit(base, run_id, 'prd.audited', item_id=item['id'], status=status, reason=reason,
                        evidence=checked, definition_seq=report['definition_seq'], reviewer=reviewer)
    return {'ok': True, 'seq': event['seq']}


def _json_result(text: str):
    text = text.strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text)
    return json.loads(text)


def make_router(data_base: str, get_router) -> APIRouter:
    api = APIRouter(prefix='/api/prd', tags=['PRD audit'])

    @api.get('/{run_id}')
    def get_view(run_id: str):
        return view(data_base, run_id)

    @api.post('/{run_id}/define')
    def put_definition(run_id: str, body: dict):
        return define(data_base, run_id, body.get('items'))

    @api.post('/{run_id}/audit')
    def put_audit(run_id: str, body: dict):
        return audit(data_base, run_id, body)

    def model_call(run_id: str, body: dict, system: str, prompt: str):
        try:
            router = get_router()
            provider = router.pick(body.get('provider'), role='reviewer', tier='heavy')
        except Exception:
            raise HTTPException(400, '未配置可用的 API 审计模型——请在供应商页接入后重试; 或手工填写清单/结论(不需要模型)')
        if provider.kind != 'api' or not provider.usable:
            raise HTTPException(400, 'PRD 审计只允许只读 API 模型，不允许 CLI 执行器')
        events.emit(data_base, run_id, 'prd.review_started', provider=provider.name)
        try:
            text = router.call(provider, system, prompt, lambda e: events.emit(data_base, run_id, e.pop('type'), **e))
            return _json_result(text), provider.name
        except Exception:
            events.emit(data_base, run_id, 'prd.review_failed', provider=provider.name, error='审计模型调用或 JSON 解析失败')
            raise HTTPException(502, '审计模型调用或 JSON 解析失败，请检查供应商状态')

    @api.post('/{run_id}/draft')
    def draft(run_id: str, body: dict):
        report = view(data_base, run_id)
        if not report['requirement'].strip():
            raise HTTPException(400, '缺少原始需求，不能推断 PRD')
        payload, provider = model_call(run_id, body,
            '把原始需求拆成可审计的验收条目。只能引用给出的步骤 ID。返回 JSON {"items":[{"id":"R1","title":"标题","acceptance":"验收条件","steps":["步骤ID"]}]}。不要把实现步骤当成验收通过，不执行工具。',
            json.dumps({'requirement': report['requirement'], 'steps': report['available_steps']}, ensure_ascii=False))
        if not isinstance(payload, dict):
            raise HTTPException(502, '审计模型未返回需求对象')
        result = define(data_base, run_id, payload.get('items'))
        events.emit(data_base, run_id, 'prd.drafted', provider=provider)
        return result

    @api.post('/{run_id}/review')
    def review(run_id: str, body: dict):
        report = view(data_base, run_id)
        if not report['items']:
            raise HTTPException(400, '请先建立 PRD 清单')
        path = run_dir(data_base, run_id)
        artifacts = {}
        versions = {}
        source_history = events.replay(data_base, run_id)
        input_seq = max((e.get('seq', 0) for e in source_history), default=0)
        for item in report['items']:
            for step in item['steps']:
                if step not in artifacts:
                    try:
                        text, versions[step] = _artifact(path, step)
                        artifacts[step] = {'text': text[:12000], 'truncated': len(text) > 12000}
                    except HTTPException:
                        versions[step] = None
                        artifacts[step] = {'text': '', 'missing': True}
        payload, provider = model_call(run_id, body,
            '你是独立 PRD 路径审计员。对照验收条件检查 Worker 产物是否偏离。无证据、截断或无法判断时给 needs_review，不能因为 Worker 说完成就通过。返回 JSON {"results":[{"item_id":"R1","status":"passed|failed|needs_review","reason":"理由","evidence":[{"step":"id","quote":"产物的逐字引文"}]}]}。不执行任何工具。',
            json.dumps({'requirement': report['requirement'], 'items': report['items'], 'artifacts': artifacts}, ensure_ascii=False))
        results = payload.get('results') if isinstance(payload, dict) else None
        if not isinstance(results, list):
            raise HTTPException(502, '审计模型未返回结果列表')
        accepted, rejected = [], []
        with run_control.lock(data_base, run_id):
            current = view(data_base, run_id)
            if current['definition_seq'] != report['definition_seq'] or current['requirement'] != report['requirement']:
                raise HTTPException(409, 'stale: 审计期间需求已变化，请重审')
            for step, expected in versions.items():
                try:
                    _, actual = _artifact(path, step)
                except HTTPException:
                    actual = None
                if actual != expected:
                    raise HTTPException(409, 'stale: 审计期间产物已变化，请重审')
            mutation_types = {'step.started', 'step.completed', 'step.rework', 'step.revised', 'step.tests', 'step.failed', 'step.produced', 'step.invalidated'}
            if any(e.get('seq', 0) > input_seq and e.get('step') in versions and e.get('type') in mutation_types
                   for e in events.replay(data_base, run_id)):
                raise HTTPException(409, 'stale: 审计期间执行状态已变化，请重审')
            for row in results:
                try:
                    if not isinstance(row, dict):
                        raise HTTPException(400, '审计结果必须是对象')
                    audit(data_base, run_id, {**row, 'definition_seq': report['definition_seq'], 'artifact_versions': versions}, reviewer=provider)
                    accepted.append(row.get('item_id'))
                except (HTTPException, AttributeError) as exc:
                    rejected.append({'item_id': row.get('item_id') if isinstance(row, dict) else None, 'reason': str(getattr(exc, 'detail', exc))})
        return {'ok': True, 'accepted': accepted, 'rejected': rejected, 'report': view(data_base, run_id)}

    return api
