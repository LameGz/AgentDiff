"""Owned check processes with cancellation and bounded in-memory log tails."""
from __future__ import annotations

import subprocess
import tempfile
import time

from .cli_observation import _process_group_options, _terminate_tree


def run_check(argv, workspace, timeout, check_cancelled):
    # Stream to temporary files so verbose test programs cannot fill a pipe or
    # allocate unbounded capture_output buffers. Only the tail enters events.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        proc = subprocess.Popen(list(argv), cwd=workspace, stdin=subprocess.DEVNULL,
                                stdout=stdout, stderr=stderr, **_process_group_options())
        deadline = time.monotonic() + timeout
        try:
            while proc.poll() is None:
                check_cancelled()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                try:
                    proc.wait(timeout=min(0.1, remaining))
                except subprocess.TimeoutExpired:
                    pass
            check_cancelled()
            tails = []
            for stream in (stdout, stderr):
                stream.seek(0, 2)
                stream.seek(max(0, stream.tell() - 1600))
                tails.append(stream.read().decode('utf-8', 'replace'))
            return {'argv': list(argv), 'ok': proc.returncode == 0,
                    'returncode': proc.returncode, 'output': '\n'.join(tails)[-400:].strip()}
        finally:
            if proc.poll() is None:
                _terminate_tree(proc)
