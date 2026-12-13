from benchmarks.meter import normalize_api, normalize_cli, summarize


def test_api_reasoning_is_already_in_completion_and_cache_in_prompt():
    usage={'prompt_tokens':100,'completion_tokens':20,
           'prompt_tokens_details':{'cached_tokens':70},
           'completion_tokens_details':{'reasoning_tokens':15}}
    assert normalize_api(usage)=={'input':100,'output':20,'total':120,'cache_read':70,'reasoning_detail':15}


def test_native_cli_separates_cache_and_reasoning_counts():
    tokens={'input':331,'output':69,'reasoning':91,'cache':{'read':7360,'write':0},'total':7851}
    assert normalize_cli(tokens)=={'input':7691,'output':160,'total':7851,'cache_read':7360,'reasoning_detail':91}


def test_missing_or_failed_request_is_not_silently_zero_usage():
    result=summarize([{'channel':'jev','usage':None,'status':500}])
    assert result['calls']==result['jev_calls']==result['usage_missing']==1
    assert result['total']==0
    assert summarize([{'channel':'cli','usage':None}])['usage_missing']==1


def test_revision_requires_its_actual_prior_workspace():
    import pytest
    from benchmarks.run import validate_selection
    with pytest.raises(ValueError,match='requires warehouse'):
        validate_selection(['revision'])
    validate_selection(['warehouse','revision'])


def test_passed_artifact_with_failed_run_is_recovery_not_incremental():
    from benchmarks.run import baseline_kind
    previous={'status':'failed','smoke_integrity':True,'grade':{'passed':18,'total':18},'project_status':'failed'}
    assert baseline_kind(previous)=='recovery_after_failed_baseline'
    previous.update(status='completed',project_status='accepted')
    assert baseline_kind(previous)=='incremental'


def test_jev_capture_keeps_actual_probabilities_without_authorization(monkeypatch,tmp_path):
    import json
    import urllib.request
    from benchmarks.meter import ApiMeter
    answer={'route':{'choice':'cheap','confidence':.6,'probabilities':{'cheap':.6,'strong':.4}}}
    class Response:
        status=200
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self):return json.dumps({'answers':answer,'usage':{'input_tokens':10,'output_tokens':5}}).encode()
    monkeypatch.setattr(urllib.request,'urlopen',lambda *a,**kw:Response())
    url='https://jev.example/systemone';path=tmp_path/'api.jsonl'
    ApiMeter(path,{(url,'frozen-free')}).install()
    request=urllib.request.Request(url,data=json.dumps({'model':'frozen-free','state':{'task':'bounded'},'questions':{'route':{}}}).encode(),headers={'Authorization':'Bearer synthetic-private'})
    with urllib.request.urlopen(request) as response:response.read()
    captured=path.read_text()
    assert 'synthetic-private' not in captured
    row=json.loads(captured)
    assert row['answers']==answer
    assert row['state']=={'task':'bounded'}


def test_worker_reads_router_utf8_bytes_under_a_non_utf8_console_locale():
    import io
    from benchmarks.worker import read_prompt
    text='项目：中文、引号与✅'
    stream=io.TextIOWrapper(io.BytesIO(text.encode('utf-8')),encoding='cp1252',errors='surrogateescape')
    assert read_prompt(stream)==text
