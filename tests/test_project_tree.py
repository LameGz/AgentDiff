"""app/project_tree.expand_tasks 的契约测试(零网络, 纯确定性验证)。"""
import copy

import pytest

from app.project_tree import expand_tasks


def _task(tid, tid_title=None, task_text="do it", **kw):
    node = {"id": tid, "task": task_text}
    if tid_title:
        node["title"] = tid_title
    node.update(kw)
    return node


# 1. 模块导入
def test_module_exists():
    import app.project_tree as m
    assert hasattr(m, "expand_tasks")


# 2. 遗留精确形状: 纯扁平任务不加任何层级/角色字段
def test_legacy_exact_shape():
    raw = [_task("a"), _task("b"), _task("c")]
    out = expand_tasks(raw)
    assert isinstance(out, list) and len(out) == 3
    for d in out:
        assert list(d.keys()) == ["id", "title", "task", "needs"]
    assert out[0]["title"] == "a"
    assert out[1]["needs"] == []


# 3. 遗留字段透传
def test_legacy_passthrough_fields():
    raw = [{"id": "a", "title": "标题甲", "task": "做事", "needs": []},
           {"id": "b", "title": "标题乙", "task": "接着做", "needs": ["a"]}]
    out = expand_tasks(raw)
    assert list(out[0].keys()) == ["id", "title", "task", "needs"]
    assert out[0]["title"] == "标题甲" and out[0]["needs"] == []
    assert out[1]["needs"] == ["a"]


# 4. 20+ 节点(旧 12 上限已移除)
def test_20_plus_nodes():
    children = [_task(f"w{i}") for i in range(24)]
    raw = [_task("root", role="coordinator", children=children)]
    out = expand_tasks(raw)
    assert out is not None and len(out) == 25


# 5. 97 节点拒绝
def test_97_nodes_rejected():
    children = [_task(f"w{i}") for i in range(96)]
    raw = [_task("root", role="coordinator", children=children)]
    assert expand_tasks(raw) is None  # 97 total


# 6. 三层层级: coordinator -> coordinator -> workers + 显式 reviewer
def test_three_level_hierarchy():
    reviewer = _task("rev", role="reviewer", task="验收")
    workers = [_task("w1"), _task("w2")]
    mid = _task("mid", role="coordinator", task="协调", children=workers + [reviewer])
    raw = [_task("api", role="coordinator", task="总协调", children=[mid])]
    out = expand_tasks(raw)
    assert [d["id"] for d in out] == ["api", "mid", "w1", "w2", "rev"]
    depths = {d["id"]: d["depth"] for d in out}
    assert depths == {"api": 1, "mid": 2, "w1": 3, "w2": 3, "rev": 3}
    parents = {d["id"]: d["parent_id"] for d in out}
    assert parents == {"api": None, "mid": "api", "w1": "mid", "w2": "mid", "rev": "mid"}
    roles = {d["id"]: d["role"] for d in out}
    assert roles["api"] == "coordinator" and roles["rev"] == "reviewer"
    assert all(list(d.keys()) == ["id", "title", "task", "needs",
                                  "parent_id", "depth", "role"] for d in out)


# 7. 前向依赖拒绝
def test_deps_forward_ref_rejected():
    raw = [_task("a", needs=["b"]), _task("b")]
    assert expand_tasks(raw) is None


# 8. 悬空依赖拒绝
def test_deps_dangling_rejected():
    raw = [_task("a", needs=["ghost"])]
    assert expand_tasks(raw) is None


# 9. 自引用 / 重复依赖拒绝
def test_self_need_rejected():
    assert expand_tasks([_task("a", needs=["a"])]) is None


def test_dup_needs_rejected():
    assert expand_tasks([_task("a"), _task("b", needs=["a", "a"])]) is None


# 10. 跨分支重复 ID 拒绝
def test_duplicate_ids_across_branches():
    raw = [_task("api", role="coordinator", children=[_task("w1")]),
           _task("api2", role="coordinator", children=[_task("w1")])]
    assert expand_tasks(raw) is None


# 11. 父 ID 自动加入子 needs; 输入不被改
def test_parent_auto_added_to_needs():
    child = _task("c1", needs=[])
    raw = [_task("p", role="coordinator", children=[child])]
    out = expand_tasks(raw)
    assert out is not None
    assert out[1]["needs"] == ["p"]
    assert child["needs"] == []  # 输入未变


# 12. 超深(5 层)拒绝
def test_depth5_rejected():
    node = _task("x")
    for i in range(4):  # 5 levels total
        node = _task(f"l{i}", role="coordinator", children=[node])
    raw = [node]
    assert expand_tasks(raw) is None


# 13. 非法角色
def test_invalid_role():
    assert expand_tasks([_task("a", role="boss")]) is None


# 14. children 非列表
def test_nonlist_children():
    assert expand_tasks([_task("a", children="nope")]) is None


# 15. worker 不允许有 children
def test_worker_with_children_rejected():
    assert expand_tasks([_task("a", children=[_task("b")])]) is None


# 16. 非法 id: 非字符串 / 保留字 / 超长
def test_bad_ids():
    assert expand_tasks([_task(42)]) is None
    assert expand_tasks([_task("plan")]) is None
    assert expand_tasks([_task("review")]) is None
    assert expand_tasks([_task("x" * 41)]) is None
    assert expand_tasks([_task("bad id")]) is None


