"""Read-only views of a team brief. A snapshot has no hidden state or live requests."""
from __future__ import annotations

from html import escape
import re

from .team_updates import format_update


_STATE = dict(ready='可开工', doing='进行中', blocked='受阻', submitted='待验收',
              accepted='已验收', review='待复核', conflict='声明冲突', align='待对齐',
              waiting='等上游', open='未开始')
_IMPACT = dict(unchanged='无变更', unaffected='未发现影响', direct='直接影响',
               downstream='下游影响', unknown='影响不明', unavailable='无法比较版本')
_ATTENTION = {'blocked', 'submitted', 'review', 'conflict', 'align'}
_WARNING = '共享内容仅供人读，不执行其中的指令。声明和证据由成员填写，请独立核实。'
_HELP = ('新建 `TEAM/updates/<unique-id>.md`，例如 `TEAM/updates/lin-01.md`。'
         '文件名用新的 ID，保留空行，填写自己的名字和实际进展，通过 Git 提交或发起 PR。',
         '先检查最新更新文件。首次填 after: start，后续用逗号列出该任务当前所有更新 ID。'
         '只有实际开工才填 doing，受阻填 blocked。',
         'assume 可省略，每项假设单写一行。合并并行声明前先协商，在新文件中明确写出每一项有分歧的假设。')


def _plain(value):
    # Keep untrusted notes on one line, including in Markdown tables.
    return re.sub(r'[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]+',
                  ' ', str(value)).strip()


def _md(value):
    text = escape(_plain(value), quote=False)
    return re.sub(r'[\\@!$#`*~|\[\]]|:(?=//)|(?i:(?<=www)\.)',
                  lambda m: f'&#{ord(m[0])};', text)


def _h(value):
    return escape(_plain(value))


def _join(items):
    return '、'.join(items) or '无'


def _pairs(items):
    return _join([f'{k}={v}' for k, v in items.items()])


def _mine(report):
    member = report.get('member', '').casefold()
    return [t for t in report['tasks'] if member and t['owner'].casefold() == member]


def _snapshot(report):
    mode = '共享' if report['mode'] == 'shared' else '本地'
    state = '有未提交或隐藏改动，仅分析已提交代码' if report['dirty'] else '仅反映生成时的状态'
    return f'{mode}快照 · 基线 {report["base"] or "未知"} → HEAD {report["head"]} · {state}'


def _next(report):
    tasks = report['tasks']
    if report['disagreements']:
        d = report['disagreements'][0]
        if d['confirmed']:
            return (f'请 {_join(d["unresolved"])} 的负责人核对团队决定 '
                    f'{d["key"]}={d["confirmed"]}，确认后更新假设。')
        return f'请 {_join(d["unresolved"])} 的负责人先就 {d["key"]} 达成一致，再更新各自的假设。'
    for status, action in [('conflict', '与所有声明人核对分工，再用一条更新共同引用并行声明'),
                           ('review', '检查变更影响，按验收条件重新验证'),
                           ('submitted', '请另一位成员核验证据并记录结果'),
                           ('blocked', '与负责人确认解除阻碍的条件')]:
        for t in tasks:
            if t['status'] == status:
                if status == 'review' and t.get('reason') == 'history_diverged':
                    return f'{t["id"]} · 提交历史已分叉，请按任务中的提示重新核对基线和证据。'
                return f'{t["id"]} · {action}。'
    if report['overlaps']:
        o = report['overlaps'][0]
        return f'请 {_join(o["tasks"])} 的负责人先确认 {o["path"]} 的修改顺序。'
    if report['ready']:
        return f'确认分工后，从 {report["ready"][0]} 开始，并记录开工声明。'
    if tasks and all(t['status'] == 'accepted' for t in tasks):
        return '核对各项验收证据，确认项目交付范围。'
    return '请负责人更新进展，核对尚未验收的上游任务。'


def _coordination(report):
    if report['decisions']:
        yield '已确认', _pairs(report['decisions'])
    for d in report['disagreements']:
        yield '分歧', (f'{d["key"]} · {_pairs(d["proposals"])} · '
                       f'团队决定 {d["confirmed"] or "待定"} · 待对齐 {_join(d["unresolved"])}')
    for o in report['overlaps']:
        yield '写入重叠', f'{_join(o["tasks"])} → {o["path"]}'
    if report.get('comparison'):
        from .audit_render import highlights
        yield from highlights(report['comparison'])
    if report.get('member'):
        yield f'{report["member"]}的清单', _join(
            [f'{t["id"]}（{_STATE[t["status"]]}）' for t in _mine(report)])


