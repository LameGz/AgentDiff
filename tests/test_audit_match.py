"""Agreement is between distinct reports about the same condition, never a vote."""
from itertools import permutations

import pytest

from app import audit_match, audit_sources


def compare(*texts):
    claims = []
    for index, text in enumerate(texts):
        claims.extend(audit_sources.parse(text, f'agent{index}.md')['claims'])
    return audit_match.discover(claims)


@pytest.mark.parametrize('left,right', [
    ('回执丢失时，队列会自动重试。', '没有收到回执时，先暂停并等待人工确认。'),
    ('未收到确认时会自动重试。', 'If the acknowledgement is missing, do not retry automatically.'),
    ('请求超时后不会再次发送。', 'On timeout the request is retried automatically.'),
    ('第一次失败后会自动重试。', '明确失败时不会自动重试。'),
    ('首版包含离线导出。', '离线导出暂不纳入。'),
    ('App supports export to CSV.', 'App does not support export to CSV.'),
    ('默认启用离线索引。', '默认禁用离线索引。'),
    ('在进程退出后，可以继续同一批工作。', '不支持重启后恢复。'),
    ('重启后可恢复任务。', 'Restart recovery is not supported.'),
    ('支付请求的超时为 3000 毫秒。', '支付请求的超时为 4 秒。'),
    ('MAX_ITEMS = 10', 'MAX_ITEMS = 5'),
    ('缓存开关 CACHE_ENABLED=true', '缓存开关 CACHE_ENABLED=false'),
    ('retry_limit=3', 'retry_limit=1'),
    ('函数 find_order() 返回 None。', 'find_order() raises LookupError.'),
    ('GET /orders 返回 200。', 'GET /orders returns 404.'),
    ('当前会将队列写入磁盘。', '当前队列仅保存在内存中。'),
])
def test_distinct_wording_still_finds_a_conflict(left, right):
    items = compare(left, right)
    assert len(items) == 1
    assert items[0]['status'] == 'conflict'
    assert sorted(p['quote'] for p in items[0]['positions']) == sorted([left, right])


@pytest.mark.parametrize('left,right', [
    ('没收到回执时不能自动重试。', '回执未知时应暂停并提示用户。'),
    ('超时时间为 3 秒。', 'Timeout is 3000 ms.'),
    ('重试次数上限为 2 次。', '最多重试 2 次。'),
    ('TS_LIMIT = 4.5s', 'TS_LIMIT=4500ms'),
    ('批量写入支持中断。', '批量写入支持中断！'),
    ('应用退出后支持继续处理剩余任务。', '可以在重启后恢复。'),
    ('查询无结果时 find() 返回 null。', 'On no results find() returns null.'),
])
def test_agreement_is_visible_but_not_an_acceptance(left, right):
    items = compare(left, right)
    assert [i['status'] for i in items] == ['consensus']


@pytest.mark.parametrize('left,right', [
    ('当前超时后会自动重试。', '建议超时后禁止自动重试。'),
    ('回执丢失时自动重试吗？', '回执丢失时不自动重试。'),
    ('未收到回执时可能自动重试。', '回执未知时暂停。'),
    ('回执丢失时先暂停。', '确认失败时自动重试。'),
    ('回执丢失时先暂停。', '确认不存在才重试。'),
    ('超时后不会自动重试。', '请求失败时会自动重试。'),
    ('上传超时后自动重试。', '下载超时后禁止自动重试。'),
    ('Windows 超时后自动重试。', 'Android 超时后不自动重试。'),
    ('A_TIMEOUT=4s', 'B_TIMEOUT=5s'),
    ('GET /orders returns 200.', 'POST /orders returns 404.'),
    ('GET /items returns 200.', 'GET /tasks returns 404.'),
    ('GET /items returns 200 on success.', 'GET /items returns 404 if missing.'),
    ('未命中时 lookup() 返回 None。', '命中时 lookup() 返回 1。'),
    ('a.py:2 timeout is 4s.', 'b.py:2 timeout is 5s.'),
    ('重试次数为 2 次。', '超时时间为 2 秒。'),
    ('无法确认是否支持离线导出。', '当前支持离线导出。'),
    ('文档中曾建议启用缓存。', '默认禁用缓存。'),
    ('未收到回执时不要自动重试。', '没有提到这个分支。'),
    ('已收到回执时不会重试。', '未收到回执时会自动重试。'),
    ('到期时间为上午 10:00。', '默认缓存 10 分钟。'),
])
def test_do_not_infer_opposition_from_unrelated_or_unanswered_cases(left, right):
    assert compare(left, right) == []


