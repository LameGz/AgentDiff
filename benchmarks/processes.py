"""Own and terminate only the native process tree created by this benchmark."""
import os
import signal
import subprocess


def process_group_options():
    if os.name=='nt':
        return {'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {'start_new_session':True}


def terminate_tree(proc):
    if proc.poll() is not None:
        return
    if os.name=='nt':
        subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],
                       capture_output=True,timeout=15,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError:pass
    try:proc.wait(timeout=5)
    except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