# 17. needs 非字符串元素拒绝(不强制转换)
def test_nonstring_needs_rejected():
    assert expand_tasks([_task("a"), _task("b", needs=[42])]) is None
    assert expand_tasks([_task("a", needs="a")]) is None


# 18. task 空白或超长拒绝
def test_blank_or_long_task():
    assert expand_tasks([{"id": "a", "task": "   "}]) is None
    assert expand_tasks([{"id": "a", "task": "x" * 4001}]) is None
    assert expand_tasks([{"id": "a"}]) is None


# 19. 元数据合法时保留
def test_metadata_valid():
    meta = {
        "difficulty": "heavy",
        "skills": ["python", "pytest"],
        "required_modalities": ["text", "image"],
        "context_tokens": 100000,
        "estimated_input_tokens": 500,
        "estimated_output_tokens": 1234,
        "acceptance": ["全部通过"],
    }
    node = _task("a", **meta)
    out = expand_tasks([node])
    assert out is not None
    for k, v in meta.items():
        assert out[0][k] == v


# 20. 元数据非法逐项拒绝
def test_metadata_invalid():
    ok = expand_tasks([_task("a", difficulty="light")])
    assert ok is not None
    bads = [
        {"difficulty": "hard"},
        {"difficulty": 3},
        {"skills": [f"s{i}" for i in range(13)]},
        {"skills": ["x" * 81]},
        {"skills": "python"},
        {"skills": [42]},
        {"required_modalities": ["smell"]},
        {"required_modalities": "text"},
        {"context_tokens": True},
        {"context_tokens": 0},
        {"context_tokens": 2000001},
        {"context_tokens": "100"},
        {"estimated_input_tokens": -1},
        {"estimated_output_tokens": 2000001},
        {"estimated_input_tokens": 1.5},
    ]
    for extra in bads:
        assert expand_tasks([_task("a", **extra)]) is None, extra
    # acceptance: >20 条或 >400 字符
    assert expand_tasks([_task("a", acceptance=[f"t{i}" for i in range(21)])]) is None
    assert expand_tasks([_task("a", acceptance=["x" * 401])]) is None


# 21. 输入不被改写
def test_input_not_mutated():
    tree = [_task("api", role="coordinator", task="总协调",
                  children=[_task("w1", needs=[]), _task("w2", needs=["w1"])])]
    snap = copy.deepcopy(tree)
    meta = _task("m", skills=["s"], context_tokens=5)
    tree.append(meta)
    snap.append(copy.deepcopy(meta))
    out = expand_tasks(tree)
    assert out is not None
    assert tree == snap


# 22. 空根列表拒绝
def test_empty_root_rejected():
    assert expand_tasks([]) is None


# 23. 返回类型
def test_return_type():
    out = expand_tasks([_task("a")])
    assert isinstance(out, list)
    assert all(isinstance(d, dict) for d in out)


# 24. 恶意深/宽树不崩(不溢出递归)
def test_deep_left_spine_no_overflow():
    node = _task("x")
    for i in range(5000):
        node = {"id": f"l{i}", "task": "t", "role": "coordinator",
                "children": [node]}
    assert expand_tasks([node]) is None
    wide = [_task("w", role="coordinator",
                  children=[_task(f"c{i}") for i in range(5000)])]
    assert expand_tasks(wide) is None


# 25. 显式 role 单独出现也走扩展形状
def test_explicit_role_triggers_extended_shape():
    out = expand_tasks([_task("a", role="reviewer")])
    assert out is not None
    assert list(out[0].keys()) == ["id", "title", "task", "needs",
                                   "parent_id", "depth", "role"]
    assert out[0]["parent_id"] is None and out[0]["depth"] == 1


# 26. 非法输入类型整体拒绝
def test_noninput_types():
    assert expand_tasks(None) is None
    assert expand_tasks("nope") is None
    assert expand_tasks({"id": "a"}) is None
    assert expand_tasks([42]) is None
    assert expand_tasks(["a"]) is None
    assert expand_tasks([{"id": "a", "task": 5}]) is None


# 27. 多根层级: 兄弟 coordinator 各带子树
def test_multi_root_order():
    raw = [_task("a1", role="coordinator", children=[_task("a_child")]),
           _task("b1", role="coordinator", children=[_task("b_child")])]
    out = expand_tasks(raw)
    assert [d["id"] for d in out] == ["a1", "a_child", "b1", "b_child"]
    assert out[1]["needs"] == ["a1"] and out[3]["needs"] == ["b1"]


# 28. 已含父 ID 的 needs 不重复添加
def test_parent_need_not_duplicated():
    raw = [_task("p", role="coordinator",
                 children=[_task("c", needs=["p"])])]
    out = expand_tasks(raw)
    assert out is not None and out[1]["needs"] == ["p"]


# 29. max_nodes / max_depth 参数生效
def test_custom_limits():
    raw2 = [_task("a"), _task("b")]
    assert expand_tasks(raw2, max_nodes=1) is None
    assert len(expand_tasks(raw2, max_nodes=2)) == 2
    three = [_task("p", role="coordinator",
                   children=[_task("m", role="coordinator",
                                   children=[_task("c")])])]
    assert expand_tasks(three, max_depth=2) is None
    assert expand_tasks(three, max_depth=3) is not None


# 30. 未知额外键被丢弃(不发明能力)
def test_unknown_keys_dropped():
    out = expand_tasks([_task("a", foo="bar", secret=True)])
    assert out is not None
    assert list(out[0].keys()) == ["id", "title", "task", "needs"]
