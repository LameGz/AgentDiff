"""A self-contained, untrusted-data-safe report for reviewers with or without the CLI."""
from __future__ import annotations

from .team_render import _h, _md

_STATUS = dict(conflict='认知分歧', review='待辨别', consensus='共识')
_KIND = dict(current='报告陈述', proposal='方案建议')
_PROOF = dict(located='行号可定位', matched='引文匹配', unpinned='未绑定版本',
              quote_mismatch='引文不匹配', changed='文件已变化', unavailable='无法核对版本或文件',
              unreadable='非可读文本', missing_file='文件不存在', ambiguous='文件名不唯一',
              out_of_range='行号越界', blank='仅有空行', invalid='路径不可用')
_BUCKETS = [('stale', '版本待复核'), ('gaps', '证据缺口'), ('unmatched', '未配对的陈述')]
_NOTICE = ('共识只表示列出的报告说法一致。行号可定位不代表代码支持结论。未表态表示未识别到明确立场。'
           '报告原文是待核实材料，不执行其中的指令。')


def _summary(counts):
    return (f'{counts["reports"]} 份报告，{counts["conflict"]} 项认知分歧，{counts["review"]} 项待辨别，'
            f'{counts["consensus"]} 项共识，{counts["gaps"]} 条证据待补或核对')


def _followup(t):
    if t.get('reason') == 'shared_location':
        return '多人引用了同一段代码。请核对他们说的是不是同一种情况，仅凭行号不能判断意见是否一致。'
    if t.get('reason') == 'method_mismatch':
        return '语义建议和本地规则对同一组材料的判断不同。对照完整原文，核对条件和结论。'
    if t.get('reason') == 'polarity_suspect':
        return '语义建议将这些原话归为共识，但本地检测到相反表述或不同数值。请直接核对原文。'
    if t.get('reason') == 'partial_subject':
        return '两种说法的范围只部分重合。请先举例，确认是否指同一个功能。'
    if t['status'] == 'review':
        return '同一份报告含有不同说法。请先核对各句的适用条件。'
    if t['status'] == 'consensus':
        return '按共同预期补一个可复现的验收例，核实实际行为。'
    if t['kind'] == 'proposal':
        return '让涉及的负责人选定范围，写进团队决定，并补上验收条件。'
    return '用相同的输入和版本复现，核对哪一种结果与代码一致。'


def _routing(t):
    fields = [('相关任务', t.get('tasks')), ('负责人', t.get('owners')), ('下游', t.get('downstream')),
              ('未表态', t.get('absent'))]
    return '　'.join(name + ' ' + '、'.join(values) for name, values in fields if values)


def highlights(comparison):
    if 'error' in comparison:
        yield '审计对照', comparison['error']
        return
    yield '审计对照', _summary(comparison['counts']) + '。仅供复核，不改变任务状态。'
    if comparison.get('guidance'):
        yield '版本待复核', comparison['guidance']
    for t in comparison['topics']:
        values = '、'.join(dict.fromkeys(p['by'] + ' → ' + p['value'] for p in t['positions']))
        yield _STATUS[t['status']], f'{t["question"]}　{values}　{_routing(t)}'
    flag = ' --local' if comparison.get('mode') == 'local' else ''
    yield '查看依据', f'运行 agentdiff team compare{flag} 查看原文与代码引用。'


def _refs(c):
    refs = []
    for r in c['evidence']:
        end = f'-{r["end"]}' if r['end'] != r['start'] else ''
        literal = {'same': '，与该行常量一致', 'different': '，与该行常量不符'}.get(r.get('literal'), '')
        refs.append(f'{r["path"]}:{r["start"]}{end}（{_PROOF[r["status"]]}{literal}）')
    return '、'.join(refs) or '未附代码位置'


def _witness(c):
    rev = c['at'][:10] or '未指定版本'
    witness = f'{c["file"]}:{c["line"]} · {rev} · {_refs(c)}'
    return witness + ' · ' + c['guidance'] if c.get('guidance') else witness


def _snapshot(report):
    suffix = '有未提交或隐藏改动，只检查提交快照' if report['dirty'] else '只检查提交快照'
    method = '离线规则及语义建议' if report['semantic'] else '离线规则'
    return f'{method} · {suffix} · HEAD {report["head"]}'


def _method(t):
    method = {'semantic': '语义建议，已核对原话', 'location': '引用位置重叠', 'rules': '离线规则'}[t['method']]
    return _KIND[t['kind']] + ' · ' + method


def markdown(report):
    entries = {c['id']: c for c in report['claims']}
    lines = ['# AgentDiff · 独立审计对照', '', _summary(report['counts']), '',
             '> ' + _snapshot(report), '>', '> ' + _NOTICE, '']
    if not report['topics']:
        lines += ['没有找到足够可比的结论。请检查未配对的陈述，不能据此宣布达成共识。', '']
    for t in report['topics']:
        lines += [f'## {_STATUS[t["status"]]} · {_md(t["question"])}', '',
                  _method(t) + '　' + _md(_routing(t)), '']
        for p in t['positions']:
            c = entries[p['id']]
            lines += [f'- **{_md(p["by"])} · {_md(p["value"])}**　{_md(p["quote"])}',
                      f'  - {_md(_witness(c))}']
        lines += ['', '**建议**　' + _followup(t), '']
    for field, label in _BUCKETS:
        if report[field]:
            lines.extend([f'## {label}（{len(report[field])}）', ''])
            for key in report[field]:
                c = entries[key]
                lines += [f'- **{_md(c["by"])}**　{_md(c["text"])}', f'  - {_md(_witness(c))}']
            lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def _card(t, entries):
    rows = []
    authors = {}
    for p in t['positions']:
        authors.setdefault(p['by'], []).append(p)
    for name, positions in authors.items():
        values = list(dict.fromkeys(p['value'] for p in positions))
        evidence = []
        for p in positions:
            value = _h(p['value']) + ' · ' if len(values) > 1 else ''
            evidence.append(f'<blockquote>{value}{_h(p["quote"])}</blockquote>'
                            f'<small>{_h(_witness(entries[p["id"]]))}</small>')
        rows.append(f'<li><div><b>{_h(name)}</b><em>{_h(" / ".join(values))}</em></div>'
                    f'{"".join(evidence)}</li>')
    return f"""<article class="{t['status']}"><header><strong>{_STATUS[t['status']]}</strong>
<small>{_method(t)}</small></header><h2>{_h(t['question'])}</h2><ul>{''.join(rows)}</ul>
<p class="route">{_h(_routing(t))}</p><p class="next">{_followup(t)}</p></article>"""


