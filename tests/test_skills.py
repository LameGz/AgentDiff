"""技能库文件夹制 + GitHub 导入代理的单元测试(零网络)。"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import server as server_mod
from app.server import _gh_opener
from app.skills import CAT_ORDER, categorized, upsert_skill


# ── 空文件夹可见性(v5 文件夹制: 新建后右栏立即出现) ──────
def test_empty_user_folder_visible():
    """用户文件夹没有技能时也必须出现在结果里(items=[]), 否则前端表现为「新建建不了」。"""
    cats = categorized({}, user_cats=["情报收集"])
    assert {"cat": "情报收集", "items": []} in cats


def test_mixed_empty_and_nonempty_folders():
    skills = {"a": {"id": "a", "cat": "绘画", "name": "A"},
              "b": {"id": "b", "cat": "情报收集", "name": "B"}}
    cats = categorized(skills, user_cats=["情报收集", "空文件夹", "绘画"])
    got = {c["cat"]: c["items"] for c in cats}
    assert [s["id"] for s in got["情报收集"]] == ["b"]
    assert got["空文件夹"] == []
    # 内置分类(user_cats 里混入)不重复出现
    assert [c["cat"] for c in cats].count("绘画") == 1


def test_deleted_skills_hidden_and_stray_cat_kept():
    """墓碑不显示; 技能带着 user_cats 之外的旧分类仍要出现(杂项兜底)。"""
    skills = {"a": {"id": "a", "cat": "旧分类", "name": "A"},
              "dead": {"id": "dead", "cat": "旧分类", "name": "D", "deleted": True}}
    cats = categorized(skills, user_cats=[])
    got = {c["cat"]: c["items"] for c in cats}
    assert [s["id"] for s in got["旧分类"]] == ["a"]


def test_cat_order_first():
    skills = {"z": {"id": "z", "cat": "zzz", "name": "Z"},
              "a": {"id": "a", "cat": CAT_ORDER[0], "name": "A"}}
    cats = categorized(skills, user_cats=[])
    assert cats[0]["cat"] == CAT_ORDER[0]


# ── GitHub 拉取代理探测(import-url 专用 opener) ──────────
def test_gh_opener_env_override(monkeypatch):
    monkeypatch.setenv("AGENT_TREE_PROXY", "http://127.0.0.1:9999")
    op = _gh_opener()
    handlers = [h for h in op.handlers if type(h).__name__ == "ProxyHandler"]
    assert handlers and handlers[0].proxies.get("https") == "http://127.0.0.1:9999"


def test_gh_opener_env_fallback(monkeypatch):
    monkeypatch.delenv("AGENT_TREE_PROXY", raising=False)
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:8888")
    op = _gh_opener()
    handlers = [h for h in op.handlers if type(h).__name__ == "ProxyHandler"]
    assert handlers and handlers[0].proxies.get("https") == "http://127.0.0.1:8888"


def test_gh_opener_never_raises(monkeypatch):
    """无任何代理信息时不炸(返回直连 opener)。"""
    for k in ("AGENT_TREE_PROXY", "https_proxy", "HTTPS_PROXY"):
        monkeypatch.delenv(k, raising=False)
    op = _gh_opener()  # win32 注册表分支在本机可能探到系统代理, 都合法
    assert op is not None


# ── 导入幂等(upsert_skill: 不再堆 -2/-3 副本) ─────────────
def _entry(i: str, **kw) -> dict:
    return {"id": i, "name": i, "cat": "导入", **kw}


def test_upsert_created_then_skipped():
    reg: dict = {}
    assert upsert_skill(reg, _entry("a")) == "created"
    assert upsert_skill(reg, _entry("a")) == "skipped"
    assert list(reg) == ["a"]  # 重复导入不产生 a-2 副本


def test_upsert_tombstone_revives_on_user_import():
    """墓碑在用户主动导入时复活——导入手势优先于历史删除。"""
    reg = {"a": {"id": "a", "deleted": True}}
    assert upsert_skill(reg, _entry("a")) == "revived"
    assert not reg["a"].get("deleted")


# ── 文件夹删除端点 ────────────────────────────────────────
@pytest.fixture
def data_base(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_BASE", str(tmp_path))
    return str(tmp_path)


def test_delete_empty_folder(data_base):
    server_mod.add_skill_cat({"cat": "情报收集", "desc": "x"})
    r = server_mod.delete_skill_cat({"cat": "情报收集"})
    assert r["ok"] and "情报收集" not in r["cats"]


def test_delete_folder_with_skills_blocked(data_base):
    from app.skills import load_skills, save_skills
    save_skills(data_base, {"a": {"id": "a", "cat": "情报收集", "name": "A"}})
    with pytest.raises(Exception) as e:
        server_mod.delete_skill_cat({"cat": "情报收集"})
    assert "先清空" in str(e.value)


def test_delete_builtin_folder_blocked(data_base):
    with pytest.raises(Exception) as e:
        server_mod.delete_skill_cat({"cat": CAT_ORDER[0]})
    assert "内置" in str(e.value)


def test_tombstoned_skills_do_not_block_delete(data_base):
    """墓碑技能不算「文件夹还有内容」——清空后即可删。"""
    from app.skills import save_skills
    save_skills(data_base, {"a": {"id": "a", "cat": "情报收集", "deleted": True}})
    r = server_mod.delete_skill_cat({"cat": "情报收集"})
    assert r["ok"]
