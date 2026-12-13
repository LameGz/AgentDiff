import json

from app import server
from app.router import KILO_BASE_URL


def test_keyless_kilo_is_visible_and_classifiable(tmp_path, monkeypatch):
    config = tmp_path / 'config.yaml'
    config.write_text('providers: {}\n', encoding='utf-8')
    (tmp_path / 'providers.json').write_text(json.dumps({'Kilo·free': {'base_url': KILO_BASE_URL, 'api': 'kilo', 'model': 'test/free', 'tier': 'light', 'price_in': 0, 'price_out': 0}}), encoding='utf-8')
    monkeypatch.setenv('AGENT_TREE_DATA', str(tmp_path))
    monkeypatch.setattr(server, 'DATA_BASE', str(tmp_path))
    monkeypatch.setattr(server, 'CONFIG_PATH', str(config))
    monkeypatch.setattr(server, '_CATALOG_CACHE', {'data': None, 't': 0})
    vendor = server.list_vendors()['vendors'][0]
    assert vendor['usable'] is True
    assert vendor['no_key_required'] is True
    assert vendor['has_key'] is False
    rows = server.tiers_catalog()['models']
    assert rows == [{'provider': 'Kilo·free', 'model': 'test/free', 'tier': 'light', 'price_in': 0, 'price_out': 0, 'summary': 'Kilo 免费目录接入 · 调用尚未测试'}]
