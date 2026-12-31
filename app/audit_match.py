"""Conservative offline comparisons. Unknown language remains available for review.

A rule emits a question and an answer, never a decision. Grouping includes the
modality and condition. Answers are attributed by the parser, not by a model.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, localcontext
import re
import unicodedata

from .audit_sources import _LOCATION
from .core_utils import digest

_PROPOSAL = re.compile(
    r'范围|交付边界|本期|首版|第一版|目标|计划|要求|应当|应该|应(?:支持|允许|明确|暂停|禁止|当|在|当作|为)|'
    r'建议|打算|必须|需要|不能自动|不得|暂不纳入|不纳入|纳入本|拟定|分工|交付物|验收例|沿用现有流程|'
    r'\b(?:should|must|plan(?:ned)?|requirement|proposed?|policy|v1 scope)\b')
_OBSERVED = re.compile(r'现状|当前|现在|目前|已有|实际上|\b(?:current(?:ly)?|observed|today)\b')
_HEDGE = re.compile(
    r'[?？]|是否|可能|大概|或许|猜测|据说|疑似|不能确定|尚未明确|待确认的问题|需人确认|有待验证|'
    r'尚不清楚|没(?:有)?提到|没有证据|曾建议|不一定|并非不|未必|不排除|无法排除|不能排除|'
    r"\b(?:maybe|perhaps|whether|might|could|unclear|unknown if|probably|possibly|not sure|not always)\b")
_NEGATIVE = re.compile(
    r'不(?:再|会|能|应|可|允许|自动|进行|支持|要求|包含|提供|覆盖|需要|做|用|纳入|含|得|重试|要)|并无|无法恢复|'
    r'未(?:启用|开启|支持|实现|包含|提供|持久化)|不(?:落盘|持久化|写入|允许)|禁止|禁用|关闭|拒绝|无须|无需|从不|'
    r"\b(?:no|not|never|cannot|without|disabled|unsupported|forbidden|excluded|off)\b|n['’]t\b")
_RESTART = re.compile(r'重启|重新启动|退出进程|(?:进程|应用|程序|意外|强制)退出|强退|\b(?:restart\w*|relaunch\w*)\b')
_RECOVERY = re.compile(r'恢复|续跑|继续|接着|持久化|保留进度|\b(?:resum\w*|recover\w*|persist\w*)\b')
_RESTART_QUESTION = dict(proposal='是否要求重启后恢复原任务', current='重启后能否恢复原任务')
_RETRY = re.compile(r'重试|重发|再(?:次)?(?:写入|发送|保存|写一|执行)|重新(?:发送|写入|提交|发布)|补存|确认没有才.{0,16}发布|'
                    r'\b(?:retr(?:y|ied|ies|ying)|resend|resubmi\w*|try again)\b')
_PAUSE = re.compile(r'暂停|待确认|挂起|等待(?:用户|人工|确认)|先停|\b(?:pause\w*|hold|await confirmation)\b')
_NO_PAUSE = re.compile(r'(?:不(?:会|再)?|从不|\b(?:not|never)|n[\x27’]t)\s*(?:' + _PAUSE.pattern + ')')
_NO_LOSS = re.compile(r'不(?:会|再)?丢失(?:任务)?(?:状态|进度|数据)|\b(?:not|never) lose progress\b')
_ONLY_MEMORY = re.compile(r'(?:只|仅).{0,10}内存|\bonly (?:\w+ ){0,3}in memory\b|'
                          r'\b(?:in[ -])?memory[ -]only\b')
_NOT_ONLY_MEMORY = re.compile(r'(?:不(?:会|是)?|\bnot\s+)(?:' + _ONLY_MEMORY.pattern + ')')
_PERSISTENCE_SUBJECTS = (
    ('队列', r'队列|\bqueues?\b'), ('状态', r'状态|\bstates?\b'), ('进度', r'进度|\bprogress\b'),
    ('任务', r'任务|\btasks?\b'), ('数据', r'数据|\bdata\b'),
)
_CONDITIONS = (
    ('回执未知', r'(?:回执|确认|结果|响应|应答)(?:丢失|缺失|未知|不明|未返回|超时|没收到)|'
               r'(?:没(?:有)?|未|未能)收到.{0,8}(?:回执|确认|响应|应答)|查不清|无法确定时|'
               r'(?:ack(?:nowledg(?:e)?ment)?|receipt|response) (?:is )?(?:lost|missing|unknown)|'
               r'(?:missing|lost|no) (?:ack(?:nowledg(?:e)?ment)?|receipt|response)'),
    ('超时', r'超时|\b(?:timeout|timed? out|times out)\b'),
    ('未命中', r'未命中|无结果|不存在|找不到|确认没有|未找到|\b(?:no results?|not found|missing|miss)\b'),
    ('失败', r'失败|\b(?:fail(?:ure|s|ed)?|error)\b'),
    ('成功', r'成功|已收到|\b(?:success|succeeds?|successful)\b'),
    ('命中', r'命中|\bhit\b'),
    ('未登录', r'未登录|未认证|\bunauthenticated\b'),
    ('已登录', r'已登录|已认证|\bauthenticated\b'),
)
_CONTEXT = (
    ('Android', r'安卓|\bandroid\b'), ('Windows', r'视窗|\bwindows\b'),
    ('iOS', r'\bios\b'), ('Linux', r'\blinux\b'),
    ('上传', r'上传|\bupload\w*\b'), ('下载', r'下载|\bdownload\w*\b'),
    ('导入', r'导入|\bimport\w*\b'), ('导出', r'导出|\bexport\w*\b'),
)
_UNITS = {'ms': 1, 'millisecond': 1, 'milliseconds': 1, '毫秒': 1,
          's': 1000, 'second': 1000, 'seconds': 1000, '秒': 1000,
          'm': 60_000, 'min': 60_000, 'minute': 60_000, 'minutes': 60_000, '分钟': 60_000,
          'h': 3_600_000, 'hour': 3_600_000, 'hours': 3_600_000, '小时': 3_600_000}
_UNIT = '|'.join(u + (r'(?![A-Za-z])' if u.isascii() else '')
                 for u in sorted(_UNITS, key=len, reverse=True))
_DECIMAL = r'\d+(?:\.\d+)?'
_ASSIGN = re.compile(
    r'(?<![\w.-])([A-Za-z_][\w.-]{0,60})\s*=(?!=)\s*'
    rf'(-?{_DECIMAL}(?:\s*(?i:{_UNIT}))?|[A-Za-z_][\w.-]{{0,63}}|["\x27][^"\x27]{{1,60}}["\x27])'
    r'(?![\w.])')
_NUMBER = re.compile(rf'(?<![a-zA-Z0-9_.])({_DECIMAL})(?:\s*({_UNIT}|次))?', re.I)
_QUANTITY = re.compile(r'超时|timeout|重试|retr(?:y|ies)|\bttl\b|有效期|过期时间|并发')
_CALL = re.compile(r'\b((?:(?:GET|POST|PUT|DELETE|PATCH)\s+/[\w/{}.-]+|[A-Za-z_][\w.]*\(\)))', re.I)
_RETURN = re.compile(r'(返回|抛出|\breturns?\b|\braises?\b|\bthrows?\b)\s*'
                     r'([A-Za-z0-9_][\w.-]{0,50}|["\x27][^"\x27]{1,50}["\x27])', re.I)
_NEGATED_RETURN = re.compile(
    r'(?:不(?:会|能|应|再)?|未|并非|从不|不能|未曾|\b(?:not|never)|n[\x27’]t)\s*$', re.I)
_LIMIT = re.compile(
    r'(.{0,72}?(?:限制|上限|配额|大小|容量|默认值|\blimit|\bquota|\bcapacity|\bsize|\bdefault))'
    r'\s*(?:是|为|:|is )?\s*(\d+(?:\.\d+)?)\s*(条|个|页|次|行|字节|[KMGT]i?B)?', re.I)


def _number(value):
    value = value.strip()
    if value.lower() in ('true', 'false'):
        return value.lower()
    match = _NUMBER.fullmatch(value)
    if not match:
        return value
    unit = (match[2] or '').lower()
    # Input is bounded by the claim length. Keep every digit even for values
    # above Decimal's default precision, including the largest unit multiplier.
    with localcontext() as context:
        context.prec = len(match[1]) + 7
        n = Decimal(match[1]) * _UNITS.get(unit, 1)
        return format(n.normalize(), 'f') + (' ms' if unit in _UNITS else '')


def _mode(text, section):
    for fragment in (text, section.lower()):
        if _OBSERVED.search(fragment):
            return 'current'
        if _PROPOSAL.search(fragment):
            return 'proposal'
    return 'current'


def kind_of(claim):
    """Default for a whole statement. Sub-clauses may explicitly switch modality."""
    return _mode(claim['text'].lower(), claim.get('section', ''))


def _scope_terms(text):
    """Extract explicitly in/out features, keeping their names instead of a project dictionary."""
    included = r'(?:覆盖|包含|包括|纳入|支持|(?:\bwill )?\binclude[s]?\s+)'
    excluded = r'(?:暂?不(?:纳入|覆盖|包含|包括|含|支持)|排除|暂缓|沿用现有流程|\bexclude[s]?\s+)'
    no = re.search(excluded, text)
    match = no or re.search(included, text)
    if not match:
        return
    phrase = text[match.end():].strip(' .，。;；：:')
    if not phrase:
        phrase = text[:match.start()].strip(' ,，:。')
    phrase = re.sub(r'^(?:首版|第一版|本期|本次|暂|计划|应明确|v1 )', '', phrase)
    if len(phrase) > 50:
        return
    for item in re.split(r'及|与|和|、|，|/|\band\b', phrase):
        name = item.strip(' *"“”')
        if 2 <= len(name) <= 30 and not re.search(r'的时候|时的|重试|重启|恢复|已|默认|进行', name):
            yield '范围 · ' + name, '不纳入' if no else '纳入'


def _contexts(text):
    return [name for name, rx in _CONTEXT if re.search(rx, text)]


def _subject(text, domain):
    # Preserve an explicit service or object, even if it has no known vocabulary.
    before = _QUANTITY.split(text, 1)[0]
    before = _OBSERVED.sub('', before, count=1).strip()
    before = re.sub(r'^(?:默认|实现|请求的?|最多|最大|the\b|default\b)|(?:默认|的|最多|最大|请求的?)$', '', before)
    before = before.strip(' :,.')
    if before == 'cache':
        return '缓存'
    if before and not _NUMBER.search(before) and len(before) < 40:
        return before
    return domain


def _predicate(text):
    """Remove polarity only, leaving the subject, object and other qualifiers intact."""
    patterns = (
        (r'不允许|允许|禁止', '允许'), (r'不可以|不能|可以', '可以'),
        (r'不需要|需要', '需要'),
        (r'不会|会', '会'), (r'不写入|写入', '写入'),
        (r'并不支持|不支持|未支持|支持', '支持'),
        (r'未启用|未开启|启用|禁用|开启|关闭', '启用'),
        (r'\b(?:enabled|disabled)\b', 'enabled'),
        (r'\b(?:does not support|supports?|cannot support)\b', 'support'),
        (r'\b(?:does not include|includes?)\b', 'include'),
        (r"\b(?:can not|cannot|can|can't)\b", 'can'),
        (r'\b(is|are|will|do|does|has|have)(?: not)?\b', r'\1'),
    )
    for pattern, positive in patterns:
        neutral, hits = re.subn(pattern, positive, text)
        if hits == 1 and 4 <= len(neutral) <= 120:
            return '行为 · ' + neutral
    # Exact statements can also be compared, even when the verb is unfamiliar.
    if 8 <= len(text) <= 120 and not re.search(r'^(?:版本|head |commit |已核对)', text):
        return '相同陈述 · ' + text
    return ''


def _operation(text, when):
    """Keep explicit retry subjects distinct, including project-specific operation names."""
    if when not in ('超时', '失败', '成功'):
        return ''
    if when in text:
        prefix = text.split(when, 1)[0].strip(' ,:')
        prefix = re.sub(r'^(?:如果|若|当|当前|目前|每当|发生|出现|在)', '', prefix)
        prefix = re.sub(r'(?:第[一二三\d]+次|首次|明确|请求|操作|发生|出现|时)$', '', prefix)
        return prefix if len(prefix) <= 48 else ''
    match = re.fullmatch(r'(?:on |if |when )?(?:the )?([\w .-]{1,48}?) '
                         r'(?:times? out|timeouts?|fails?|failure|succeeds?)\b.*', text)
    return match[1] if match and match[1] not in ('request', 'on', 'if', 'when') else ''


def _recovery_span(text):
    """Find the nearest action to the restart condition, excluding unrelated negations."""
    pieces = re.split('[,，]', text)
    at = next(i for i, part in enumerate(pieces) if _RESTART.search(part))
    actions = [i for i, part in enumerate(pieces) if _RECOVERY.search(part)]
    action = min(actions, key=lambda i: (abs(i - at), i < at))
    return ','.join(pieces[min(at, action):max(at, action) + 1])


def _facts(raw, kind):
    clean = _LOCATION.sub(' ', raw).replace(chr(96), '').replace('**', '').strip(' *。，,；;！! .')
    text = unicodedata.normalize('NFKC', clean).lower()
    if not text or _HEDGE.search(text):
        return
    # A negative condition ("no results") does not negate the action. Consume
    # specific matches first so 未命中 cannot also count as 命中.
    action_text = text
    conditions = []
    for label, rx in _CONDITIONS:
        action_text, hits = re.subn(rx, ' ', action_text)
        if hits:
            conditions.append(label)
    when = conditions[0] if conditions else ''
    domain = ' '.join(_contexts(text))
    scope = ' · '.join(s for s in (domain, when) if s)
    qualifier = scope + ' · ' if scope else ''
    negative = bool(_NEGATIVE.search(action_text))
    yes_no = '否' if negative else '是'
    pairs = list(_ASSIGN.finditer(clean))
    if pairs:
        tail = clean[pairs[-1].end():]
        split_tail = re.match(r'\s*[，,]\s*(?:(?:并且|而且|但是|同时|且|但|并)\s*|(?:and|but)\s+)(.+)', tail, re.I)
        if split_tail:
            head_clean = clean[:pairs[-1].end()].strip(' *。，,；;！! .')
            head_text = unicodedata.normalize('NFKC', head_clean).lower()
            head_action = head_text
            head_conditions = []
            for label, rx in _CONDITIONS:
                head_action, hits = re.subn(rx, ' ', head_action)
                if hits:
                    head_conditions.append(label)
            head_domain = ' '.join(_contexts(head_text))
            head_scope = ' · '.join(s for s in (head_domain, head_conditions[0] if head_conditions else '') if s)
            head_qual = head_scope + ' · ' if head_scope else ''
            if not re.search(r'不是|并非|不得|不应|不要|不能|去掉|删除|\b(?:not|never|remove)\b', head_action):
                for m in pairs:
                    yield head_qual + m[1], _number(m[2])
            yield from _facts(split_tail[1], kind)
            return
        if re.search(r'不是|并非|不得|不应|不要|不能|去掉|删除|\b(?:not|never|remove)\b', action_text):
            return
        for m in pairs:
            yield qualifier + m[1], _number(m[2])
        return
    call, outcome = _CALL.search(clean), _RETURN.search(clean)
    names = re.findall(r'\x60([a-zA-Z_][\w.]{0,60})\x60', raw)
    if len(names) == 1 and not negative and not re.search('不并行|不串行|非并行|非串行', text):
        serial = bool(re.search(r'串行|逐个|逐张|逐条|顺序执行|\b(?:one at a time|sequentially|serially)\b', text))
        parallel = bool(re.search(r'并行|\b(?:in parallel|concurrently)\b', text))
        if serial != parallel:
            yield qualifier + names[0].rsplit('.', 1)[-1] + ' 的执行方式', '串行' if serial else '并行'
            return
    if (call or names) and outcome:
        action = '抛出' if re.match('抛出|throw|raise', outcome[1], re.I) else '返回'
        if (_RETURN.search(clean, outcome.end()) or ('成功' in conditions and '失败' in conditions)
                or _NEGATED_RETURN.search(clean[:outcome.start()])
                or (not conditions and re.search(r'\b(?:when|if|unless|provided|on)\b|如果|若|时', text))):
            return
        condition = '、'.join(conditions) + ' · ' if conditions else ''
        yield condition + (call[1] if call else names[0]) + ' 的结果', action + ' ' + outcome[2].rstrip('.')
        return
    if _RESTART.search(action_text) and _RECOVERY.search(action_text):
        recovery = _NO_LOSS.sub(' ', _recovery_span(action_text))
        yield _RESTART_QUESTION[kind], '否' if _NEGATIVE.search(recovery) else '是'
        return
    if (when and (_RETRY.search(text) or _PAUSE.search(text))
            and not re.search(r'次数|上限|最多|\d\s*次|maximum|attempts?\b|手动|可(?:以)?重试|'
                              r'允许重试|手工|放弃重试|manually|\bcan retry\b', text)):
        action, no_pause = _NO_PAUSE.subn(' ', action_text)
        pause, retry = bool(_PAUSE.search(action)), bool(_RETRY.search(text))
        if no_pause and not retry:
            return
        negative = bool(_NEGATIVE.search(action))
        if pause and ((retry and not negative and not re.search('暂停(?:自动)?重试', text))
                      or (not retry and negative)):
            return
        question = '是否再次处理' if when == '未命中' else '是否自动重试'
        operation = '' if domain else _operation(text, when)
        yield (operation + ' · ' if operation else '') + qualifier + question, '否' if negative or pause else '是'
        return
    subject = next((name for name, rx in _PERSISTENCE_SUBJECTS if re.search(rx, text)), '')
    if subject:
        storage = _NOT_ONLY_MEMORY.sub(' ', action_text)
        memory = _ONLY_MEMORY.search(storage)
        disk = re.search(r'写入磁盘|落盘|持久化|\bpersist\w*|(?:on|to) disk\b', storage)
        if memory or disk:
            yield qualifier + subject + '是否持久化', '否' if memory or _NEGATIVE.search(storage) else '是'
            return
    if _QUANTITY.search(text):
        nums = list(_NUMBER.finditer(text))
        if nums and not negative and not outcome:
            n = nums[0]
            value = _number(n[0])
            if len(nums) > 1 and (not value.endswith(' ms') or any(_number(m[0]) != value for m in nums[1:])):
                return
            if re.search(r'重试|retr(?:y|ies)', text) and n[2] in (None, '次'):
                prop = '重试次数'
            elif re.search(r'超时|timeout', text):
                prop = '超时时间'
            elif re.search(r'重试|retr(?:y|ies)', text) and value.endswith(' ms'):
                prop = '重试间隔'
            elif '并发' in text:
                prop = '并发上限'
            elif re.search(r'\bttl\b|有效期|过期时间', text):
                prop = 'TTL'
            else:
                return
            if prop in ('超时时间', '重试间隔', 'TTL') and not n[2] and re.match(r'\s*[a-z]', text[n.end():]):
                return  # e.g. "timeout for 3 hosts" gives a count, not a duration
            subject = _subject(text, domain)
            yield (subject + ' · ' if subject else '') + prop, value
            return
    limit = _LIMIT.fullmatch(text)
    if limit and not negative and not _NUMBER.search(limit[1]):
        unit = ' (' + limit[3] + ')' if limit[3] else ''
        yield limit[1].strip() + unit, _number(limit[2])
        return
    if kind == 'proposal':
        if '需要' in text and (key := _predicate(text)) and key.startswith('行为 · '):
            yield key, yes_no
            return
        yield from _scope_terms(text)
        return
    key = _predicate(text)
    if key:
        yield key, '一致' if key.startswith('相同陈述') else yes_no


def cited_fact(rule, original, suggestion):
    """Does the selected span cover the fact behind this particular rule?"""
    if original['id'] != suggestion['id']:
        return False
    quote = suggestion['quote']
    if original['quote'] in quote:
        return True
    if quote not in original['quote']:
        return False
    return any(question == rule['question'] for question, _ in _facts(quote, rule['kind']))


def topic(question, kind, positions, authors, method='rules'):
    """Derive the relation from source-backed positions, independent of input order."""
    answers = defaultdict(set)
    for p in positions:
        answers[p['by']].add(p['value'])
    if len(answers) < 2:
        return None
    if any(len(values) > 1 for values in answers.values()):
        status = 'review'
    else:
        status = 'consensus' if len(set.union(*answers.values())) == 1 else 'conflict'
    positions = sorted(positions, key=lambda p: (p['by'].casefold(), p['id'], p['value'], p['quote']))
    return dict(id=digest([question, kind, positions])[:16], question=question, kind=kind,
                method=method, status=status, positions=positions,
                absent=sorted(set(authors) - set(answers), key=str.casefold))


def _scope_overlap(groups, authors):
    # "Import" and "Import preview" can overlap, but are not interchangeable.
    features = {q.removeprefix('范围 · '): values for (kind, q), values in groups.items()
                if kind == 'proposal' and q.startswith('范围 · ')}
    for longer, values in sorted(features.items()):
        for n in range(len(longer) - 1, 1, -1):
            shorter = longer[:n]
            if shorter not in features:
                continue
            other = features[shorter]
            if not any(a['by'] != b['by'] and a['value'] != b['value'] for a in values for b in other):
                continue
            item = topic(f'范围 · {shorter} / {longer}', 'proposal', values + other, authors)
            yield dict(item, status='review', reason='partial_subject')
            break


def _partition_by_tags(positions, tag_sets, question, kind, authors):
    """When all positions share no common scope, emit sub-topics for scopes with >=2 authors."""
    known = [s for s in tag_sets if s]
    if not known or set.intersection(*known):
        return [(question, positions)]
    emitted, seen_keys = [], set()
    for tag in sorted(set.union(*known)):
        subset = [p for p, tags in zip(positions, tag_sets) if tag in tags]
        if len({p['by'] for p in subset}) < 2:
            continue
        key = tuple(sorted((p['id'], p['value'], p['quote']) for p in subset))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        emitted.append((f'{tag} · {question}', subset))
    return emitted


def discover(claims):
    authors = {c['by'] for c in claims}
    groups = defaultdict(list)
    budget = 1024
    for c in claims:
        if c.get('stale'):
            continue
        parts = re.split(r'(?<=[。！？；;])|(?<=[.!?])\s+(?=[A-Z])|'
                         r'[，,](?=无法判断|尚不清楚|不确定是否|查不清则|确认没有才|确认不存在才)', c['text'])
        context = c['section']
        for quote in parts:
            quote = quote.strip()
            if not quote:
                continue
            kind = _mode(quote.lower(), context)
            if _PROPOSAL.search(quote.lower()) or _OBSERVED.search(quote.lower()):
                context = '目标' if kind == 'proposal' else '现状'
            for n, (question, value) in enumerate(_facts(quote, kind), 1):
                budget -= 1
                if n > 16 or budget < 0:
                    raise ValueError('单句或报告包含过多比较项，请拆分')
                groups[kind, question].append(dict(by=c['by'], id=c['id'], value=value, quote=quote))
    by_id = {c['id']: c for c in claims}
    result = list(_scope_overlap(groups, authors))
    ambiguous = {p['id'] for t in result for p in t['positions']}
    for (kind, question), positions in sorted(groups.items()):
        candidates = [(question, positions)]
        # A generic timeout or constant in two different files need not refer to the same setting.
        # Partition by file/platform instead of dropping the whole group when a third report cites another scope.
        if (question in ('超时时间', '并发上限', '重试次数', '重试间隔', 'TTL') or question.startswith('行为 · ')
                or question.endswith(' 的执行方式')
                or re.fullmatch(r'[a-zA-Z_][\w.-]*', question)):
            scopes = [{e['path'] for e in by_id[p['id']]['evidence']} for p in positions]
            candidates = _partition_by_tags(positions, scopes, question, kind, authors)
        if question.endswith(' 的执行方式'):
            next_candidates = []
            for label, subset in candidates:
                qual_sets = [
                    {name for name in re.findall(r'\x60([a-zA-Z_][\w.]{0,60})\x60', p['quote']) if '.' in name}
                    for p in subset
                ]
                if len(set.union(*qual_sets) if qual_sets else set()) > 1:
                    next_candidates.extend(_partition_by_tags(subset, qual_sets, label, kind, authors))
                else:
                    next_candidates.append((label, subset))
            candidates = next_candidates
        if question == _RESTART_QUESTION[kind]:
            next_candidates = []
            for label, subset in candidates:
                platforms = [{s for s in _contexts(p['quote'].lower()) if s in ('Android', 'iOS', 'Windows', 'Linux')}
                             for p in subset]
                next_candidates.extend(_partition_by_tags(subset, platforms, label, kind, authors))
            candidates = next_candidates
        for label, subset in candidates:
            item = topic(label, kind, subset, authors)
            if (item and item['status'] == 'consensus' and question.startswith('范围 · ')
                    and all(p['id'] in ambiguous for p in subset)):
                continue
            if item:
                result.append(item)
    return result


def location_candidates(claims, decided):
    """Surface common cited lines without turning proximity into agreement.

    Only maximal groups with an actual shared line qualify. A pair of overlaps
    A–B and B–C does not justify a group A–B–C.
    """
    authors = {c['by'] for c in claims}
    covered = [{p['id'] for p in t['positions']} for t in decided]
    intervals = defaultdict(list)
    for c in claims:
        if c['stale']:
            continue
        for ref in c['evidence']:
            if ref['status'] in ('located', 'matched', 'unpinned'):
                intervals[c['kind'], ref['path']].append((ref['start'], ref['end'], c))
    candidates = []
    for (kind, path), ranges in sorted(intervals.items()):
        for start in sorted({a for a, _, _ in ranges}):
            active = [(end, c) for a, end, c in ranges if a <= start <= end]
            rows = {c['id']: c for _, c in active}
            if len({c['by'] for c in rows.values()}) < 2:
                continue
            end = min(b for b, _ in active)
            label = f'{path}:{start}' + (f'-{end}' if end != start else '')
            candidates.append((kind, label, rows))
    for kind, label, rows in sorted(candidates, key=lambda item: -len(item[2])):
        if any(rows.keys() <= ids for ids in covered):
            continue
        positions = [dict(by=c['by'], id=c['id'], value='待对照', quote=c['text']) for c in rows.values()]
        item = topic('同一处代码 · ' + label, kind, positions, authors, method='location')
        yield dict(item, status='review', reason='shared_location')
        covered.append(set(rows))
        if len(covered) >= len(decided) + 64:
            break
