"""Caller-owned checks against invented reuse evidence (no external models)."""
import hashlib
from app.project_planning import verify_reuse

def fixture(tmp_path):
    digest=hashlib.sha256(b'accepted').hexdigest()
    (tmp_path/'artifact.py').write_bytes(b'accepted')
    journal=[{'type':'project.plan.recorded','run':'source','tasks':[{'id':'original'}]},
        {'type':'project.acceptance.recorded','run':'source','revision':1,'status':'accepted',
         'files':{'artifact.py':digest},'coverage':{'complete':True}}]
    plan={'mode':'no_change','base_revision':1,'reused_tasks':[{'task_id':'original',
        'source_run':'source','files':{'artifact.py':digest},'reason':'preserved'}]}
    return plan,journal

def test_empty_file_map_is_not_reuse_evidence(tmp_path):
    plan,journal=fixture(tmp_path);plan['reused_tasks'][0]['files']={}
    assert verify_reuse(plan,journal,str(tmp_path))[1]

def test_current_hash_cannot_replace_source_accepted_hash(tmp_path):
    plan,journal=fixture(tmp_path)
    (tmp_path/'artifact.py').write_bytes(b'changed')
    plan['reused_tasks'][0]['files']['artifact.py']=hashlib.sha256(b'changed').hexdigest()
    assert verify_reuse(plan,journal,str(tmp_path))[1]

def test_file_absent_from_source_delivery_is_not_reusable(tmp_path):
    plan,journal=fixture(tmp_path)
    (tmp_path/'other.py').write_bytes(b'new')
    plan['reused_tasks'][0]['files']={'other.py':hashlib.sha256(b'new').hexdigest()}
    assert verify_reuse(plan,journal,str(tmp_path))[1]

def test_mismatched_base_revision_is_rejected(tmp_path):
    plan,journal=fixture(tmp_path);plan['base_revision']=999
    assert verify_reuse(plan,journal,str(tmp_path))[1]

def test_accepted_source_and_unchanged_files_are_reusable(tmp_path):
    plan,journal=fixture(tmp_path)
    assert verify_reuse(plan,journal,str(tmp_path))[1] is None
