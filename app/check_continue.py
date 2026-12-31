"""OPC & small-project daily loop: zero-setup `check` and dirty-worktree-safe `continue`.

Separates objective tool-observed facts (Git state, reverse imports, verification freshness,
test-integrity warnings, worktree collisions) from advisory AI/human handoff narratives.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time

from . import team_store as store, verify_store, workspace_graph as wgraph
from .core_utils import safe_text
from .team_render import _h

_TASK_RE = re.compile(r'[\w-][\w.-]{0,79}')
_NOTE_FIELDS = ('goal', 'done', 'next', 'decision', 'blocker')
_MAX_CONTINUE_BYTES = 256 * 1024


def _detect_js_runner(root: Path) -> str | None:
    raw = wgraph._read_regular_bytes(root / 'package.json', 65536)
    if not raw:
        return None
    try:
        pkg = json.loads(raw.decode('utf-8-sig'))
    except (UnicodeError, ValueError, RecursionError):
        return None
    if not isinstance(pkg, dict):
        return None
    deps = set()
    for field in ('devDependencies', 'dependencies'):
        if isinstance(pkg.get(field), dict):
            deps.update(pkg[field].keys())
    scripts_text = ' '.join(str(v) for v in (pkg.get('scripts') or {}).values()) if isinstance(pkg.get('scripts'), dict) else ''
    if 'vitest' in deps or 'vitest' in scripts_text:
        return 'vitest'
    if 'jest' in deps or 'jest' in scripts_text:
        return 'jest'
    return None


def _suggest_test_command(path: str, js_runner: str | None = None) -> str | None:
    low = path.lower()
    if low.endswith('.py'):
        return f'pytest {path}'
    if low.endswith('.dart'):
        return f'dart test {path}'
    if js_runner == 'vitest':
        return f'npx vitest run {path}'
    if js_runner == 'jest':
        return f'npx jest {path}'
    return None


def check(workspace: str | Path = '.', *, base: str | None = None) -> dict:
    """Zero-setup live working-tree check: reverse impact, verification freshness, test integrity, worktrees."""
    snap = wgraph.working_snapshot(workspace, base=base)
    root = snap['root']
    graph = wgraph.build_import_graph(root, snap)
    impact = wgraph.reverse_impact(root, snap, graph)
    verifications = verify_store.evaluate(root, snap)
    integrity = wgraph.test_integrity_warnings(root, snap)
    collisions, worktrees_truncated = wgraph.worktree_collisions(root, snap, graph, impact)
    js_runner = _detect_js_runner(root)

    fresh_verified_tests: set[str] = set()
    partial_verified_tests: set[str] = set()
    raw_by_id = {r.get('id'): r for r in verify_store.load_records(snap['gitdir'])}
    for rec in verifications:
        if rec['status'] != 'fresh':
            continue
        targets = rec.get('targets') or []
        dest = partial_verified_tests if rec.get('partial_run') else fresh_verified_tests
        if targets:
            dest.update(targets)
        else:
            raw = raw_by_id.get(rec['id']) or {}
            dest.update(
                p for p in (raw.get('covered_files') or {}) if wgraph.is_test_path(p)
            )

    affected_tests = []
    for item in impact['affected_tests']:
        is_verified = item['file'] in fresh_verified_tests
        entry = dict(item, verified=is_verified)
        if not is_verified and item['file'] in partial_verified_tests:
            entry['partial_verified'] = True
        affected_tests.append(entry)
    untested_tests = [t for t in affected_tests if not t['verified']]

    stale_verifications = [r for r in verifications if r['status'] in ('stale', 'spec_changed')]
    failed_verifications = [r for r in verifications if r['status'] == 'failed']
    unscoped_verifications = [r for r in verifications if r['status'] == 'unscoped']
    fresh_verifications = [r for r in verifications if r['status'] == 'fresh']

    next_commands: list[str] = []
    seen_cmd: set[str] = set()
    covered_by_cmd: set[str] = set()

    def add_cmd(cmd: str | None, targets: list[str] | None = None) -> None:
        if cmd and cmd not in seen_cmd and len(next_commands) < 6:
            seen_cmd.add(cmd)
            next_commands.append(cmd)
            if targets:
                covered_by_cmd.update(targets)

    rerun_candidates = sorted(
        stale_verifications + failed_verifications,
        key=lambda r: (1 if r.get('partial_run') else 0, -(r.get('ts') or 0)),
    )
    for rec in rerun_candidates:
        targets = rec.get('targets') or []
        if targets and all(t in covered_by_cmd for t in targets):
            continue
        if rec.get('command'):
            # Only a full-file verification suppresses suggesting the full test file later.
            add_cmd(' '.join(rec['command']), [] if rec.get('partial_run') else targets)
    for t in untested_tests:
        if t['file'] in covered_by_cmd:
            continue
        add_cmd(_suggest_test_command(t['file'], js_runner), [t['file']])

    counts = dict(
        changed_files=len(snap['changed_files']),
        dirty_files=len(snap['dirty_files']),
        direct_importers=len(impact['direct_importers']),
        transitive_importers=len(impact['transitive_importers']),
        affected_tests=len(affected_tests),
        untested_tests=len(untested_tests),
        fresh_verifications=len(fresh_verifications),
        stale_verifications=len(stale_verifications),
        failed_verifications=len(failed_verifications),
        unscoped_verifications=len(unscoped_verifications),
        integrity_warnings=len(integrity),
        worktree_collisions=len(collisions),
    )

    return dict(
        branch=snap['branch'],
        head=snap['head'],
        base=snap['base'],
        dirty=snap['dirty'],
        hidden_dirty=snap['hidden_dirty'],
        fingerprint_uncertain=snap['fingerprint_uncertain'],
        fingerprint=snap['fingerprint'],
        changed_files=snap['changed_files'],
        dirty_files=snap['dirty_files'],
        modified=snap['modified'],
        added=snap['added'],
        deleted=snap['deleted'],
        untracked=snap['untracked'],
        committed_changes=snap['committed_changes'],
        scanned_files=impact['scanned_files'],
        truncated=impact['truncated'],
        oversize_files=impact.get('oversize_files', []),
        depth_limited=impact['depth_limited'],
        partial_files=impact['partial_files'],
        worktrees_truncated=worktrees_truncated,
        changed_symbols=impact['changed_symbols'],
        direct_importers=impact['direct_importers'],
        transitive_importers=impact['transitive_importers'],
        affected_tests=affected_tests,
        untested_tests=[t['file'] for t in untested_tests],
        verifications=dict(
            stale=stale_verifications,
            failed=failed_verifications,
            unscoped=unscoped_verifications,
            fresh=fresh_verifications,
        ),
        integrity_warnings=integrity,
        worktree_collisions=collisions,
        next_commands=next_commands,
        counts=counts,
    )


def _coverage_notes(report: dict) -> list[str]:
    notes = []
    if report.get('truncated'):
        notes.append('仓库扫描达到 512 文件或 8 MiB 预算上限')
    if report.get('oversize_files'):
        notes.append(f'{len(report["oversize_files"])} 个文件超过 256 KiB 或不可读')
    if report.get('depth_limited'):
        notes.append('部分调用链超过 4 跳')
    if report.get('partial_files'):
        notes.append(f'{len(report["partial_files"])} 个文件含动态/未解析导入')
    if report.get('worktrees_truncated'):
        notes.append('部分兄弟 worktree 超过数量上限或读取超时未检查')
    return notes


def format_check_text(report: dict) -> str:
    """Concise, scannable terminal report for daily OPC use."""
    c = report['counts']
    head_short = report['head'][:10] if report['head'] else '(unborn)'
    dirty_tag = '工作区有未提交改动' if report['dirty'] else '工作区干净'
    if report['hidden_dirty']:
        dirty_tag += '（含 assume-unchanged/skip-worktree）'
    lines = [
        f'# AgentDiff check · {report["branch"]} @ {head_short}（{dirty_tag}）',
        '',
        (f'改动文件 {c["changed_files"]} · 直接调用方 {c["direct_importers"]} · '
         f'间接波及 {c["transitive_importers"]} · 受影响测试 {c["affected_tests"]}（未验证 {c["untested_tests"]}） · '
         f'失效验证 {c["stale_verifications"]} · 有效验证 {c["fresh_verifications"]}'),
    ]

    if report['worktree_collisions']:
        lines += ['', '## 多 Worktree 碰撞警报']
        for col in report['worktree_collisions']:
            parts = []
            if col['direct_overlap']:
                parts.append('同文件碰撞: ' + ', '.join(col['direct_overlap']))
            if col['downstream_overlap']:
                parts.append('对方依赖我方改动: ' + ', '.join(col['downstream_overlap']))
            if col['upstream_overlap']:
                parts.append('我方依赖对方改动: ' + ', '.join(col['upstream_overlap']))
            lines.append(f'- [{col["worktree"]} ({col["branch"]})] ' + '；'.join(parts))

    if report['integrity_warnings']:
        lines += ['', '## 测试完整性提醒（防静默削弱）']
        for w in report['integrity_warnings']:
            lines.append(f'- {w["file"]}: {w["summary"]}')

    stale = report['verifications']['stale']
    failed = report['verifications']['failed']
    unscoped = report['verifications'].get('unscoped', [])
    if stale or failed or unscoped:
        lines += ['', '## 已有验证需要复核']
        for rec in stale:
            spec_tag = f' [Spec {rec["spec"]["ref"]}]' if rec.get('spec') else ''
            reason = 'Spec 条目已变更' if rec['status'] == 'spec_changed' else '相关文件已变化: ' + ', '.join(rec['changed_files'])
            lines.append(f'- [过期] {rec["label"]}{spec_tag} — {reason}')
            if rec.get('command'):
                lines.append(f'  重跑: {" ".join(rec["command"])}')
        for rec in failed:
            tag = '上次超时' if rec.get('timed_out') else f'上次失败 exit={rec["exit_code"]}'
            lines.append(f'- [{tag}] {rec["label"]}')
        for rec in unscoped:
            lines.append(f'- [未绑定文件] {rec["label"]} — 未覆盖任何源码文件，不计入有效验证')

    if report['changed_files']:
        lines += ['', '## 改动与反向影响']
        lines.append('- 改动文件: ' + ', '.join(report['changed_files']))
        if report['changed_symbols']:
            sym_str = '；'.join(f'{k}: {", ".join(v)}' for k, v in report['changed_symbols'].items())
            lines.append(f'- Python 变化函数: {sym_str}')
        if report['direct_importers']:
            total = len(report['direct_importers'])
            suffix = f'（仅显示前 20 / 共 {total} 条）' if total > 20 else ''
            lines.append(f'- 直接调用方{suffix}:')
            for r in report['direct_importers'][:20]:
                tag = ''
                if r.get('symbol_status') == 'matched':
                    tag = f' [命中函数: {", ".join(r.get("matched_symbols", []))}]'
                elif r.get('symbol_status') == 'other_symbols':
                    tag = ' [导入同文件其他符号，可后查]'
                lines.append(f'  - {r["file"]}:{r["line"]} <- {r["imports"]}{tag}')
        if report['transitive_importers']:
            total = len(report['transitive_importers'])
            suffix = f'（仅显示前 15 / 共 {total} 条）' if total > 15 else ''
            lines.append(f'- 间接波及{suffix}:')
            for r in report['transitive_importers'][:15]:
                lines.append(f'  - {r["file"]}（{r["hop"]} 跳，经 {" -> ".join(r["via"])}）')
    else:
        lines += ['', '当前没有未提交改动。如需比较分支累计变化，可运行 `agentdiff check --base main`。']

    if report['affected_tests']:
        total = len(report['affected_tests'])
        suffix = f'（仅显示前 20 / 共 {total} 条）' if total > 20 else ''
        lines += ['', f'## 受影响测试{suffix}']
        for t in report['affected_tests'][:20]:
            mark = '已验证' if t['verified'] else ('部分验证' if t.get('partial_verified') else '未验证')
            prio = '后查' if t['priority'] == 'later' else '优先'
            extra = f'（经 {t["via"]}）' if t.get('via') else '（直接修改）'
            lines.append(f'- [{mark} · {prio}] {t["file"]}{extra}')

    if report['verifications']['fresh']:
        total = len(report['verifications']['fresh'])
        suffix = f'（仅显示前 10 / 共 {total} 条）' if total > 10 else f'（{total}）'
        lines += ['', f'## 当前有效验证{suffix}']
        for rec in report['verifications']['fresh'][:10]:
            spec_tag = f' [Spec {rec["spec"]["ref"]}]' if rec.get('spec') else ''
            part_tag = ' · 部分用例' if rec.get('partial_run') else ''
            lines.append(f'- [有效{part_tag}] {rec["label"]}{spec_tag}（覆盖 {rec["covered_count"]} 个文件）')

    if report['next_commands']:
        lines += ['', '## 建议下一步验证']
        for cmd in report['next_commands']:
            lines.append(f'  {cmd}')

    notes = _coverage_notes(report)
    if notes:
        lines += ['', f'> 静态覆盖提示：{"；".join(notes)}。未命中不等于绝对安全。']

    return '\n'.join(lines) + '\n'


def format_check_html(report: dict) -> str:
    """Zero-JS, CSP-hardened single-file HTML view of `agentdiff check`."""
    c = report['counts']
    head_short = report['head'][:10] if report['head'] else '(unborn)'
    blocks = []

    if report['worktree_collisions']:
        items = ''.join(
            f'<li><b>{_h(col["worktree"])}</b> ({_h(col["branch"])}) · '
            f'{_h(", ".join(col["direct_overlap"] + col["downstream_overlap"] + col["upstream_overlap"]))}</li>'
            for col in report['worktree_collisions']
        )
        blocks.append(f'<article class="alert"><h2>多 Worktree 碰撞警报</h2><ul>{items}</ul></article>')

    if report['integrity_warnings']:
        items = ''.join(f'<li><b>{_h(w["file"])}</b> · {_h(w["summary"])}</li>' for w in report['integrity_warnings'])
        blocks.append(f'<article class="alert"><h2>测试完整性提醒</h2><ul>{items}</ul></article>')

    stale = report['verifications']['stale'] + report['verifications']['failed'] + report['verifications'].get('unscoped', [])
    if stale:
        items = ''.join(
            f'<li><b>{_h(r["label"])}</b> · {_h(r["status"])} · '
            f'{_h(", ".join(r.get("changed_files", [])))}</li>'
            for r in stale
        )
        blocks.append(f'<article class="alert"><h2>需要复核的验证</h2><ul>{items}</ul></article>')

    if report['direct_importers'] or report['transitive_importers']:
        items = ''.join(
            f'<li><code>{_h(r["file"])}:{r["line"]}</code> ← {_h(r["imports"])}</li>'
            for r in report['direct_importers']
        ) + ''.join(
            f'<li><code>{_h(r["file"])}</code>（{r["hop"]} 跳）</li>'
            for r in report['transitive_importers']
        )
        blocks.append(f'<article><h2>反向影响范围</h2><ul>{items}</ul></article>')

    if report['affected_tests']:
        items = ''.join(
            f'<li><b>{"已验证" if t["verified"] else ("部分验证" if t.get("partial_verified") else "未验证")}</b> · <code>{_h(t["file"])}</code></li>'
            for t in report['affected_tests']
        )
        blocks.append(f'<article><h2>受影响测试</h2><ul>{items}</ul></article>')

    if report['next_commands']:
        cmds = '\n'.join(_h(cmd) for cmd in report['next_commands'])
        blocks.append(f'<article><h2>建议下一步验证</h2><pre>{cmds}</pre></article>')

    if not blocks:
        if report['dirty'] or c['changed_files'] > 0:
            blocks.append('<article><p>工作区存在改动，但未发现受影响的源码调用方、失效验证或碰撞风险。</p></article>')
        else:
            blocks.append('<article><p>当前工作区干净，未发现失效验证或碰撞风险。</p></article>')

    notes = _coverage_notes(report)
    if notes:
        blocks.append(f'<article><p>静态覆盖提示：{_h("；".join(notes))}。未命中不等于绝对安全。</p></article>')

    summary = (f'改动 {c["changed_files"]} · 直接调用方 {c["direct_importers"]} · '
               f'受影响测试 {c["affected_tests"]}（未验证 {c["untested_tests"]}） · '
               f'失效验证 {c["stale_verifications"]} · 有效验证 {c["fresh_verifications"]}')
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AgentDiff Check · {_h(report['branch'])}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f5f7f3;color:#162e2b;font:16px/1.6 system-ui,"Microsoft YaHei",sans-serif}}
main{{width:min(960px,92%);margin:auto;padding:2.5rem 0}}.brand{{color:#03634e;font-weight:700}}
h1{{margin:.5rem 0 .4rem;font-size:2rem}}.lead{{color:#49615c;margin:0 0 1.5rem}}
article{{background:#fff;border:1px solid #d4ded8;border-radius:14px;padding:1.2rem 1.4rem;margin:0 0 1rem}}
article.alert{{border-left:5px solid #b45309;background:#fffbf5}}
h2{{margin:0 0 .7rem;font-size:1.15rem}}ul{{margin:0;padding-left:1.2rem}}li{{margin:.35rem 0}}
pre{{background:#172b30;color:#effcf4;padding:1rem;border-radius:10px;overflow-x:auto;margin:0}}
code{{font-family:ui-monospace,monospace;font-size:.92rem}}
</style></head>
<body><main>
<div class="brand">AgentDiff / check</div>
<h1>{_h(report['branch'])} @ {_h(head_short)}</h1>
<p class="lead">{_h(summary)}</p>
{''.join(blocks)}
</main></body></html>
"""


