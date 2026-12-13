"""让 pytest 能找到仓库根的 app 包(与 dream-layer 的 FakeLLM 零网络测试同思路)。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def _no_jev_network(monkeypatch):
    """清掉 Jev 决策模型的 key: 部署环境配有真 key, 编排器一沾就打真网——
    测试又慢又不稳定(每次调用 4s 超时起步)。无 key 时编排器所有 Jev 触点
    fail-open 回退, 正好把"决策模型不可用"的降级路径也覆盖了。要测真
    客户端的测试在测试体里自行 monkeypatch.setenv 即可(fixture 先于测试体跑, 不冲突)。
    """
    # Keep real deployment overrides out of offline fake-router tests. A test
    # that exercises configuration explicitly installs its own values below.
    keys = {key for key in os.environ if key.endswith('_API_KEY') or key.startswith('AGENTDIFF_')}
    keys.update(('JEVMODEL_API_KEY', 'JEV_API_KEY', 'OPENROUTER_API_KEY',
                 'AGENT_TREE_PLANNER_PROVIDER'))
    for key in keys:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _isolate_provider_overlay(monkeypatch, tmp_path_factory):
    """隔离网页设置页的 providers.json 覆盖层: 部署机在 AGENT_TREE_DATA(缺省
    /data)放有真 key 的 providers.json, load_providers 会把它合进 provider 池,
    setup_status 等因此误判 ready——凡未显式自设 AGENT_TREE_DATA 的测试都会
    被部署机状态渗透。指向不存在路径即隔离; 要测覆盖层的测试在测试体里
    自行 setenv(先于测试体跑, 不冲突)。
    """
    monkeypatch.setenv("AGENT_TREE_DATA",
                       str(tmp_path_factory.mktemp("overlay-empty")))
