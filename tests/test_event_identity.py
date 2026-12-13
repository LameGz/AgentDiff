from concurrent.futures import ThreadPoolExecutor

from app import events


def test_sequence_recovers_after_process_cache_is_cleared(tmp_path):
    base = str(tmp_path)
    events.emit(base, 'restart', 'step.started', step='a')
    events.emit(base, 'restart', 'step.completed', step='a')
    events._SEQ.clear()
    assert events.emit(base, 'restart', 'run.completed')['seq'] == 3


def test_same_run_id_in_two_stores_has_independent_sequence(tmp_path):
    first = str(tmp_path / 'first')
    second = str(tmp_path / 'second')
    events.emit(first, 'same', 'run.started')
    assert events.emit(second, 'same', 'run.started')['seq'] == 1


def test_event_file_order_matches_sequence_under_parallel_operations(tmp_path):
    base = str(tmp_path)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda i: events.emit(base, 'parallel', 'memory.operation', index=i), range(100)))
    rows = events.replay(base, 'parallel')
    assert [e['seq'] for e in rows] == list(range(1, 101))