def test_independent_votes_never_outweigh_a_minority():
    texts = ['超时后自动重试。', '超时后不再重试。', '超时后自动重试。', '本次只检查日志。']
    result, = compare(*texts)
    assert result['status'] == 'conflict'
    assert len(result['positions']) == 3
    assert result['absent'] == ['agent3']


def test_badges_and_language_order_do_not_change_results():
    reports = [audit_sources.parse(line, name + '.md') for name, line in [
        ('A', '## 目标\n- 首版应支持重新启动后继续执行。'),
        ('B', '## 交付边界\n- 不要求跨重启持久化任务状态。'),
        ('C', '## 本期计划\n- 应用退出后恢复同一批工作。')]]
    outcomes = [audit_match.discover([r['claims'][0] for r in seq]) for seq in permutations(reports)]
    assert all(result == outcomes[0] for result in outcomes)
    group, = outcomes[0]
    assert group['status'] == 'conflict' and group['kind'] == 'proposal'
    assert '要求' in group['question']
    assert len(group['positions']) == 3


def test_same_person_cannot_corroborate_themselves_or_mask_internal_conflict():
    assert not compare('超时后自动重试。\n超时后自动重试。')
    item, = compare('超时后自动重试。\n超时后不再重试。', '超时后自动重试。')
    assert item['status'] == 'review'


def test_stale_claims_never_support_current_consensus():
    rows = [audit_sources.parse('X_LIMIT=1', f'{n}.md')['claims'][0] for n in range(2)]
    rows[0]['stale'] = True
    assert not audit_match.discover(rows)


def test_scope_carries_across_a_paragraph_and_unqualified_recovery_is_comparable():
    groups = compare(
        '首版面向 Windows 和 Android，应用退出后支持恢复同一批数据。导入及格式转换暂不纳入。',
        '第一版不要求跨重启持久化任务状态。首版包含导入预览。',
        '建议首版先交付核心能力。退出进程后可以继续同一批。导入沿用现有流程。')
    by_kind = {g['status']: g for g in groups}
    assert not by_kind['conflict']['absent']
    assert by_kind['review']['reason'] == 'partial_subject'
    assert '导入预览' in by_kind['review']['question']
    assert all(g['kind'] == 'proposal' for g in groups)


def test_a_needed_interface_is_not_a_description_of_the_current_code():
    assert not compare('缺少跨成员交付物，甲向乙提供可持久化的任务标识。',
                       '当前任务只在内存中，未持久化。')
    assert not compare('超时和失败都返回 0。', '超时时间是 5 秒。')
    assert not compare('上传请求超时为 3 秒。', '下载请求超时为 5 秒。')
    assert not compare('订单超时为 3 秒。', '支付超时为 5 秒。')


def test_condition_same_named_function_compares_reported_results():
    tick = chr(96)
    result, = compare(f'{tick}publish{tick} 将超时和失败都返回 0。',
                      f'{tick}publish{tick} 超时和失败均返回 0。')
    assert result['status'] == 'consensus'
    assert 'publish' in result['question'] and '超时时间' not in result['question']


def test_proof_plus_unresolved_question_is_not_wholly_discarded():
    tick = chr(96)
    result, = compare(f'{tick}publish{tick} 超时返回 0，无法判断是否已发布。',
                      f'{tick}publish{tick} 超时返回 0。')
    assert result['status'] == 'consensus'
    assert not compare(f'{tick}publish{tick} 是否超时返回 0？',
                       f'{tick}publish{tick} 超时返回 0。')


def test_scope_overlap_does_not_simultaneously_report_agreement_on_same_disputed_phrase():
    reports = ['首版覆盖导出预览。', '导出暂不纳入。', '首版不包含导出。']
    result, = compare(*reports)
    assert result['status'] == 'review'


