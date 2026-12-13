"""Skill 注册表：分门别类的能力库，前端点选 → 组装成自定义工作流。

存储 /data/skills.json（容器卷持久化）。首次启动自动从内置种子生成。
每个 skill = 一次可复用的步骤定义（提示词+角色+类别）。
用户可自建技能/分类（skill_cats.json）、删除（种子技能用墓碑防复活）。
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Optional

SEED = [
    # 出厂为空——技能库是攒出来的资产, 不是预装的一整套编排。
    # 技能从哪来: ① 右栏"＋新建"自建 ② "＋导入"粘贴外部 SKILL.md
    # ③ 对话/本地 agent 调 POST /api/skills/create · /api/skills/import 帮你添加。
    # 流水线步骤的提示词住在 templates/*.yaml 里, 不依赖技能库。
]

_LOCK = threading.Lock()
CAT_ORDER = ["规划", "前端", "后端", "数据库", "知识图谱", "审计", "决策", "执行", "交付"]


def skills_path(data_base: str) -> str:
    return os.path.join(data_base, "skills.json")


def load_skills(data_base: str) -> dict[str, dict]:
    path = skills_path(data_base)
    with _LOCK:
        if not os.path.exists(path):
            save_skills(data_base, {s["id"]: s for s in SEED})
        try:
            raw = json.load(open(path, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 — 损坏时回种子
            raw = {s["id"]: s for s in SEED}
        # 种子增量合并: 新增的内置 skill 自动补入已存在的注册表(不覆盖人工编辑)
        changed = False
        for s in SEED:
            if s["id"] not in raw:
                raw[s["id"]] = s
                changed = True
        if changed:
            save_skills(data_base, raw)
    return {k: v for k, v in raw.items() if isinstance(v, dict) and v.get("id")}


def bump_usage(data_base: str, skill_id: str) -> None:
    """使用记录: 技能被调遣/注入时累计。右栏卡片显示 ⚡n次·最近时间。"""
    reg = load_skills(data_base)
    s = reg.get(skill_id)
    if not s or s.get("deleted"):
        return
    s["used_count"] = int(s.get("used_count") or 0) + 1
    s["last_used"] = time.strftime("%Y-%m-%d %H:%M")
    save_skills(data_base, reg)


def save_skills(data_base: str, skills: dict[str, dict]) -> None:
    os.makedirs(data_base, exist_ok=True)
    path = skills_path(data_base)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(skills, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def upsert_skill(reg: dict[str, dict], entry: dict) -> str:
    """幂等入库: 活着 → 跳过(防重复); 墓碑 → 复活(导入=明确想要); 新 → 创建。

    返回 created / skipped / revived。注意: 墓碑挡导入的设计在实测中被证伪
    ——用户主动导入被自己早先的删除挡住; 而"删了又冒出来"的真正肇因是
    服务端测试导入乱碰真实库。用户手势(点导入)永远优先于历史墓碑。
    """
    old = reg.get(entry["id"])
    if old and not old.get("deleted"):
        return "skipped"
    entry = dict(entry)
    entry.pop("deleted", None)
    reg[entry["id"]] = entry
    return "revived" if old else "created"


def parse_skill_md(text: str) -> dict:
    """解析外部 SKILL.md(GitHub 现成技能包)→ 注册表条目(mode: pack)。

    约定: YAML frontmatter 带 name/description,正文即提示词包本体。
    外部包一律当装备(注入 worker 上下文),不当派遣任务——这是导入与内置的分工。
    """
    import re
    name, desc, body = "", "", text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.S)
    if m:
        try:
            fm = yaml.safe_load(m.group(1)) or {}
            name = str(fm.get("name") or "").strip()
            desc = str(fm.get("description") or "").strip()
        except Exception:  # noqa: BLE001 — frontmatter 坏了用正文兜底
            pass
        body = text[m.end():]
    body = body.strip()
    # 剥掉 shebang 行——它是脚本残留不是内容, 更不能当技能名
    if body.startswith("#!"):
        body = body.split("\n", 1)[1].strip() if "\n" in body else ""
    if not body:
        raise ValueError("SKILL.md 正文为空")
    if not name:
        # 名字兜底: 第一个 markdown 标题(跳过 shebang/空行/代码块围栏)
        for line in body.splitlines():
            ls = line.strip()
            if not ls or ls.startswith("#!") or ls.startswith("```"):
                continue
            if ls.startswith("#"):
                name = ls.lstrip("# ").strip()[:40]
            break
        if not name:
            name = "imported-skill"
    sid = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", name.lower()).strip("-") or "imported"
    sid = f"imp-{sid}"
    # 触发词: 名字词 + 描述里的中英文关键词(>2 字的取前几个)
    words = [w for w in re.split(r"[\s,/·、()()]+", name + " " + desc) if len(w) >= 2]
    triggers = list(dict.fromkeys(w.lower() for w in words))[:6] or [sid]
    return {"id": sid, "name": name, "cat": "导入", "role": "worker",
            "mode": "pack", "triggers": triggers,
            "task": desc or f"导入的外部技能包: {name}",
            "system": body[:4000]}


def categorized(skills: dict[str, dict], user_cats: Optional[list] = None) -> list[dict]:
    out: dict[str, list] = {}
    for s in skills.values():
        if s.get("deleted"):  # 用户删除的墓碑不显示
            continue
        out.setdefault(s.get("cat", "其他"), []).append(s)
    # 用户文件夹(含空的)必须可见——新建文件夹落 skill_cats.json 后右栏立即出现,
    # 不等里面长出第一条技能(旧版要求 c in out, 空文件夹被滤掉=「新建建不了」bug)。
    order = [c for c in CAT_ORDER if c in out]
    order += [c for c in (user_cats or []) if c not in CAT_ORDER]
    order += sorted(c for c in out if c not in order)
    return [{"cat": c, "items": sorted(out.get(c, []), key=lambda x: x["id"])} for c in order]


# ── 用户自建技能库(右栏"真实的"部分: 新建/分类/删除, 全部持久化) ──

def user_cats_path(data_base: str) -> str:
    return os.path.join(data_base, "skill_cats.json")


def load_user_cats(data_base: str) -> list[str]:
    try:
        with open(user_cats_path(data_base), encoding="utf-8") as fh:
            return [str(c) for c in (json.load(fh) or []) if str(c).strip()]
    except Exception:  # noqa: BLE001 — 无文件/损坏按空处理
        return []


def save_user_cats(data_base: str, cats: list[str]) -> None:
    os.makedirs(data_base, exist_ok=True)
    path = user_cats_path(data_base)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(cats, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def slugify_id(name: str) -> str:
    import re
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", name.lower()).strip("-")
    return s or "skill"


def make_skill(name: str, cat: str, mode: str, task: str, system: str,
               triggers: Optional[list] = None, added_by: str = "human") -> dict:
    """构造一条技能条目(自建与导入共用)。正文必填——没有内容的技能不注册。"""
    body = (system or "").strip()
    if not body:
        raise ValueError("提示词正文不能为空")
    name = (name or "").strip() or "未命名技能"
    mode = mode if mode in ("pack", "call") else "call"
    entry = {"id": slugify_id(name), "name": name, "cat": (cat or "自定义").strip() or "自定义",
             "role": "worker", "mode": mode, "added_by": (added_by or "human")[:40],
             "used_count": 0,
             "task": (task or "").strip() or (body[:40]),
             "system": body[:4000]}
    if mode == "pack":
        import re as _re
        words = [w for w in _re.split(r"[\s,/·、()()]+", name + " " + (task or ""))
                 if len(w) >= 2]
        entry["triggers"] = (triggers or list(dict.fromkeys(
            w.lower() for w in words)))[:6] or [entry["id"]]
    return entry
