import subprocess
import sys
import time

from benchmarks.processes import process_group_options,terminate_tree


def test_timeout_cleanup_stops_grandchild_writing_after_parent_exit(tmp_path):
    marker=tmp_path/'late-write.txt';ready=tmp_path/'ready.txt'
    child=tmp_path/'child.py'
    child.write_text('import time,sys\nfrom pathlib import Path\ntime.sleep(1)\nPath(sys.argv[1]).write_text("leaked")\n')
    parent=tmp_path/'parent.py'
    parent.write_text('import subprocess,sys,time\nfrom pathlib import Path\n'
                      'subprocess.Popen([sys.executable,sys.argv[1],sys.argv[2]])\n'
                      'Path(sys.argv[3]).write_text("ready")\ntime.sleep(20)\n')
    proc=subprocess.Popen([sys.executable,str(parent),str(child),str(marker),str(ready)],**process_group_options())
    try:
        deadline=time.monotonic()+5
        while not ready.exists() and time.monotonic()<deadline:time.sleep(.01)
        assert ready.exists()
        terminate_tree(proc)
        time.sleep(1.2)
        assert proc.poll() is not None
        assert not marker.exists(),'grandchild outlived the benchmark timeout'
    finally:
        terminate_tree(proc)
