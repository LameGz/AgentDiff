import json
from app.jev import JevClient


def test_native_decision_tokens_are_observable_without_credentials(monkeypatch):
    class Response:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def read(self):return json.dumps({'answers':{},'usage':{'input_tokens':12,'output_tokens':4}}).encode()
    monkeypatch.setattr('urllib.request.urlopen',lambda *a,**k:Response())
    rows=[]
    client=JevClient();client.api_key='private';client.on_event=rows.append
    client.ask({}, {})
    assert rows[0]['type']=='model.call' and rows[0]['usage']['prompt_tokens']==12
    assert rows[0]['cost_unknown'] is True and 'private' not in str(rows)


def test_score_wire_uses_ordered_criteria_per_official_schema(monkeypatch):
    calls=[]
    class Response:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def read(self):return b'{"answers":{"q":{"score":1}}}'
    def opened(req,**kw):calls.append(json.loads(req.data));return Response()
    monkeypatch.setattr('urllib.request.urlopen',opened)
    client=JevClient();client.api_key='private'
    client.score({},'fit',{'0':'bad','1':'good'})
    assert calls[0]['questions']['q']['criteria']==['bad','good']


# ── T3(2026-10-20): 失败调用事实与 meter 对账 ──────────────────────


def test_failed_jev_request_still_records_call_fact_and_fails_open(monkeypatch):
    """先导缺口: 失败/超时的 Jev 请求完全无事件(20 次 HTTP 只有 14 次进事件)。
    修复后失败也要有带 call_id 的事实, 且 fail-open 语义不变。"""
    def boom(*a, **k):
        raise TimeoutError('upstream timeout')
    monkeypatch.setattr('urllib.request.urlopen', boom)
    rows = []
    client = JevClient()
    client.api_key = 'private'
    client.on_event = rows.append
    assert client.choose_full({}, 'pick', {'a': 'x', 'b': 'y'}) is None
    assert client.score({}, 'fit', {'0': 'bad', '1': 'good'}) is None
    facts = [r for r in rows if r['type'] == 'model.call']
    assert len(facts) == 2, '两次失败请求各留一条调用事实'
    for fact in facts:
        assert fact['call_id'] and fact['outcome'] == 'error'
        assert fact['usage_missing'] is True and fact['cost_unknown'] is True
        assert fact['usage_source'] == 'jev'
        assert fact['error_class'] == 'TimeoutError'


def test_meter_reconciliation_request_count_matches_events(monkeypatch):
    """对账: 真实 HTTP 请求数 == model.call 事件数; Choice/Score/风险 q 全走
    同一计量出口, 每条事实带独立 call_id, 无串号。"""
    requests = []

    class Response:
        def __init__(self, payload):
            self._payload = payload
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def read(self):
            return json.dumps(self._payload).encode()

    def opened(req, **kw):
        requests.append(req)
        return Response({'answers': {'route': {'choice': 'a', 'probabilities': {'a': 0.9}},
                                     'q': {'score': 0.5}},
                         'usage': {'input_tokens': 3, 'output_tokens': 1}})

    monkeypatch.setattr('urllib.request.urlopen', opened)
    rows = []
    client = JevClient()
    client.api_key = 'private'
    client.on_event = rows.append
    client.choose_full({}, 'pick', {'a': 'x', 'b': 'y'})
    client.score({}, 'fit', {'0': 'bad', '1': 'good'})
    client.noul({}, 'risky?')
    facts = [r for r in rows if r['type'] == 'model.call']
    assert len(requests) == len(facts) == 3, '一次请求一条事实, 不多不少'
    call_ids = [f['call_id'] for f in facts]
    assert len(set(call_ids)) == 3 and all(call_ids), '每次请求独立 call_id'
    assert all(f['usage_source'] == 'jev' and f['outcome'] == 'ok' for f in facts)
    assert all(f['usage']['prompt_tokens'] == 3 for f in facts)