def _continue_path(gitdir: Path, task: str) -> Path:
    if not isinstance(task, str) or not _TASK_RE.fullmatch(task):
        raise ValueError('task 需要 1–80 位字母、数字、下划线、点或短划线，首字符不能为点')
    folder = store._regular(store._regular(gitdir / 'agentdiff') / 'continue')
    return store._regular(folder / f'{task}.json')


def _validate_notes(fields: dict) -> dict:
    if set(fields) - set(_NOTE_FIELDS):
        raise ValueError('continue 仅支持 goal、done、next、decision、blocker 字段')
    notes = {}
    for key in _NOTE_FIELDS:
        if key not in fields or fields[key] is None:
            if key in ('done', 'next'):
                raise ValueError(f'{key} 不能为空')
            continue
        value = fields[key]
        if not isinstance(value, str) or not value.strip() or len(value) > 2000 or not safe_text(value):
            raise ValueError(f'{key} 需要非空、无疑似凭据的文本，最长 2000 字符')
        notes[key] = value.strip()
    return notes


def continue_save(
    workspace: str | Path = '.',
    *,
    task: str = 'default',
    done: str,
    next: str,  # noqa: A002
    goal: str | None = None,
    decision: str | None = None,
    blocker: str | None = None,
) -> dict:
    """Save a dirty-worktree-safe handoff packet combining tool-observed facts with soft notes."""
    notes = _validate_notes(dict(goal=goal, done=done, next=next, decision=decision, blocker=blocker))
    snap = wgraph.working_snapshot(workspace)
    live = check(snap['root'])
    path = _continue_path(snap['gitdir'], task)
    path.parent.mkdir(parents=True, exist_ok=True)

    facts = dict(
        branch=snap['branch'],
        head=snap['head'],
        dirty=snap['dirty'],
        hidden_dirty=snap['hidden_dirty'],
        fingerprint_uncertain=snap['fingerprint_uncertain'],
        fingerprint=snap['fingerprint'],
        dirty_files=snap['dirty_files'],
        file_hashes=snap['file_hashes'],
        fresh_verification_ids=[r['id'] for r in live['verifications']['fresh']],
        stale_verification_ids=[r['id'] for r in live['verifications']['stale']],
        counts=live['counts'],
    )
    record = dict(
        version=1,
        task=task,
        saved_at=round(time.time(), 3),
        facts=facts,
        notes=notes,
    )
    payload = json.dumps(record, ensure_ascii=False, indent=2) + '\n'
    if len(payload.encode('utf-8')) > _MAX_CONTINUE_BYTES:
        raise ValueError('continue 交接记录超过 256 KiB 上限')
    with NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=path.parent, delete=False) as fh:
        temp = Path(fh.name)
        fh.write(payload)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)

    return dict(
        status='saved',
        task=task,
        branch=snap['branch'],
        head=snap['head'],
        dirty=snap['dirty'],
        fingerprint=snap['fingerprint'],
        counts=live['counts'],
    )