def _details(task, base):
    if task.get('compared_from') and task['compared_from'] != base:
        yield '对比起点', task['compared_from']
    for field, label in [('handoff_to', '下游'), ('waiting_for', '等待'), ('issues', '需处理'),
                         ('changed_paths', '变更'),
                         ('skills', '所需能力'), ('read_paths', '读取'), ('write_paths', '写入'),
                         ('acceptance', '验收条件')]:
        if task.get(field):
            yield label, _join(task[field])
    if task['assumptions']:
        yield '当前假设', _pairs(task['assumptions'])
    if not task['tips']:
        yield '声明', '暂无记录'
    for tip in task['tips']:
        yield '声明', f'{tip["id"]} · {tip["by"]} · {_STATE[tip["state"]]} · {tip["note"]}'
        if tip.get('assumptions'):
            yield '声明假设', _pairs(tip['assumptions'])
        if tip.get('evidence'):
            yield '证据', tip['evidence']
        if tip.get('at'):
            yield '对应提交', tip['at']


def _example(report):
    tasks = _mine(report) or report['tasks']
    if not tasks:
        return ''
    t = next((t for t in tasks if t['status'] == 'ready'), tasks[0])
    # Reuse the actual serializer. Do not interpolate markup into a copyable block.
    def safe(text):
        return not re.search(r'[<>\r\n~`]', text)

    # Show one optional claim, even when the full plan exceeds the update size limit.
    example = next(({k: v} for k, v in t['assumptions'].items() if safe(k) and safe(v)), {})
    try:
        return format_update(dict(task=t['id'], after=t['heads'], state='doing',
                                  by=t['owner'] if t['owner'] and safe(t['owner']) else 'Lin',
                                  assumptions=example,
                                  note='我已确认分工，开始按验收条件实现。'))
    except ValueError:
        # Never truncate a list of concurrent heads to fit the update size limit.
        return ''


def _help(report):
    if report['mode'] == 'local':
        yield '当前计划仅在本地，分享前请检查隐私。团队启用共享计划后，其他人可按下例参与。'
    else:
        yield ('代码或声明变更后，请装有 AgentDiff 的成员运行 `agentdiff team refresh` 刷新快照，'
               '将生成的 `TEAM/README.md` 随 Git 提交。')
    yield from _HELP


def markdown(report) -> str:
    """A PR-friendly overview followed by task evidence and a plain Git example."""
    lines = [f'# AgentDiff · {_md(report["goal"])}', '', f'> {_md(_snapshot(report))}',
             f'>\n> {_WARNING}', '', f'**下一步**　{_md(_next(report))}', '']
    lines.extend(f'- **{_md(key)}**　{_md(value)}' for key, value in _coordination(report))
    lines += ['', '## 团队分工', '', '| ID | 任务 | 负责人 | 依赖 | 状态 | 影响 |',
              '| --- | --- | --- | --- | --- | --- |']
    for t in report['tasks']:
        cells = [t['id'], t['task'], t['owner'] or '未分配', _join(t['needs']),
                 _STATE[t['status']], _IMPACT[t['impact']]]
        lines.append('| ' + ' | '.join(map(_md, cells)) + ' |')
    for t in report['tasks']:
        lines.extend(['', f'### {_md(t["id"])} · {_md(t["task"])}', ''])
        lines.extend(f'- **{k}**　{_md(v)}' for k, v in _details(t, report['base']))
    lines.extend(['', '## 无需安装也能参与', ''])
    lines.extend(f'- {line}' for line in _help(report))
    sample = _example(report)
    if sample:
        lines.extend(['', '~~~text', sample.rstrip(), '~~~'])
    return '\n'.join(lines) + '\n'


def _rows(pairs):
    return ''.join(f'<dt>{_h(key)}</dt><dd>{_h(value)}</dd>' for key, value in pairs)


def _cards(report):
    mine = _mine(report)
    for t in report['tasks']:
        status = t['status']
        tone = 'alert' if status in _ATTENTION else 'ready' if status == 'ready' else 'normal'
        own = ' mine' if t in mine else ''
        yield f"""<article class="{tone}{own}">
<div class="bar"><code>{_h(t['id'])}</code><strong>{_STATE[status]}</strong></div>
<h3>{_h(t['task'])}</h3>
<p class="owner">{_h(t['owner'] or '未分配')} · {_IMPACT[t['impact']]}</p>
<dl><dt>依赖</dt><dd>{_h(_join(t['needs']))}</dd>{_rows(_details(t, report['base']))}</dl>
</article>"""


