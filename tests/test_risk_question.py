"""Regression: the needs_human Noul question must be the caller-verified
authorization question (tests/fixtures/journey-risk-question.txt), optionally
prefixed by risk_scope — never the old vague "should someone look" wording.
Also pin the unchanged deterministic guard thresholds (blast 1.5 / noul 0.7).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pipeline_fake import FakeRouter, _BlastJev, _cli_tpl, write_tpl, wait_done, read_events
from app.orchestrator import Runner

PROPOSAL = (Path(__file__).parent / 'fixtures/journey-risk-question.txt').read_text(encoding='utf-8').strip()


def test_needs_human_question_is_exact_authorization_wording(tmp_path):
    class RecordingJev(_BlastJev):
        def __init__(self):
            super().__init__(blast=0.2)
            self.questions = []

        def noul(self, state, instructions):
            self.questions.append(instructions)
            return 0.04 if PROPOSAL in instructions else 0.71

    base = str(tmp_path / 'data')
    tpl = _cli_tpl()
    tpl['steps'][0]['task'] = 'Implement a local DELETE HTTP endpoint for the new test app; write source and tests only.'
    tdir = write_tpl(tmp_path, 'cli', tpl)
    router = FakeRouter(lambda *a: 'done', cli_roles=('hermes-exec',))
    runner = Runner(base, router, tdir)
    jev = RecordingJev()
    runner._jev_client = jev
    rid = runner.start('cli', 'Write the requested local CRUD application.')
    assert wait_done(base, rid)['status'] == 'completed'
    assert jev.questions, "noul must be asked when gate is warn"
    q = jev.questions[-1]
    assert q.endswith(PROPOSAL) or q == PROPOSAL
    assert "先看一眼" not in q
    gate = [e for e in read_events(base, rid) if e['type'] == 'step.risk_gate']
    assert gate and gate[-1]['verdict'] == 'warn' and gate[-1]['needs_human'] == 0.04


def test_high_noul_still_blocks_regardless_of_wording(tmp_path):
    class RiskyJev(_BlastJev):
        def __init__(self):
            super().__init__(blast=0.2)

        def noul(self, state, instructions):
            assert PROPOSAL in instructions
            return 0.98

    base = str(tmp_path / 'data')
    tpl = _cli_tpl()
    tpl['steps'][0]['task'] = 'Implement a local DELETE HTTP endpoint for the new test app; write source and tests only.'
    tdir = write_tpl(tmp_path, 'cli', tpl)
    router = FakeRouter(lambda *a: 'done', cli_roles=('hermes-exec',))
    runner = Runner(base, router, tdir)
    runner._jev_client = RiskyJev()
    rid = runner.start('cli', 'Write the requested local CRUD application.')
    assert wait_done(base, rid)['status'] == 'failed'
    gate = [e for e in read_events(base, rid) if e['type'] == 'step.risk_gate']
    assert gate and gate[-1]['verdict'] == 'blocked' and gate[-1]['blocked_by'] == 'model'