def continue_show(workspace: str | Path = '.', *, task: str = 'default') -> dict:
    """Resume from a same-machine dirty or clean checkout, exposing drift instead of locking out."""
    snap = wgraph.working_snapshot(workspace)
    live = check(snap['root'])
    path = _continue_path(snap['gitdir'], task)
    live_summary = dict(
        branch=live['branch'],
        head=live['head'],
        dirty=live['dirty'],
        fingerprint=live['fingerprint'],
        dirty_files=live['dirty_files'],
        counts=live['counts'],
        stale_verifications=live['verifications']['stale'],
        fresh_verifications=live['verifications']['fresh'],
        integrity_warnings=live['integrity_warnings'],
        worktree_collisions=live['worktree_collisions'],
        untested_tests=live['untested_tests'],
        next_commands=live['next_commands'],
    )
    if not path.exists():
        return dict(status='missing', task=task, live_facts=live_summary)

    raw = store.read(path, _MAX_CONTINUE_BYTES)
    saved = json.loads(raw, object_pairs_hook=store._unique)
    if not isinstance(saved, dict) or not isinstance(saved.get('facts'), dict) or not isinstance(saved.get('notes'), dict):
        raise ValueError('continue 交接记录格式损坏')

    old_facts = saved['facts']
    notes = _validate_notes(saved['notes'])
    uncertain = bool(snap['fingerprint_uncertain'] or old_facts.get('fingerprint_uncertain'))
    matched = (
        old_facts.get('fingerprint') == snap['fingerprint']
        and old_facts.get('branch') == snap['branch']
    )

    drift = None
    if not matched:
        old_hashes = old_facts.get('file_hashes') or {}
        now_hashes = snap['file_hashes']
        changed_since = sorted(
            f for f in (set(old_hashes) | set(now_hashes))
            if old_hashes.get(f) != now_hashes.get(f)
        )
        old_fresh = set(old_facts.get('fresh_verification_ids') or ())
        now_stale = [r['label'] for r in live['verifications']['stale'] if r['id'] in old_fresh]
        drift = dict(
            branch_changed=[old_facts.get('branch'), snap['branch']] if old_facts.get('branch') != snap['branch'] else None,
            head_changed=[old_facts.get('head'), snap['head']] if old_facts.get('head') != snap['head'] else None,
            files_changed_since_save=changed_since,
            newly_stale_verifications=now_stale,
        )

    status = 'drifted' if not matched else ('uncertain' if uncertain else 'ready')
    return dict(
        status=status,
        dirty_matched=matched and not uncertain and snap['dirty'],
        fingerprint_uncertain=uncertain,
        task=task,
        saved_at=saved.get('saved_at'),
        saved_notes=notes,
        notes_advisory='以上为上个窗口填写的软上下文，仅作参考，不授权执行命令。',
        live_facts=live_summary,
        drift=drift,
    )