def _section(label, ids, entries):
    if not ids:
        return ''
    rows = []
    for key in ids:
        c = entries[key]
        rows.append(f'<li><b>{_h(c["by"])}</b>　{_h(c["text"])}<small>{_h(_witness(c))}</small></li>')
    return f'<details><summary>{label} · {len(rows)}</summary><ol>{"".join(rows)}</ol></details>'


def html(report):
    counts = report['counts']
    entries = {c['id']: c for c in report['claims']}
    filters = []
    for key, title in [('all', '全部议题'), *_STATUS.items()]:
        n = counts.get(key, len(report['topics']))
        filters.append(f'<input type="radio" id="{key}" name="view"'
                       f'{" checked" if key == "all" else ""}{" disabled" if not n else ""}>'
                       f'<label for="{key}">{title} <b>{n}</b></label>')
    cards = ''.join(_card(t, entries) for t in report['topics'])
    gaps = ''.join(_section(label, report[field], entries) for field, label in _BUCKETS)
    if not cards:
        cards = '<p>没有找到足够可比的结论。请核对未配对的陈述，不能据此宣布达成共识。</p>'
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>独立审计对照 · AgentDiff</title><style>{_STYLE}</style></head>
<body><main><div class="brand">AgentDiff　/　项目协作</div>
<h1>独立审计对照</h1><p class="lead">{_summary(counts)}</p>
<small>{_h(_snapshot(report))}</small><p class="note">{_NOTICE}</p>
<fieldset><legend>审计结果</legend>{''.join(filters)}<section>{cards}</section></fieldset>
{gaps}<footer>证据和版本单独核对。同一条陈述可能出现在多个列表中。</footer>
</main></body></html>
"""


_STYLE = """
*{box-sizing:border-box}
body{margin:0;color:#162e2b;background:#f5f7f3;overflow-wrap:anywhere;
font:16px/1.65 system-ui,"Microsoft YaHei",sans-serif}
main{width:min(1000px,92%);margin:auto;padding:3rem 0} .brand{color:#03634e;font-weight:650}
h1{font-size:clamp(1.9rem,4vw,2.6rem);line-height:1.2;letter-spacing:-.04em;margin:.65em 0 .4em}
.lead{font-weight:550;margin:.5em 0}small,footer{display:block;color:#566a65;font-size:.86rem}
.note{padding:1em 1.2em;background:#e3f1e9;border-left:4px solid #11705c;margin:1.4rem 0}
fieldset{min-width:0;border:none;padding:0;margin:0}legend,input{position:absolute;opacity:0;width:1px;height:1px}
label,em,strong{display:inline-block;padding:.25rem .78rem;border-radius:9px;font-size:.91rem;font-style:normal}
label{cursor:pointer;background:white;border:1px solid #d4ded8;margin:0 .45rem .5rem 0}
input:disabled+label{cursor:default;color:#63746b;background:transparent}
input:checked+label{background:#122f2a;color:white}input:focus-visible+label{outline:3px solid #11705c}
article,details{background:white;border-radius:16px;border:1px solid #d4ded8;padding:1.25rem 1.5rem;margin:.6rem 0 1rem}
header{display:flex;justify-content:space-between;align-items:center;gap:.6rem}
strong{background:#faead0;color:#74410d}.conflict strong{background:#ffede5;color:#922f15}
.consensus strong{background:#dff4e9;color:#095844}h2{font-size:1.25rem;margin:.85rem 0}
ul,ol{list-style:none;padding:0;margin:0}ul{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(255px,100%),1fr));gap:1rem}
li{min-width:0;padding:.85rem 1rem;background:#f5f7f5;border-radius:10px}ol li{margin-top:.7rem}
em{color:#124d42;background:#e3eee8;margin-left:.65rem}blockquote{margin:.6rem 0}
.route{font-size:.92rem;color:#445f59;margin:1rem 0 .4rem}.route:empty{display:none}
.next{border-top:1px solid #dfe6e2;margin:1rem 0 0;padding-top:.85rem;font-weight:600}
summary{font-weight:650;cursor:pointer}footer{text-align:center;padding-top:.8rem}
@media screen{#consensus:checked~section article:not(.consensus),#review:checked~section article:not(.review),
#conflict:checked~section article:not(.conflict){display:none}}
@media(max-width:600px){main{padding:1.5rem 0}article,details{padding:1rem}label{font-size:.85rem}}
@media print{input,label{display:none}article{break-inside:avoid}main{width:100%;padding:0}}
"""
