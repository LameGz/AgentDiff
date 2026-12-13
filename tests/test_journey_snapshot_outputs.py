"""Caller-owned output exclusions and exact boundary coverage checks."""
from app.project_delivery import snapshot_report
from app import projects

def test_next_outputs_and_ts_incremental_cache_are_excluded(tmp_path):
    (tmp_path/'real.py').write_text('source')
    for folder in ('.next','out'):
        (tmp_path/folder).mkdir()
        (tmp_path/folder/'huge.cache').write_bytes(b'x'*30)
    (tmp_path/'tsconfig.tsbuildinfo').write_text('cache'*50)
    report=snapshot_report(str(tmp_path),max_files=2,max_bytes=20)
    assert report['complete'],report
    assert set(report['files'])=={'real.py'}
    report=snapshot_report(str(tmp_path),max_files=2,max_bytes=20,skip_dirs=projects._SKIP_DIRS)
    assert report['complete'],report
    assert set(report['files'])=={'real.py'}

def test_exact_file_limit_is_complete_but_one_extra_is_explicit(tmp_path):
    (tmp_path/'one.py').write_text('one')
    assert snapshot_report(str(tmp_path),max_files=1)['complete']
    (tmp_path/'two.py').write_text('two')
    report=snapshot_report(str(tmp_path),max_files=1)
    assert not report['complete'] and report['truncated']
    assert len(report['files'])==1
