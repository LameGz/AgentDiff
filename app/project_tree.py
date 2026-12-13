"""任务树展开: 对嵌套任务数组做纯确定性校验/扁平化(不执行、不发明能力)。

公开入口 expand_tasks(raw, max_nodes=96, max_depth=4) -> list[dict] | None:
合法输入返回扁平任务列表(前序遍历: 每个任务先出, 其后代次之, 再到下一个
兄弟), 非法输入返回 None, 永不改写输入。
- id: ASCII [A-Za-z0-9_-]{1,40}, 全局唯一, 不得为 plan/review; 非 str 一律拒绝。
- title: 缺省取 id, 上限 200。
- task: 必填非空白 str <=4000; needs: list[str], 不自引用、不悬空、不前向、
  不重复, 引用必须指向先出节点; 子节点自动把父 id 前置进 needs。
- role: worker/coordinator/reviewer(缺省 worker), 仅 coordinator 可有非空 children。
- 路由元数据(可选): difficulty/skills/required_modalities/context_tokens/
  estimated_input_tokens/estimated_output_tokens/acceptance, 类型非法即拒绝。
输出不带 children; 仅当输入存在层级(非空 children)或显式 role 时, 输出附加
parent_id/depth/role; 否则保留遗留精确形状 {id,title,task,needs}。
用显式栈遍历并在下探前做深度/节点数检查, 恶意深树不会触发递归溢出。
"""
import re
import copy

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
RESERVED_IDS = frozenset(("plan", "review"))
DEFAULT_ROLE = "worker"
ROLES = frozenset(("worker", "coordinator", "reviewer"))
DIFFICULTIES = frozenset(("light", "mid", "heavy", "ultra"))
MODALITIES = frozenset(("text", "image", "video", "audio"))

TASK_MAX = 4000
TITLE_MAX = 200
SKILLS_MAX_COUNT = 12
SKILL_MAX_LEN = 80
ACCEPTANCE_MAX_COUNT = 20
ACCEPTANCE_MAX_LEN = 400
TOKENS_MAX = 2_000_000

_META_LIST_LIMITS = (
    ("skills", SKILLS_MAX_COUNT, SKILL_MAX_LEN),
    ("acceptance", ACCEPTANCE_MAX_COUNT, ACCEPTANCE_MAX_LEN),
)
_META_TOKEN_KEYS = (
    "context_tokens",
    "estimated_input_tokens",
    "estimated_output_tokens",
)
_META_KEY_ORDER = (
    "contract",
    "difficulty",
    "skills",
    "required_modalities",
    "context_tokens",
    "estimated_input_tokens",
    "estimated_output_tokens",
    "acceptance",
)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_meta(node):
    """校验可选路由元数据; 合法键回到 out, 任一非法返回 None(未知键忽略)。"""
    out = {}
    if 'contract' in node:
        if not isinstance(node['contract'], dict):
            return None
        out['contract'] = copy.deepcopy(node['contract'])
    if "difficulty" in node:
        value = node["difficulty"]
        if not isinstance(value, str) or value not in DIFFICULTIES:
            return None
        out["difficulty"] = value
    for key, max_count, max_len in _META_LIST_LIMITS:
        if key in node:
            value = node[key]
            if not isinstance(value, list) or len(value) > max_count:
                return None
            for item in value:
                if not isinstance(item, str) or len(item) > max_len:
                    return None
            out[key] = value
    if "required_modalities" in node:
        mods = node["required_modalities"]
        if not isinstance(mods, list) or not all(
            isinstance(m, str) and m in MODALITIES for m in mods
        ):
            return None
        out["required_modalities"] = mods
    for key in _META_TOKEN_KEYS:
        if key in node:
            value = node[key]
            if not _is_int(value) or value < 0 or value > TOKENS_MAX:
                return None
            out[key] = value
    if "context_tokens" in node and node["context_tokens"] < 1:
        return None
    return out


def expand_tasks(raw, max_nodes=96, max_depth=4):
    if not isinstance(raw, list) or not raw:
        return None
    if not _is_int(max_nodes) or max_nodes < 1:
        return None
    if not _is_int(max_depth) or max_depth < 1:
        return None
    if len(raw) > max_nodes:
        return None

    seen = set()
    has_hierarchy = False
    has_explicit_role = False
    staged = []
    stack = [(entry, 1, None) for entry in reversed(raw)]

    while stack:
        node, depth, parent_id = stack.pop()
        if len(staged) >= max_nodes:
            return None
        if not isinstance(node, dict):
            return None

        nid = node.get("id")
        if not isinstance(nid, str) or not ID_PATTERN.fullmatch(nid):
            return None
        if nid in RESERVED_IDS or nid in seen:
            return None

        task_text = node.get("task")
        if not isinstance(task_text, str) or not task_text.strip() or len(task_text) > TASK_MAX:
            return None

        title = node.get("title", nid)
        if not isinstance(title, str) or len(title) > TITLE_MAX:
            return None

        meta = _validate_meta(node)
        if meta is None:
            return None

        seen.add(nid)
        if "role" in node:
            has_explicit_role = True
            role = node["role"]
            if not isinstance(role, str) or role not in ROLES:
                return None
        else:
            role = DEFAULT_ROLE

        raw_needs = node.get("needs", [])
        if not isinstance(raw_needs, list):
            return None
        seen_refs = set()
        for ref in raw_needs:
            if not isinstance(ref, str) or ref == nid or ref in seen_refs or ref not in seen:
                return None
            seen_refs.add(ref)
        if parent_id is None:
            needs = list(raw_needs)
        elif parent_id in seen_refs:
            needs = list(raw_needs)
        else:
            needs = [parent_id, *raw_needs]

        children = node.get("children", [])
        if not isinstance(children, list):
            return None
        if children:
            if len(children) > max_nodes or len(stack)+len(staged)+len(children) >= max_nodes:
                return None
            if role != "coordinator":
                return None
            if depth + 1 > max_depth:
                return None
            has_hierarchy = True
            for child in reversed(children):
                stack.append((child, depth + 1, nid))

        staged.append({"id": nid, "title": title, "task": task_text,
                       "needs": needs, "parent_id": parent_id,
                       "depth": depth, "role": role, "meta": meta})

    out = []
    for entry in staged:
        node_out = {"id": entry["id"], "title": entry["title"],
                    "task": entry["task"], "needs": entry["needs"]}
        if has_hierarchy or has_explicit_role:
            node_out["parent_id"] = entry["parent_id"]
            node_out["depth"] = entry["depth"]
            node_out["role"] = entry["role"]
        for key in _META_KEY_ORDER:
            if key in entry["meta"]:
                node_out[key] = entry["meta"][key]
        out.append(node_out)
    return out