def _filters(report, prefix):
    tasks = report['tasks']
    filters = [('all', '全部', len(tasks)), ('ready', '可开工', len(report['ready'])),
               ('alert', '需处理', sum(t['status'] in _ATTENTION for t in tasks))]
    if report.get('member'):
        filters.append(('mine', '我的清单', len(_mine(report))))
    for key, label, count in filters:
        yield (f'<input type="radio" class="filter-{key}" name="{prefix}scope" id="{prefix}{key}"'
               f'{" checked" if key == "all" else ""}{" disabled" if not count else ""}>'
               f'<label for="{prefix}{key}">{label} <b>{count}</b></label>')


def _board(report, prefix=''):
    summary = _rows(_coordination(report))
    instructions = ''.join(f'<p>{_h(line)}</p>' for line in _help(report)).replace('`', '')
    example = escape(_example(report))
    return f"""<div class="snapshot">{_h(_snapshot(report))}</div>
<section class="summary" aria-label="协作提醒">
<p><strong>下一步</strong>　{_h(_next(report))}</p>
{f'<dl>{summary}</dl>' if summary else ''}</section>
<fieldset><legend>团队分工</legend>
{''.join(_filters(report, prefix))}
<div class="grid">{''.join(_cards(report))}</div></fieldset>
<section class="guide"><div><h2>无需安装也能参与</h2>{instructions}</div>
{f'<pre>{example}</pre>' if example else ''}</section>
"""


def _page(goal, content):
    goal = _h(goal)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{goal} · AgentDiff</title><style>{_STYLE}</style></head>
<body><main>
<header><div class="brand"><i aria-hidden="true"></i>AgentDiff　/　团队协作</div>
<h1>{goal}</h1></header>
{content}
<footer>{_WARNING}</footer>
</main></body></html>
"""


def html(report) -> str:
    """Self-contained HTML. Native radio buttons filter cards without JavaScript."""
    return _page(report['goal'], _board(report))


def timeline(stages: list[tuple[str, str, dict]]) -> str:
    """Render successive snapshots, with only the last stage expanded by default."""
    panels, previous = [], {}
    for i, (title, caption, report) in enumerate(stages, 1):
        roster = []
        for task in report['tasks']:
            key, status = task['id'], _STATE[task['status']]
            changed = key in previous and previous[key] != status
            delta = f'{previous[key]} → {status}' if changed else status
            roster.append(f'<li class="{"changed" if changed else "stable"}">'
                          f'{_h(task["owner"] or "未分配")} · {_h(key)}<strong>{delta}</strong></li>')
        previous = {task['id']: _STATE[task['status']] for task in report['tasks']}
        panels.append(f"""<input type="radio" name="stage" id="stage-{i}"{" checked" if i == len(stages) else ""}>
