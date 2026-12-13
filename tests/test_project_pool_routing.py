import json
from types import SimpleNamespace

import pytest

from app.project_routing import select_provider
from app.router import Provider


def pool(n=8):
    return [Provider(f'p{i}','','',f'custom-{i}',kind='cli',cmd='local',tier='mid',price_in=i+1,price_out=i+1) for i in range(n)]


class Decision:
    def __init__(self,chosen='p6',confidence=.95):
        self.chosen,self.confidence,self.seen=chosen,confidence,None
    def available(self):return True
    def choose_full(self,state,instructions,criteria):
        self.seen=(state,criteria)
        return SimpleNamespace(choice=self.chosen,confidence=self.confidence,margin=.8,probabilities={self.chosen:.9})
    def batch(self,state,questions):return {}


def test_all_eight_models_reach_jev_and_choice_can_be_seventh(tmp_path):
    jev=Decision()
    p,e=select_provider(pool(),{'task':'implement search'},'project','worker',str(tmp_path),jev)
    assert p.name=='p6' and e['by']=='jev'
    assert len(jev.seen[1])==8 and e['decision']['probabilities']['p6']==.9


def test_flat_local_profile_in_actual_jev_candidates(tmp_path):
    (tmp_path/'models.json').write_text(json.dumps({'custom-6':{'strengths':['frontend-specialist'],'desc':'local validated sample'}}))
    jev=Decision()
    select_provider(pool(),{'task':'frontend'},'project','worker',str(tmp_path),jev)
    assert 'frontend-specialist' in jev.seen[1]['p6']


def test_low_confidence_is_retained_and_fallback_order_is_stable(tmp_path):
    for providers in (pool(),list(reversed(pool()))):
        p,e=select_provider(providers,{'task':'write'},'','worker',str(tmp_path),Decision(confidence=.2))
        assert p.name=='p0' and e['by']=='policy-fallback'
        assert e['decision']['confidence']==.2 and e['reason']=='uncertain'


def test_unknown_price_is_not_free_and_account_denial_excludes(tmp_path):
    providers=pool(3); providers[0].price_in=providers[0].price_out=0
    (tmp_path/'routing.json').write_text(json.dumps({'channels':{'p1':{'availability':'unavailable'}}}))
    p,e=select_provider(providers,{'task':'write'},'','worker',str(tmp_path),None)
    assert p.name=='p2' and e['excluded']['p1']=='unavailable'
    assert e['candidates']['p0']['estimated_cost_usd'] is None


def test_free_requires_explicit_channel_evidence_and_budget_excludes_unknown(tmp_path):
    providers=pool(2); providers[0].price_in=providers[0].price_out=0
    (tmp_path/'routing.json').write_text(json.dumps({'policy':{'budget_usd':.01},'channels':{'p0':{'free':True,'price_source':'supplier quota verified'}}}))
    p,e=select_provider(providers,{'task':'write'},'','worker',str(tmp_path),None)
    assert p.name=='p0' and e['candidates']['p0']['estimated_cost_usd']==0


def test_role_modality_context_filters_are_hard_and_never_jev_overridden(tmp_path):
    providers=pool(2)+[Provider('api','url','key','glm-5.3',tier='heavy')]
    jev=Decision(chosen='api')
    with pytest.raises(RuntimeError,match='eligible'):
        select_provider(providers,{'task':'video','required_modalities':['video']},'','worker',str(tmp_path),jev)
    assert jev.seen is None
    (tmp_path/'routing.json').write_text(json.dumps({'channels':{'p1':{'input_modalities':['text','video'],'context_tokens':100000}}}))
    p,_=select_provider(providers,{'task':'video','required_modalities':['video'],'context_tokens':50000},'','worker',str(tmp_path),jev)
    assert p.name=='p1'


def test_jev_failure_does_not_block_and_excluded_worker_cannot_return(tmp_path):
    class Broken(Decision):
        def choose_full(self,*a):raise TimeoutError()
    p,e=select_provider(pool(3),{'task':'write'},'','worker',str(tmp_path),Broken(),excluded={'p0'})
    assert p.name=='p1' and e['reason']=='unavailable'


def test_scores_allow_cheaper_adequate_model_without_claiming_global_optimum(tmp_path):
    class Scored(Decision):
        def batch(self,state,questions):
            assert all(isinstance(q.get('criteria'),list) for q in questions.values() if q['type']=='score')
            return {**{f'fit_{i}':{'score':3,'confidence':.95} for i in range(8)},'difficulty':{'choice':'mid','confidence':.9},'needs_review':{'noul':.8}}
    p,e=select_provider(pool(),{'task':'write'},'','worker',str(tmp_path),Scored())
    assert p.name=='p0' and e['by']=='jev-fit-cost'
    assert e['needs_review']==.8 and e['decision']['choice']=='p6'


def test_adequate_or_strong_mass_is_useful_despite_split_level_confidence(tmp_path):
    class Scored(Decision):
        def batch(self,state,questions):
            return {'fit_0':{'score':1.0,'confidence':.9,'probabilities':{'0':0,'1':1,'2':0,'3':0}},
                    'fit_1':{'score':2.4,'confidence':.3,'probabilities':{'0':.05,'1':.05,'2':.35,'3':.55}}}
    p,e=select_provider(pool(2),{'task':'write'},'','worker',str(tmp_path),Scored(chosen='p0',confidence=.3))
    assert p.name=='p1' and e['by']=='jev-fit-cost'


def test_long_registered_provider_names_are_not_silently_truncated(tmp_path):
    providers=pool(2);providers[1].name='provider-'+'x'*125
    p,e=select_provider(providers,{'task':'write'},'','worker',str(tmp_path),Decision(chosen=providers[1].name))
    assert p.name==providers[1].name and e['by']=='jev'


def test_native_context_window_does_not_prove_executor_context_limit(tmp_path):
    p=Provider('cli','','','glm-5.3',kind='cli',cmd='local')
    with pytest.raises(RuntimeError,match='eligible'):
        select_provider([p],{'task':'long document','context_tokens':200000},'','worker',str(tmp_path),None)