def test_discretionary_retry_is_not_automatic():
    assert not compare('失败时可手动重试。', '失败时禁止自动重试。')
    assert not compare('超时后可以重试。', '超时后不会自动重试。')


@pytest.mark.parametrize('a,b,relation', [
    ('默认超时为3秒。', '超时为3000毫秒。', 'consensus'),
    ('超时为0.5秒。', '超时时间为2秒。', 'conflict'),
    ('页面允许访客下载收据。', '页面禁止访客下载收据。', 'conflict'),
    ('离线模式可以编辑草稿。', '离线模式不能编辑草稿。', 'conflict'),
    ('用户会收到发票副本。', '用户不会收到发票副本。', 'conflict'),
    ('Guests can download receipts.', 'Guests cannot download receipts.', 'conflict'),
    ('The cache is persistent.', 'The cache is not persistent.', 'conflict'),
    ('Tier A includes free parking.', 'Tier A does not include free parking.', 'conflict'),
    ('Uploads default to private.', 'Uploads default to private.', 'consensus'),
    ('首次启动不写入数据库。', '首次启动写入数据库。', 'conflict'),
    ('MAX_COUNT=5', 'MAX_COUNT=5.0', 'consensus'),
    ('FLAG=True', 'FLAG=true', 'consensus'),
])
def test_general_predicate_and_scalar_comparisons(a, b, relation):
    result, = compare(a, b)
    assert result['status'] == relation


@pytest.mark.parametrize('a,b', [
    ('首次启动不写入数据库。', '再次启动写入数据库。'),
    ('升级时关闭缓存。', '升级完成后开启缓存。'),
    ('超时后禁止重试。', '超时时间为10秒。'),
    ('这可能是5秒超时。', '超时为3秒。'),
    ('首次启动不写入数据库。', '首次启动不会修改索引。'),
    ('建议允许访客下载收据。', '当前禁止访客下载收据。'),
    ('GET /cart returns 200 when signed in.', 'GET /cart returns 302 when signed out.'),
    ('The parser is not always strict.', 'The parser is always strict.'),
    ('a.py:2 LIMIT=5', 'b.py:2 LIMIT=10'),
    ('结果不明时不要重试。', '结果不明时可以手动重试。'),
    ('数据不持久化。', '数据不会持久化。'),
])
def test_no_false_disputes_for_distinct_conditions(a, b):
    assert all(g['status'] != 'conflict' for g in compare(a, b))


def test_when_a_paragraph_covers_both_a_miss_and_an_inconclusive_lookup():
    groups = compare(
        '确认未找到才重试；查不清则挂起。',
        '查不到结果时不作推断。确认不存在才补存。',
        '找到则跳过，确认没有才重新发布，查不清则暂停。')
    assert len(groups) == 2
    unknown = next(t for t in groups if '回执未知' in t['question'])
    assert unknown['absent'] == ['agent1'] and unknown['status'] == 'consensus'
    missing = next(t for t in groups if '未命中' in t['question'])
    assert not missing['absent'] and missing['status'] == 'consensus'


def test_multi_condition_endpoint_never_flattens_branches():
    assert not compare('GET /cart returns 200 on success and 429 on failure.',
                       'GET /cart returns 429 on failure and 200 on success.')
    assert not compare('回执未知时不会暂停。', '回执未知时会自动重试。')


def test_rule_budget_does_not_explode_on_repeated_assignments():
    many = ' '.join(f'ENTRY_{i}=1' for i in range(125))
    with pytest.raises(ValueError):
        compare(many, many)


def test_named_producer_and_parallelism_for_distinct_words():
    tick = chr(96)
    group, = compare(f'{tick}queue.flush{tick} 串行处理。', f'{tick}flush{tick} 逐个执行。',
                     f'{tick}flush{tick} runs in parallel.')
    assert group['status'] == 'conflict'
    assert len({p['value'] for p in group['positions']}) == 2
    assert 'flush' in group['question']
    assert not compare(f'{tick}read{tick} 逐条处理。', f'{tick}write{tick} 并行处理。')
    assert not compare(f'{tick}db.flush{tick} 逐条处理。', f'{tick}log.flush{tick} 并行处理。')