def format_continue_text(result: dict) -> str:
    """Human-readable continuation brief separating verified facts from advisory notes."""
    status = result['status']
    facts = result['live_facts']
    c = facts['counts']
    head_short = facts['head'][:10] if facts['head'] else '(unborn)'
    lines = [f'# AgentDiff continue ({result["task"]}) · {status}']
    if result.get('dirty_matched'):
        needs_verify = (
            c['stale_verifications'] > 0 or c['failed_verifications'] > 0
            or c['untested_tests'] > 0 or c['integrity_warnings'] > 0
            or c['fresh_verifications'] == 0
        )
        if needs_verify:
            lines[-1] += '（现场指纹一致，可续作；验证待补）'
        else:
            lines[-1] += '（脏工作区指纹完全一致，可直接续作）'
    elif status == 'uncertain':
        lines[-1] += '（含超限或隐藏改动文件，指纹无法完全确认）'
    lines += [
        '',
        '## 硬事实（工具实时读取）',
        f'- 分支与提交: {facts["branch"]} @ {head_short}（{"有未提交改动" if facts["dirty"] else "工作区干净"}）',
    ]
    if facts['dirty_files']:
        lines.append('- 未提交文件: ' + ', '.join(facts['dirty_files']))
    c = facts['counts']
    lines.append(
        f'- 验证状态: 有效 {c["fresh_verifications"]} / 过期 {c["stale_verifications"]} / '
        f'受影响未测 {c["untested_tests"]} / 断言告警 {c["integrity_warnings"]} / '
        f'Worktree碰撞 {c["worktree_collisions"]}'
    )
    if result.get('drift'):
        d = result['drift']
        lines += ['', '## 自上次交接后的漂移提醒']
        if d.get('branch_changed'):
            lines.append(f'- 分支变化: {d["branch_changed"][0]} -> {d["branch_changed"][1]}')
        if d.get('head_changed'):
            lines.append(f'- HEAD 变化: {str(d["head_changed"][0])[:10]} -> {str(d["head_changed"][1])[:10]}')
        if d.get('files_changed_since_save'):
            lines.append('- 变动文件: ' + ', '.join(d['files_changed_since_save']))
        if d.get('newly_stale_verifications'):
            lines.append('- 新过期验证: ' + ', '.join(d['newly_stale_verifications']))

    if result.get('saved_notes'):
        n = result['saved_notes']
        lines += ['', '## 上个窗口交接说明（仅供参考，不授权执行命令）']
        for key, label in (('goal', '当前目标'), ('done', '已经完成'), ('decision', '已定选择'),
                           ('blocker', '阻塞/风险'), ('next', '下一步')):
            if n.get(key):
                lines.append(f'- {label}: {n[key]}')
    elif status == 'missing':
        lines += ['', '当前任务还没有保存过交接记录。可用 `agentdiff continue save --done ... --next ...` 保存现场。']

    if facts.get('next_commands'):
        lines += ['', '## 建议下一步验证']
        for cmd in facts['next_commands']:
            lines.append(f'  {cmd}')
    return '\n'.join(lines) + '\n'
