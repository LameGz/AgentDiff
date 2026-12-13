import json

from app.model_capabilities import profile_for, model_brief
from app.router import Provider


def test_saved_flat_knowledge_reaches_real_routing_brief(tmp_path):
    (tmp_path/'models.json').write_text(json.dumps({'custom':{'strengths':['legal-drafts'], 'desc':'checked local writing'}}))
    p=Provider('channel','','','custom')
    brief=model_brief(p,str(tmp_path))
    assert 'legal-drafts' in brief and 'checked local writing' in brief
    assert 'unknown' in brief.lower() and '$0' not in brief


def test_legacy_wrapper_and_explicit_data_directory(tmp_path,monkeypatch):
    (tmp_path/'models.json').write_text(json.dumps({'models':{'custom':{'strengths':['research'],'summary':'legacy'}}}))
    monkeypatch.setenv('AGENT_TREE_DATA',str(tmp_path/'wrong'))
    assert 'legacy' in model_brief(Provider('c','','','custom'),str(tmp_path))


def test_exact_version_and_channel_prefix_do_not_invent_modalities():
    assert profile_for('bigmodel/glm-5.3')['input_modalities']==['text']
    assert 'video' in profile_for('glm-5.3-flash')['input_modalities']
    assert profile_for('glm-5.3-mystery')=={}
    assert profile_for('unverified-vendor/glm-5.3')=={}
    assert profile_for('deepseek-flash')['input_modalities']==['text','image']


def test_task_relevant_brief_has_evidence_and_channel_price():
    p=Provider('api','','','glm-5.3-flash',price_in=.1,price_out=.5)
    brief=model_brief(p,task={'skills':['frontend']})
    assert 'frontend' in brief and '2026-10-19' in brief and 'USD' in brief
    assert 'api_key' not in brief


def test_corrupt_or_untyped_overlay_falls_back_without_crashing(tmp_path):
    for value in ('{', '[]', '{"glm-5.3":null}', '{"glm-5.3":{"strengths":"not-list"}}'):
        (tmp_path/'models.json').write_text(value)
        assert 'glm-5.3' in model_brief(Provider('p','','','glm-5.3'),str(tmp_path))


def test_fuzzy_model_catalog_never_sets_unverified_channel_prices():
    from app.router import match_model
    row=match_model('glm-5.3-flash')
    assert row['price_in']==0 and row['price_out']==0
    assert 'frontend' in row['strengths']
