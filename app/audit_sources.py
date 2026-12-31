"""Read independent audit notes and check locations against a bounded Git snapshot."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re

from . import handoff_git as git, team_store as store
from .core_utils import credential_line, digest, is_sensitive_path as _sensitive, safe_relative
from .team_updates import validate_text

MAX_REPORTS = 16
MAX_BYTES = 32 * 1024
MAX_CLAIMS = 256
MAX_REFS = 256
REANCHOR = ('提交历史已分叉（history_diverged，可能经过 squash 或 rebase）。'
            '请按当前 HEAD 重新核对结论和引用，将报告头的 at: <HEAD> 填为完整提交 ID。')

# Plain path:line[-end] or GitHub's path#Lline[-Lend]. Never follow URLs.
_LOCATION = re.compile(
    r'(?<![\w./:\\-])(?P<path>(?:[A-Za-z]:)?[\w./\\@+-]{1,256})'
    r'(?::|#L)(?P<start>\d{1,7})(?:[-–—]L?(?P<end>\d{1,7}))?(?![\w–—-])')
_HEADER = re.compile(r'^(by|task|at|由|作者|提交|版本|任务)\s*[:：]\s*(.*)$', re.I)
_HEADER_ALIAS = {'由': 'by', '作者': 'by', '提交': 'at', '版本': 'at', '任务': 'task'}
_QUOTE_PREFIX = re.compile(r'^(?:quote|引用)\s*[:：]\s*(.*)$', re.I)
_VERSION = re.compile(r'(?:版本核对[：:]\s*)?HEAD\s*(?:为|[=:：])\s*\x60?([a-f0-9]{7,64})\x60?[。.]?', re.I)
_BULLET = re.compile(r'^(?:[-+*]|\d+[.)、])\s+')
_SECTION = re.compile(r'^(?:#{1,6}\s+(.+)|\*\*([^*]+?)\*\*[:：]?)$')
_INHERIT = re.compile(r'(?:同文件|同一文件|same file)\s*(?:第|:)?\s*\x60?(\d{1,7})(?:[-–—](\d{1,7}))?', re.I)
_SHORT_RANGE = re.compile(r'[。；;]\s*\x60(\d{1,7})[-–—](\d{1,7})\x60')
_COMMA_RANGE = re.compile(
    r',\s*(\d{1,7})(?:[-–—](\d{1,7}))?(?![\w–—-]|'
    r'(?:\s*(?:秒|毫秒|分钟|小时|次|条|个|页|行|字节|ms\b|s\b|m\b|h\b|[KMGT]i?B\b|=)))',
    re.I,
)
_LITERAL = re.compile(r'([A-Za-z_][A-Za-z_0-9]{0,60})\s*=\s*(-?\d{1,16}|[Tt]rue|[Ff]alse)')
_ASSERTION = re.compile(r'(?<![\w.])' + _LITERAL.pattern + r'(?![\w.]|\s*[-+*/%|&^<>=])')


def _references(line, previous):
    refs = []
    matches = [m for rx in (_LOCATION, _INHERIT, _SHORT_RANGE) for m in rx.finditer(line)]
    for match in sorted(matches, key=lambda m: m.start()):
        if match.re is _LOCATION:
            name = match['path'].removeprefix('./')
            if '.' not in name and '/' not in name:
                continue
            previous, first, last = name, match['start'], match['end']
        elif previous and (match.re is _INHERIT or refs):
            first, last = match[1], match[2]
        else:
            continue
        refs.append(dict(path=previous, start=int(first), end=int(last or first)))
        if match.re is _LOCATION:
            pos = match.end()
            while (extra := _COMMA_RANGE.match(line, pos)) is not None:
                refs.append(dict(path=previous, start=int(extra[1]), end=int(extra[2] or extra[1])))
                pos = extra.end()
    return refs


def parse(text, filename):
    """One claim per nonempty Markdown line. A source is never a command or a model prompt."""
    if not isinstance(text, str) or len(text.encode('utf-8')) > MAX_BYTES:
        raise ValueError('审计文件应为不超过 32 KiB 的文本')
    suspect = credential_line(text)
    if suspect is not None:
        raise ValueError(f'审计文件第 {suspect} 行含疑似凭据')
    filename = validate_text(filename, 160)
    text = text.replace('\r\n', '\n').lstrip('\ufeff')
    fields, rows = {}, []
    header, fence, section, previous = True, '', '', ''
    for n, raw in enumerate(text.split('\n'), 1):
        if not raw.strip():
            if fields:
                header = False
            continue
        line = validate_text(raw.replace('\t', ' '), 1600)
        if header:
            if line == '---':
                header = not fields
                continue
            field = _HEADER.fullmatch(line)
            if field:
                raw_key = field[1].lower()
                key = _HEADER_ALIAS.get(raw_key, raw_key)
                if key in fields:
                    raise ValueError('审计报告头部重复')
                fields[key] = validate_text(field[2], 80)
                continue
            header = False
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = ''
            continue
        marker = re.match(r'(~{3,}|[\x60]{3,})', line)
        if marker:
            fence = marker[1]
            continue
        if line.startswith('>') or line in ('---', '***', '___'):
            continue
        line = _BULLET.sub('', line)
        version_line = _VERSION.fullmatch(line)
        if version_line and fields.get('at', '').lower().startswith(version_line[1].lower()):
            continue
        title = _SECTION.fullmatch(line)
        if title:
            section = (title[1] or title[2]).strip('：: ')
            previous = ''
            continue
        quote_match = _QUOTE_PREFIX.fullmatch(line)
        if quote_match:
            if not rows or not rows[-1]['evidence'] or rows[-1].get('quote'):
                raise ValueError('quote 只能跟在带有代码引用的结论后')
            rows[-1]['quote'] = validate_text(quote_match[1], 400)
            continue
        if len(rows) >= MAX_CLAIMS:
            raise ValueError('审计结论过多，请分批比较')
        refs = _references(line, previous)
        previous = refs[0]['path'] if len({r['path'] for r in refs}) == 1 else ''
        rows.append(dict(line=n, text=line, section=section, evidence=refs))
    if not rows:
        raise ValueError('审计报告缺少正文')
    by = validate_text(fields.get('by', Path(filename).stem), 80)
    at = fields.get('at', '').lower()
    if at and not git._OID.fullmatch(at):
        raise ValueError('at 必须是完整的 Git 提交 ID')
    task = fields.get('task', '')
    if task and not re.fullmatch(r'[a-zA-Z0-9_-]{1,40}', task):
        raise ValueError('审计任务 ID 无效')
    version = digest([by, filename, text])
    for row in rows:
        row.update(id=f'{version[:12]}-{row["line"]}', by=by, file=filename, task=task, at=at)
    return dict(by=by, file=filename, task=task, at=at, version=version, claims=rows)


def load(paths):
    if not 1 <= len(paths) <= MAX_REPORTS:
        raise ValueError('请提供 1–16 份独立报告，或将 Markdown 放入 audits/ 目录')
    reports, seen = [], set()
    for name in paths:
        path = Path(name)
        try:
            record = parse(store.read(path, MAX_BYTES), path.name)
        except UnicodeError:
            raise ValueError('审计报告应为 UTF-8 文本') from None
        key = record['by'].casefold()
        if key in seen:
            raise ValueError('同一署名只能提供一份报告，请检查 by 字段')
        seen.add(key)
        reports.append(record)
    claims = [c for r in reports for c in r['claims']]
    if len(claims) > MAX_CLAIMS or sum(len(c['evidence']) for c in claims) > MAX_REFS:
        raise ValueError('每批至多 256 条结论和 256 处引用，请分批比较')
    return sorted(reports, key=lambda r: r['by'].casefold())


def directory(folder):
    audits = store._regular(folder / 'audits')
    if not audits.exists():
        return []
    files = []
    for path in audits.iterdir():
        if path.suffix == '.md':
            files.append(path)
            if len(files) > MAX_REPORTS:
                raise ValueError('每批至多 16 份审计报告')
    return files


def _eligible(path):
    return (safe_relative(path) == path and not _sensitive(path)
            and not store.metadata(path) and not path.startswith('TEAM/audits/'))


def _locations(repo, claims):
    """Never include Git blob contents in the result, including on failed matches."""
    refs = [e for c in claims for e in c['evidence']]
    if not refs:
        return {}
    files = git.tree_blobs(repo.root, repo.head)
    names = defaultdict(list)
    for name in files:
        if _eligible(name):
            names[name.rsplit('/', 1)[-1]].append(name)
    selected, remaining = {}, 4 * 1024 * 1024
    for ref in refs:
        path = ref['path']
        if not _eligible(path):
            ref['status'] = 'invalid'
            continue
        if path not in files and '/' not in path:
            choices = names[path]
            if len(choices) > 1:
                ref['status'] = 'ambiguous'
                continue
            if choices:
                path = ref['path'] = choices[0]
        if path not in files:
            ref['status'] = 'missing_file'
        elif path not in selected:
            _, size = files[path]
            if size > min(remaining, 256 * 1024):
                ref['status'] = 'unavailable'
            else:
                selected[path] = files[path]
                remaining -= size
    data = {}
    for path, raw in git.read_blobs(repo.root, selected).items():
        if b'\0' not in raw:
            try:
                data[path] = raw.decode('utf-8-sig').splitlines()
            except UnicodeError:
                continue
    return data


def _check(ref, data, claim):
    lines = data.get(ref['path'])
    if lines is None:
        return 'unreadable'
    first, last = ref['start'], ref['end']
    if not 1 <= first <= last <= len(lines):
        return 'out_of_range'
    block = lines[first - 1:last]
    if not any(line.strip() for line in block):
        return 'blank'
    quote = claim.get('quote')
    quote_matched = False
    if quote:
        needles = [quote]
        if len(quote) >= 3 and quote[0] == quote[-1] == '\x60' and quote.count('\x60') == 2:
            needles.append(quote[1:-1])
        if any(n in line for n in needles for line in block):
            quote_matched = True
        else:
            # Only mark quote_mismatch if NO cited range across the claim contains the quote.
            other_matched = False
            for r in claim['evidence']:
                if r is ref:
                    continue
                other_lines = data.get(r['path'])
                if (other_lines is not None and 1 <= r['start'] <= r['end'] <= len(other_lines)
                        and any(n in line for n in needles for line in other_lines[r['start'] - 1:r['end']])):
                    other_matched = True
                    break
            if not other_matched:
                return 'quote_mismatch'
    if not claim['at']:
        return 'unpinned'
    # Test only simple, whole-line Python constants. Never evaluate source, or
    # return the source value. This says nothing about the effective runtime value.
    if first == last and ref['path'].endswith('.py'):
        literal = _LITERAL.fullmatch(block[0].partition('#')[0].strip())
        assertion = _LOCATION.sub(' ', claim['text']).replace(chr(96), ' ').strip(' .。')
        asserted = _ASSERTION.search(assertion) if assertion.count('=') == 1 else None
        if literal and asserted and asserted[1] == literal[1]:
            ref['literal'] = 'same' if asserted[2].lower() == literal[2].lower() else 'different'
    return 'matched' if quote_matched else 'located'


def verify(repo, reports):
    claims = [c for report in reports for c in report['claims']]
    # A short name may resolve differently after a rename or deletion.
    original = {id(r): r['path'] for c in claims for r in c['evidence']}
    try:
        data = _locations(repo, claims)
    except ValueError:
        data = None
    changes = {'': set(), repo.head: set()}
    diverged = set()
    for report in reports:
        at = report['at']
        if at not in changes:
            try:
                changes[at] = {p for p in git.changed_paths(repo.root, at, repo.head) if not store.metadata(p)}
            except ValueError as exc:
                if str(exc) == 'history_diverged':
                    diverged.add(at)
                changes[at] = None
        changed = changes[at]
        changed_names = {p.rsplit('/', 1)[-1] for p in changed or ()}
        for claim in report['claims']:
            refs = claim['evidence']
            if at in diverged:
                claim.update(reason='history_diverged', guidance=REANCHOR)
            stale = changed is None or bool(changed and not refs)
            for ref in refs:
                if changed is None or data is None:
                    ref['status'] = 'unavailable'
                elif ref['path'] in changed or original[id(ref)] in changed_names:
                    ref['status'] = 'changed'
                    stale = True
                elif 'status' not in ref:
                    ref['status'] = _check(ref, data, claim)
            claim['stale'] = stale
