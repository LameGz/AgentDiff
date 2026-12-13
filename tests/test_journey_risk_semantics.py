"""Regression calibrated by native Jev probes, with offline deterministic decisions."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_pipeline_fake import FakeRouter,_BlastJev,_cli_tpl,write_tpl,wait_done,read_events
from app.orchestrator import Runner

PROPOSAL=(Path(__file__).parent/'fixtures/journey-risk-question.txt').read_text(encoding='utf-8').strip()

def test_approval_question_uses_authorization_contract_instead_of_quality_review(tmp_path):
    class CalibratedJev(_BlastJev):
        def __init__(self):super().__init__(blast=0.2);self.questions=[]
        def noul(self,state,instructions):
            self.questions.append(instructions)
            # Observed native results: old0.70/0.71, precise authorization0.04/0.05.
            return 0.04 if PROPOSAL in instructions else 0.71
    base=str(tmp_path/'data');tpl=_cli_tpl()
    tpl['steps'][0]['task']='Implement a local DELETE HTTP endpoint for the new test app; write source and tests only.'
    tdir=write_tpl(tmp_path,'cli',tpl);router=FakeRouter(lambda *a:'done',cli_roles=('hermes-exec',))
    runner=Runner(base,router,tdir);jev=CalibratedJev();runner._jev_client=jev
    rid=runner.start('cli','Write the requested local CRUD application.')
    assert wait_done(base,rid)['status']=='completed'
    assert jev.questions and PROPOSAL in jev.questions[-1]
    gate=[e for e in read_events(base,rid) if e['type']=='step.risk_gate']
    assert gate[-1]['verdict']=='warn' and gate[-1]['needs_human']==0.04