@pytest.mark.parametrize('left,right', [
    ('没收到回执时不要重试。', '回执未知时自动重试。'),
    ('回执未知时暂停自动重试。', '回执未知时自动重试。'),
    ('支付失败后会重试。', '支付失败后不会重试。'),
    ('账户登录失败时会重试。', '如果账户登录失败则不重试。'),
    ('重启后并无恢复选项。', '重启后允许恢复。'),
    ('GET /items 已登录返回 401。', 'GET /items 已登录返回 200。'),
    ('GET /items 未登录返回 401。', 'GET /items 未登录返回 403。'),
    ('GET /items returns 401 if unauthenticated.', 'GET /items returns 403 if unauthenticated.'),
    ('GET /jobs 默认限制是 3。', 'GET /jobs 默认限制是 5。'),
    ('分页大小为 25 条。', '分页大小为 50 条。'),
    ('租户配额为 10 GB。', '租户配额为 15 GB。'),
    ('GET /items default limit is 30.', 'GET /items default limit is 40.'),
    ('用户登录不需要验证码。', '用户登录需要验证码。'),
    ('回执未知时不应该重试。', '回执未知时应该重试。'),
])
def test_explicit_polarity_operations_and_limits(left, right):
    result, = compare(left, right)
    assert result['status'] == 'conflict'


@pytest.mark.parametrize('left,right', [
    ('账户登录失败后不会重试。', '订单支付失败后会重试。'),
    ('统计超时后会重试。', '备份超时后不会重试。'),
    ('GET /items 未登录返回 401。', 'GET /items 已登录返回 200。'),
    ('GET /items returns 401 if unauthenticated.', 'GET /items returns 200 if authenticated.'),
    ('GET /items 返回 200。', 'GET /items 不会返回 200。'),
    ('GET /items returns 200.', 'GET /items does not return 200.'),
    ('重启后无法排除恢复错误。', '可以重启后恢复。'),
    ('失败时不会触发自动重试。', '失败时不会放弃重试。'),
    ('LIMIT=4', 'LIMIT=5 时可能发生异常。'),
    ('LIMIT=4', '配置不是 LIMIT=4。'),
    ('GET /items 默认限制是 3。', 'POST /items 默认限制是 5。'),
    ('租户配额为 10 MB。', '租户配额为 10 GB。'),
    ('默认超时 2 秒。', '建议默认超时应为 20 秒。'),
    ('登录失败时不重试。', '登录失败时允许手工重试。'),
])
def test_do_not_guess_from_unrelated_operations_negated_values_or_different_units(left, right):
    assert not compare(left, right)


def test_negative_on_another_action_does_not_negate_recovery():
    result, = compare('应用重启后会恢复处理，不会重复输出。', '可以在重启后恢复。')
    assert result['status'] == 'consensus'
    result, = compare('第一版不需要导入图片，要求进程退出后继续同一批。', '第一版重启后恢复。')
    assert result['status'] == 'consensus'


@pytest.mark.parametrize('left,right', [
    ('未命中时自动重试', 'When search returns no results, retry automatically'),
    ('未命中时自动重试', 'If not found, retry automatically.'),
    ('回执丢失时自动重试', 'If there is no receipt, retry automatically.'),
    ('回执丢失时不会暂停，而是直接重试', '回执未知时自动重试'),
    ('回执丢失时，不暂停，直接重试', '回执未知时自动重试'),
    ('重启后不会丢失进度，能够自动恢复', '可以在重启后恢复'),
    ('队列不会只保存在内存中，会写入磁盘', '队列已持久化'),
])
def test_negated_condition_or_different_action_is_not_a_negative_answer(left, right):
    item, = compare(left, right)
    assert item['status'] == 'consensus'
    assert [p['value'] for p in item['positions']] == ['是', '是']


def test_real_negation_kept_and_negated_pause_alone_not_enough():
    assert not compare('回执丢失时不暂停', '回执未知时自动重试')
    for left, right in [
        ('未命中时自动重试', 'If not found, do not retry automatically.'),
        ('回执未知时不会暂停，也不会重试', '回执未知时自动重试'),
        ('重启后不会丢失进度，但不会恢复', '重启后可以恢复'),
        ('队列不会只保存在内存中，也不会写入磁盘', '队列已持久化'),
    ]:
        item, = compare(left, right)
        assert item['status'] == 'conflict'


