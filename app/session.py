"""SOL 常驻会话: 用户消息/手动注入技能/自主调用技能 的 agentic 循环。

协议: SOL 回复中出现 `⟦skill:id⟧ 理由` 即视为自主调用技能;
编排器执行该技能 → 结果回流会话 → SOL 继续,直至无技能标记或轮次上限。
事件流(run_id=sess-<id>): session.started/session.reply/skill.injected/
skill.activated/skill.result/session.error/session.rewind

hermes 软删模式: 每条消息带 uid(f"{sid}-{seq}")与 active 标记;
回退(rewind)只把消息打 active=False, 原文永不物理删除——审计可查。
旧格式会话文件(无 uid/active)在 load()/save() 时自动迁移补齐。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from . import events

TAG_RE = re.compile(r"⟦skill:([A-Za-z0-9_-]+)⟧\s*([^\n]*)" )
MAX_ROUNDS = 6
_LOCK = threading.Lock()
_BUSY: set[str] = set()


def _path(base: str, sid: str) -> str:
    if not isinstance(sid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', sid):
        raise ValueError('Invalid session id')
    root = Path(base).resolve()
    directory = (root / 'sessions').resolve()
    target = (directory / f'{sid}.json').resolve()
    if directory.parent != root or target.parent != directory:
        raise ValueError('Session path escapes session directory')
    return str(target)


def load(base: str, sid: str) -> dict:
    with open(_path(base, sid), encoding="utf-8") as fh:
        return _migrate(json.load(fh))  # 旧格式读入即补齐 uid/active(内存态, 下次 save 落盘)


def save(base: str, sess: dict) -> None:
    _migrate(sess)  # 兼容旧格式: 落盘前补齐, 保证磁盘上始终是新结构
    os.makedirs(os.path.join(base, "sessions"), exist_ok=True)
    tmp = _path(base, sess["id"]) + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sess, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _path(base, sess["id"]))


def _migrate(sess: dict) -> dict:
    """旧格式会话原地迁移(hermes 软删结构): 每条消息补 uid/active, 会话补 seq 计数器。

    - uid: f"{sid}-{seq}", seq 为会话内递增整数; 已有 uid 的消息保留原值不动;
    - active: 缺省 True(旧消息视为有效历史);
    - seq: 下一条新消息的序号, 从已有 uid 的最大序号之后继续, 保证永不重复。
    只补字段, 永不删除或改写消息原文——审计可查。
    """
    sid = str(sess.get("id", ""))
    msgs = sess.get("messages")
    if not isinstance(msgs, list):
        return sess
    seq = int(sess.get("seq", 0) or 0)
    used: set[str] = set()
    for m in msgs:  # 第一遍: 收集已有 uid, 计数器推到最大已知序号之后
        uid = m.get("uid") if isinstance(m, dict) else None
        if isinstance(uid, str) and uid:
            used.add(uid)
            if uid.startswith(sid + "-"):
                try:
                    seq = max(seq, int(uid[len(sid) + 1:]) + 1)
                except ValueError:
                    pass
    for m in msgs:
        if not isinstance(m, dict):
            continue
        if not m.get("uid"):
            uid = f"{sid}-{seq}"
            while uid in used:  # 防御外部手写的重复序号(正常迁移不会撞)
                seq += 1
                uid = f"{sid}-{seq}"
            m["uid"] = uid
            used.add(uid)
            seq += 1
        m.setdefault("active", True)  # 旧消息默认有效
    sess["seq"] = seq
    return sess


def _append_msg(sess: dict, role: str, content: str) -> dict:
    """追加一条消息: 统一在这里生成 uid(会话内递增序号)并打 active=True。

    前提: sess 已经过 _migrate(所有 load/create 路径都满足), seq 计数器就位。
    """
    seq = int(sess.get("seq", 0) or 0)
    msg = {"role": role, "content": content, "ts": time.time(),
           "uid": f"{sess.get('id', '')}-{seq}", "active": True}
    sess["seq"] = seq + 1
    sess["messages"].append(msg)
    return msg


def create(base: str, requirement: str, title: str = "") -> str:
    sid = time.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:5]
    sess = {"id": sid, "title": title or requirement[:40], "requirement": requirement,
            "messages": [], "injected": [], "status": "thinking", "created": time.time(),
            "seq": 0}
    _append_msg(sess, "user", requirement)
    save(base, sess)
    events.emit(base, f"sess-{sid}", "session.started", title=sess["title"])
    return sid


def post_message(base: str, sid: str, text: str) -> None:
    sess = load(base, sid)
    _append_msg(sess, "user", text)
    sess["status"] = "thinking"
    save(base, sess)
    events.emit(base, f"sess-{sid}", "message.user", chars=len(text))


def inject(base: str, sid: str, skill_id: str, skill_name: str) -> dict:
    sess = load(base, sid)
    if skill_id not in sess["injected"]:
        sess["injected"].append(skill_id)
        _append_msg(sess, "user",
                    f"[系统] 用户手动挂载技能「{skill_name}」(id={skill_id})——如当前上下文适合,请使用它。")
        sess["status"] = "thinking"
        save(base, sess)
    evt = events.emit(base, f"sess-{sid}", "skill.injected", skill=skill_id, name=skill_name)
    return evt


def _active_user_turns(sess: dict) -> list:
    """当前有效对话里的用户轮(按消息顺序); rewind 的 turn 序号以此为基准定位。"""
    return [m for m in sess.get("messages", [])
            if m.get("role") == "user" and m.get("active", True)]


def rewind(base: str, sid: str, turn: int, expect_last_user_text: str | None = None) -> dict:
    """按用户轮序号回退(hermes 模式: 软删 + 全历史保留)。

    语义: 定位第 turn 条有效 user 消息(turn<0 从最新往回数, -1=最后一轮),
    该轮及其后所有消息(含 assistant)打 active=False; 之前的保持 active。
    消息原文永不物理删除——审计可查(GET ?all=1 全量可见)。

    双向校验(hermes 护栏, 防"内存历史与磁盘漂移后误删"):
    a) expect_last_user_text 提供时, 必须与定位到的目标轮文本逐字相等,
       否则 RuntimeError("history changed");
    b) 落库前在同一把 _LOCK 内重读文件, 比对目标轮 uid 未变(pin 校验),
       变了抛 RuntimeError——说明磁盘历史已被并发改写, 拒绝盲删。

    成功返回 {"rewound_to_uid", "deactivated", "rewind_count"}。
    """
    turn = int(turn)
    with _LOCK:
        sess = load(base, sid)
        turns = _active_user_turns(sess)
        idx = turn + len(turns) if turn < 0 else turn
        if not 0 <= idx < len(turns):
            raise ValueError(f"turn 越界: 当前共 {len(turns)} 个有效用户轮, 收到 {turn}")
        target = turns[idx]
        if (expect_last_user_text is not None
                and target.get("content") != expect_last_user_text):  # 护栏 a): 逐字比对
            raise RuntimeError("history changed")
        target_uid = target["uid"]
        # 护栏 b) pin 校验: 同一把锁内重读磁盘, 目标轮的 uid 没漂移才允许落库
        fresh = load(base, sid)
        fresh_turns = _active_user_turns(fresh)
        if idx >= len(fresh_turns) or fresh_turns[idx].get("uid") != target_uid:
            raise RuntimeError("history changed")
        # 落库: 从目标轮在 messages 里的位置起全部软删(active=False, 原文保留)
        pos = next(i for i, m in enumerate(fresh["messages"]) if m.get("uid") == target_uid)
        deactivated = 0
        for m in fresh["messages"][pos:]:
            if m.get("active", True):
                m["active"] = False
                deactivated += 1
        fresh["rewind_count"] = int(fresh.get("rewind_count", 0)) + 1
        save(base, fresh)
    events.emit(base, f"sess-{sid}", "session.rewind", turn=turn,
                rewound_to_uid=target_uid, deactivated=deactivated)
    return {"rewound_to_uid": target_uid, "deactivated": deactivated,
            "rewind_count": fresh["rewind_count"]}


def busy(base: str, sid: str) -> bool:
    with _LOCK:
        return sid in _BUSY


def kick(base: str, router, skills_reg: dict, sid: str) -> bool:
    """空闲则启动 SOL 循环; 忙则跳过(消息已在队列里,本轮末尾会带走)。"""
    with _LOCK:
        if sid in _BUSY:
            return False
        _BUSY.add(sid)
    threading.Thread(target=_run, args=(base, router, skills_reg, sid), daemon=True).start()
    return True


def _run(base: str, router, reg: dict, sid: str) -> None:
    rid = f"sess-{sid}"
    try:
        sess = load(base, sid)
        catalog = "\n".join(
            f"- {s['id']} | {s['name']} | {s.get('cat','')} | 触发场景: {(s.get('task') or '')[:50]}"
            for s in reg.values())
        injected = "\n".join(
            f"- {i} ({reg[i]['name'] if i in reg else '?'})" for i in sess["injected"]) or "（无）"
        system = (
            "你是 SOL·大智能体——编排会话主脑: 理解需求、规划拆解、按需调用技能、汇总结论。\n"
            "【技能目录】(id | 名称 | 类别 | 触发场景)\n" + catalog +
            "\n【用户已手动挂载】\n" + injected +
            "\n【调用协议】判断需要某技能时,回复中单独一行写: ⟦skill:技能id⟧ 一句理由。"
            "下一轮你会收到该技能的执行结果;每次至多调用一个;不需要技能时直接正常回答,不要输出标记。")
        messages = [{"role": "system", "content": system}] + [
            {"role": m["role"], "content": m["content"]}
            for m in sess["messages"] if m.get("active", True)]  # 回退软删的消息不进上下文
        prov = router.pick(None, "planner", "heavy")  # SOL=大智能体会话, 主脑档
        for _round in range(MAX_ROUNDS):
            sess["status"] = "thinking"
            save(base, sess)
            out = router.call(prov, messages[0]["content"],
                              "\n\n".join(m["content"] for m in messages[1:])[-6000:])
            m = TAG_RE.search(out)
            if not m:
                _append_msg(sess, "assistant", out)
                sess["status"] = "idle"
                save(base, sess)
                events.emit(base, rid, "session.reply", chars=len(out), provider=prov.name)
                return
            skill_id, reason = m.group(1), (m.group(2) or "").strip()
            sk = reg.get(skill_id)
            _append_msg(sess, "assistant", out)
            save(base, sess)
            if not sk:  # 幻觉技能: 打回
                messages.append({"role": "user", "content": f"[系统] 技能 {skill_id} 不存在,请从目录中选择或直接回答。"})
                events.emit(base, rid, "skill.activated", skill=skill_id, reason=reason, error="unknown")
                continue
            events.emit(base, rid, "skill.activated", skill=skill_id,
                        name=sk.get("name", skill_id), reason=reason[:80])
            sess["status"] = f"executing:{skill_id}"
            save(base, sess)
            exec_prov = router.pick(sk.get("provider"), sk.get("role", "worker"))
            try:
                result = router.call(exec_prov, sk.get("system", sk.get("task", "")),
                                     f"[项目需求]\n{sess.get('requirement','')}\n"
                                     f"[触发理由]\n{reason}\n[技能任务]\n{sk.get('task','')}\n"
                                     f"[调用方(SOL)的原话]\n{out[-800:]}")
            except Exception as exc:  # noqa: BLE001 — 技能失败回流给 SOL 自行决断
                result = f"[技能执行失败] {exc}"
            events.emit(base, rid, "skill.result", skill=skill_id, chars=len(result),
                        provider=exec_prov.name)
            messages.append({"role": "assistant", "content": out})
            messages.append({"role": "user",
                             "content": f"[技能 {sk.get('name', skill_id)} 执行结果·{exec_prov.name}]\n{result[:4000]}"})
        sess["status"] = "idle"
        _append_msg(sess, "assistant", "（达成本轮技能调用轮次上限,已暂停。发消息继续。）")
        save(base, sess)
        events.emit(base, rid, "session.reply", chars=0, provider=prov.name, capped=True)
    except Exception as exc:  # noqa: BLE001
        try:
            sess = load(base, sid)
            sess["status"] = "error"
            _append_msg(sess, "assistant", f"[会话异常] {exc}")
            save(base, sess)
        except Exception:  # noqa: BLE001
            pass
        events.emit(base, rid, "session.error", error=str(exc)[:160])
    finally:
        with _LOCK:
            _BUSY.discard(sid)