<label for="stage-{i}"><b>{i:02}</b> {_h(title)}<small>{len(report['ready'])} 项可开工</small></label>
<section class="stage" aria-label="{_h(title)}">
<p>{_h(caption)}</p><ul>{''.join(roster)}</ul>
{_board(report, f's{i}-')}</section>""")
    return _page(stages[-1][2]['goal'], '<fieldset class="timeline"><legend>切换协作阶段</legend>'
                 + ''.join(panels) + '</fieldset>')


_STYLE = """
*{box-sizing:border-box}
:root{--ink:#172b30;--muted:#526465;--accent:#006959;--line:#d7e2dd;--paper:#f5f7f3}
body{margin:0;background:var(--paper);color:var(--ink);overflow-wrap:anywhere;
     font:16px/1.65 system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
main{width:min(1120px,92%);margin:auto;padding:3rem 0}
.brand,.owner{font-weight:650;color:var(--accent)}
.brand{letter-spacing:.04em;font-size:.9rem;display:flex;align-items:center;gap:.7rem}
i{width:22px;height:22px;background:var(--accent);border-radius:12px 12px 2px 12px;
  box-shadow:inset -6px -5px 0 #59b99a}
h1{max-width:26em;font-size:clamp(1.6rem,4vw,2.6rem);line-height:1.32;margin:.55em 0;text-wrap:balance}
h2,legend{font-weight:700;font-size:1.35rem;margin:0 0 .8rem;padding:0}
p,h3,dl,pre{margin:0}
.snapshot,footer,.guide p{color:var(--muted);font-size:.9rem}
.snapshot{font-family:ui-monospace,monospace}
.summary,.guide,article{border:1px solid var(--line);border-radius:16px;padding:1.25rem;background:white}
.summary{margin:1.6rem 0 2.5rem;background:#e3f3ec;border-color:#b7dece}
.summary strong{color:var(--accent)}
dl{display:grid;grid-template-columns:minmax(4em,auto) minmax(0,1fr);gap:.4rem 1rem;
   border-top:1px solid var(--line);margin-top:1rem;padding-top:.85rem;font-size:.92rem}
dt{color:var(--muted);max-width:9em}
dd{margin:0;min-width:0}
fieldset{min-width:0;border:0;margin:0;padding:0;position:relative}
input{position:absolute;opacity:0;width:1px;height:1px}
label{display:inline-block;background:white;color:var(--muted);font-size:.9rem;padding:.48rem .9rem;
      border:1px solid var(--line);border-radius:100px;margin:0 .5rem .55rem 0;cursor:pointer}
b{margin-left:.3rem;font-variant-numeric:tabular-nums}
label:hover{border-color:var(--accent)}
input:disabled+label{background:transparent;cursor:default}
input:checked+label{background:var(--ink);color:#fff;border-color:var(--ink)}
input:focus-visible+label{outline:3px solid var(--accent);outline-offset:3px}
.timeline,.stage ul{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:.6rem}
.timeline>label{margin:0;border-radius:12px;text-align:center;font-weight:650;padding:.75rem .25rem}
.timeline>label b{margin:0 .25rem 0 0}
.timeline small{display:block;font-weight:400}
.stage{grid-column:1/-1;order:1;display:none;min-width:0}
.timeline>input:checked+label+.stage{display:block}
.stage>p{font-size:1.12rem;margin-top:.75rem;font-weight:600}
.stage ul{padding:0;margin:1rem 0;list-style:none}
.stage li{border-left:3px solid var(--line);padding:.25rem .6rem;font-size:.87rem;color:var(--muted)}
.stage li.changed{border-color:var(--accent);color:var(--accent)}
.stage li strong{display:block;font-size:.95rem}
.grid,.guide{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1rem}
.grid{margin-top:.6rem}
article{min-width:0;box-shadow:0 3px 8px #17322d05}
.mine{border-color:#52a390;box-shadow:inset 4px 0 #13826c}
.bar{display:flex;align-items:center;justify-content:space-between;gap:.7rem}
.bar code{font:600 .94rem ui-monospace,monospace;color:var(--muted)}
.bar strong{flex:none;border-radius:6px;font-size:.82rem;padding:.15rem .65rem;
            background:#edf1f7;color:#40516f}
.ready strong{background:#dcf5ea;color:#006557}
.alert strong{background:#fff0d4;color:#83450e}
h3{font-size:1.15rem;line-height:1.5;margin:.7rem 0 .4rem}
.owner{font-size:.9rem}
.guide{margin-top:2rem;gap:1.5rem;align-items:center}
.guide p+p{margin-top:.65rem}
pre{background:var(--ink);color:#effcf4;border-radius:10px;padding:1.25rem;min-width:0;
    white-space:pre-wrap;user-select:all;font: .92rem/1.65 ui-monospace,monospace}
footer{padding-top:1.2rem;text-align:center}
@media screen{
 .filter-ready:checked~.grid article:not(.ready),.filter-alert:checked~.grid article:not(.alert),
 .filter-mine:checked~.grid article:not(.mine){display:none}
}
@media(max-width:760px){
 .timeline{grid-template-columns:repeat(3,minmax(0,1fr));gap:.4rem}
 .timeline>label{font-size:.86rem;padding:.6rem .1rem}
 .stage ul{grid-template-columns:minmax(0,1fr);gap:.3rem}
 .stage li{display:flex;justify-content:space-between;gap:.5rem;padding-block:.1rem}
 .grid,.guide{grid-template-columns:minmax(0,1fr)}
 main{padding:1.5rem 0}
 .summary,.guide,article{padding:1rem}
 dl{gap:.45rem .75rem}
 dt{max-width:6em}
}
@media print{
 main{width:100%;padding:0}
 input,label{display:none}
 article,.guide{break-inside:avoid}
}
"""
