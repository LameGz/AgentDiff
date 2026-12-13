"""Observe completed run/step events without expanding the orchestrator."""
from __future__ import annotations

import logging
from contextlib import contextmanager

from . import events, graph_memory

_TERMINAL = {'flow.planned', 'flow.derived', 'step.completed', 'step.revised', 'run.completed', 'run.failed', 'run.revised'}


@contextmanager
def observe(base: str):
    def snapshot(event: dict):
        if event.get('type') not in _TERMINAL:
            return
        try:
            graph_memory.capture_snapshot(base, event['run_id'])
        except Exception:
            logging.getLogger(__name__).warning('Graph snapshot unavailable for run %s', event.get('run_id'))
    unsubscribe = events.subscribe(snapshot, base=base)
    try:
        yield
    finally:
        unsubscribe()