@pytest.mark.parametrize('left,right,value', [
    ('TIMEOUT=3m', 'TIMEOUT=180s', '180000 ms'),
    ('TIMEOUT=3 minutes', 'TIMEOUT=180 秒', '180000 ms'),
    ('TIMEOUT=1h', 'TIMEOUT=60 min', '3600000 ms'),
    ('默认超时 3 秒（3000ms）', 'Timeout is 3s', '3000 ms'),
    ('缓存过期时间 5 分钟', 'Cache TTL is 300 seconds', '300000 ms'),
    ('缓存有效期 5 分钟', 'Cache TTL is 300 seconds', '300000 ms'),
])
def test_equivalent_durations_across_units_and_languages(left, right, value):
    item, = compare(left, right)
    assert item['status'] == 'consensus'
    assert {p['value'] for p in item['positions']} == {value}


def test_unit_boundaries_and_disagreeing_parenthetical_values():
    for text in ('timeout for 3 hosts', 'timeout for 3 servers', 'timeout for 3 minutesExtra'):
        match = audit_match._NUMBER.search(text)
        assert match[2] is None
        assert not list(audit_match._facts(text, 'current'))
    assert not compare('默认超时 3 秒（5000ms）', 'Timeout is 3s')
    assert not compare('默认超时 3 秒（3 次）', 'Timeout is 3s')
    assert not list(audit_match._facts('timeout 30000000000000000000000000001ms '
                                       '(30000000000000000000000000002ms)', 'current'))
    item, = compare('缓存过期时间 5 分钟', 'Cache TTL is 30 seconds')
    assert item['status'] == 'conflict'


@pytest.mark.parametrize('text', [
    '当前实现需要 5 秒超时', '目前需要 5 秒超时', '现状需要 5 秒超时',
    'Currently the timeout must be 5 seconds.', 'Observed timeout should be 5 seconds.',
])
def test_explicit_observations_stay_current(text):
    item, = compare(text, '当前超时为 3 秒')
    assert item['kind'] == 'current'
    assert item['status'] == 'conflict'


@pytest.mark.parametrize('cn,en', [
    ('上传队列', 'upload queue'), ('状态', 'state'), ('进度', 'progress'), ('任务', 'task'), ('数据', 'data'),
])
def test_bilingual_persistence_subjects(cn, en):
    item, = compare(f'{cn}会写入磁盘', f'The {en} is only kept in memory')
    assert item['status'] == 'conflict'
    assert not compare(f'{cn}会写入磁盘', f'The download {en} is only kept in memory')


def test_third_report_on_another_file_or_platform_never_erases_existing_conflict():
    groups = compare('MAX_JOBS=4 a.py:1', 'MAX_JOBS=7 a.py:1', 'MAX_JOBS=9 b.py:1')
    assert len(groups) == 1
    assert groups[0]['status'] == 'conflict'
    assert 'a.py' in groups[0]['question'] and 'MAX_JOBS' in groups[0]['question']
    assert groups[0]['absent'] == ['agent2']

    restart = compare('Android 重启后可恢复任务', 'Android 不支持重启后恢复', 'Windows 重启后可恢复任务')
    assert len(restart) == 1
    assert restart[0]['status'] == 'conflict'
    assert 'Android' in restart[0]['question']
    assert restart[0]['absent'] == ['agent2']


def test_retry_interval_and_compound_assignment_sentences():
    interval, = compare('重试间隔 3 秒', 'retry backoff is 5s')
    assert interval['status'] == 'conflict'
    assert interval['question'] == '重试间隔'
    assert not compare('重试间隔 3 秒', '缓存 TTL 为 3 秒')

    compound = compare('MAX_JOBS=4，并且超时会自动重试', 'MAX_JOBS=7', '超时后不会自动重试')
    by_q = {item['question']: item for item in compound}
    assert by_q['MAX_JOBS']['status'] == 'conflict'
    assert by_q['超时 · 是否自动重试']['status'] == 'conflict'
