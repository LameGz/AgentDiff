import json

from app import events


def test_subscription_can_filter_data_store(tmp_path):
    seen = []
    dispose = events.subscribe(seen.append, base=str(tmp_path / 'watched'))
    try:
        events.emit(str(tmp_path / 'other'), 'same', 'step.completed')
        events.emit(str(tmp_path / 'watched'), 'same', 'step.completed')
        assert len(seen) == 1
    finally:
        dispose()
    events.emit(str(tmp_path / 'watched'), 'same', 'run.completed')
    assert len(seen) == 1


def test_lifecycle_captures_changed_artifacts_on_step_completion(tmp_path):
    from app.memory_lifecycle import observe
    run = tmp_path / 'runs' / 'demo'
    run.mkdir(parents=True)
    (run / 'state.json').write_text(json.dumps({'steps': [{'id': 'ui', 'title': 'UI', 'needs': []}]}), encoding='utf-8')
    (run / 'ui.md').write_text('First version', encoding='utf-8')
    with observe(str(tmp_path)):
        events.emit(str(tmp_path), 'demo', 'step.completed', step='ui')
        first = [e for e in events.replay(str(tmp_path), 'demo') if e['type'] == 'memory.snapshot']
        assert first
        (run / 'ui.md').write_text('Revised version', encoding='utf-8')
        events.emit(str(tmp_path), 'demo', 'step.revised', step='ui')
        second = [e for e in events.replay(str(tmp_path), 'demo') if e['type'] == 'memory.snapshot']
        assert len(second) == 2
        assert first[0]['artifacts'][0]['version'] != second[-1]['artifacts'][0]['version']


def test_projection_failure_does_not_stop_work(tmp_path, monkeypatch):
    from app import graph_memory
    from app.memory_lifecycle import observe
    monkeypatch.setattr(graph_memory, 'capture_snapshot', lambda *a: (_ for _ in ()).throw(RuntimeError('projection down')))
    with observe(str(tmp_path)):
        row = events.emit(str(tmp_path), 'demo', 'step.completed', step='ui')
        assert row['type'] == 'step.completed'
