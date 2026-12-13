"""app/session.py hermes 软删 + rewind 的离线单测。

覆盖: 旧格式自动迁移(uid/active 补齐)、rewind 正常回退(deactivated/rewind_count)、
expect_last_user_text 逐字护栏、并发改写下的 pin 校验、reply 循环只看 active 消息。
tmp_path 建临时 base, 全程零网络零模型调用。
"""
import json
import os

import pytest

from app import session as session_mod


def _write_raw(base: str, sid: str, sess: dict) -> None:
    """绕过 save() 直接落盘, 模拟历史遗留的旧格式会话文件。"""
    os.makedirs(os.path.join(base, "sessions"), exist_ok=True)
    with open(os.path.join(base, "sessions", f"{sid}.json"), "w", encoding="utf-8") as fh:
        json.dump(sess, fh, ensure_ascii=False)


def _old_style_session(sid: str) -> dict:
    """旧格式会话: 消息没有 uid/active, 会话没有 seq。"""
    return {"id": sid, "title": "旧会话", "requirement": "老需求",
            "messages": [
                {"role": "user", "content": "第一句", "ts": 1.0},
                {"role": "assistant", "content": "第一答", "ts": 2.0},
                {"role": "user", "content": "第二句", "ts": 3.0},
            ],
            "injected": [], "status": "idle", "created": 0.5}


def _two_turn_session(base: str) -> str:
    """造一个两轮会话: 需求(用户) → 第一答(助手) → 第二问(用户), 返回 sid。"""
    sid = session_mod.create(base, "第一问")
    sess = session_mod.load(base, sid)
    session_mod._append_msg(sess, "assistant", "第一答")
    session_mod.save(base, sess)
    session_mod.post_message(base, sid, "第二问")
    return sid


# ── 任务一: 软删结构与旧格式迁移 ──────────────────────────

def test_migrate_old_file_gets_uid_and_active(tmp_path):
    base = str(tmp_path)
    sid = "20250101T000000-abcde"
    _write_raw(base, sid, _old_style_session(sid))
    sess = session_mod.load(base, sid)  # 读入即迁移
    for i, m in enumerate(sess["messages"]):
        assert m["uid"] == f"{sid}-{i}"  # 旧消息按顺序补 uid
        assert m["active"] is True       # 旧消息默认有效
    # 迁移只补字段: 原文不变、消息一条不少(全历史保留)
    assert [m["content"] for m in sess["messages"]] == ["第一句", "第一答", "第二句"]
    # 计数器就位: 迁移后的新消息接着递增, 不与已有 uid 重复
    session_mod.post_message(base, sid, "第三句")
    sess2 = session_mod.load(base, sid)
    assert sess2["messages"][-1]["uid"] == f"{sid}-3"
    assert len({m["uid"] for m in sess2["messages"]}) == 4


def test_save_migrates_old_dict_before_writing(tmp_path):
    """save() 兼容旧格式: 未经 load 的旧结构 dict 落盘前也会补齐。"""
    base = str(tmp_path)
    sid = "s-save"
    session_mod.save(base, _old_style_session(sid))
    with open(os.path.join(base, "sessions", f"{sid}.json"), encoding="utf-8") as fh:
        on_disk = json.load(fh)
    assert all(m.get("uid") == f"{sid}-{i}" and m.get("active") is True
               for i, m in enumerate(on_disk["messages"]))


def test_new_messages_carry_uid_and_active(tmp_path):
    base = str(tmp_path)
    sid = _two_turn_session(base)
    sess = session_mod.load(base, sid)
    uids = [m["uid"] for m in sess["messages"]]
    assert uids == [f"{sid}-0", f"{sid}-1", f"{sid}-2"]  # create/post 全走统一发号
    assert all(m["active"] is True for m in sess["messages"])


# ── 任务二: rewind 正常回退 + 计数 ────────────────────────

def test_rewind_basic_and_counters(tmp_path):
    base = str(tmp_path)
    sid = session_mod.create(base, "第一问")
    session_mod.post_message(base, sid, "第二问")
    session_mod.post_message(base, sid, "第三问")
    out = session_mod.rewind(base, sid, 1)  # 回退到第 1 轮(0 起)
    assert out["rewound_to_uid"] == f"{sid}-1"
    assert out["deactivated"] == 2          # 目标轮 + 其后一轮 user 消息被软删
    assert out["rewind_count"] == 1
    after = session_mod.load(base, sid)
    assert [m["active"] for m in after["messages"]] == [True, False, False]
    # 软删保留原文(审计可查), 一条消息也没丢
    assert [m["content"] for m in after["messages"]] == ["第一问", "第二问", "第三问"]
    # rewind_count 落库自增
    again = session_mod.rewind(base, sid, 0)
    assert again["rewind_count"] == 2
    assert again["deactivated"] == 1        # 只剩第一轮还是 active


def test_rewind_negative_turn_counts_from_latest(tmp_path):
    base = str(tmp_path)
    sid = session_mod.create(base, "第一问")
    session_mod.post_message(base, sid, "第二问")
    out = session_mod.rewind(base, sid, -1)  # -1 = 最新一轮
    assert out["rewound_to_uid"] == f"{sid}-1"
    after = session_mod.load(base, sid)
    assert [m["active"] for m in after["messages"]] == [True, False]


def test_rewind_deactivates_assistant_messages_after_target(tmp_path):
    base = str(tmp_path)
    sid = _two_turn_session(base)
    out = session_mod.rewind(base, sid, 1)
    assert out["deactivated"] == 1  # 目标轮是最后一问, 其后没有别的消息
    after = session_mod.load(base, sid)
    assert [m["active"] for m in after["messages"]] == [True, True, False]


def test_rewind_turn_out_of_range(tmp_path):
    base = str(tmp_path)
    sid = session_mod.create(base, "唯一一问")
    with pytest.raises(ValueError):
        session_mod.rewind(base, sid, 5)
    # 失败不落库: 会话原样未动
    sess = session_mod.load(base, sid)
    assert all(m["active"] for m in sess["messages"])
    assert "rewind_count" not in sess


# ── 任务二: hermes 双向护栏 ───────────────────────────────

def test_rewind_expect_text_mismatch_rejected(tmp_path):
    base = str(tmp_path)
    sid = _two_turn_session(base)
    with pytest.raises(RuntimeError, match="history changed"):
        session_mod.rewind(base, sid, -1, expect_last_user_text="别的问题")
    # 拒绝时不得落库: 没有任何消息被软删
    sess = session_mod.load(base, sid)
    assert all(m["active"] for m in sess["messages"])
    # 逐字相等才放行
    out = session_mod.rewind(base, sid, -1, expect_last_user_text="第二问")
    assert out["deactivated"] == 1


def test_rewind_pin_check_detects_concurrent_rewrite(tmp_path, monkeypatch):
    """pin 校验: 两次读之间磁盘被并发改写(目标轮 uid 漂移) → RuntimeError。"""
    base = str(tmp_path)
    sid = _two_turn_session(base)
    real_load = session_mod.load
    reads = {"n": 0}

    def drifting_load(b, s):
        sess = real_load(b, s)
        reads["n"] += 1
        if reads["n"] == 1:
            return sess  # 第一次读: 干净的内存视图, 定位目标轮
        # 第二次读前模拟另一进程改写磁盘: 目标轮位置被顶开, uid 漂移
        drifted = real_load(b, s)
        drifted["messages"].insert(1, {"role": "user", "content": "并发插入的一问",
                                       "ts": 9.9, "uid": "external-1", "active": True})
        session_mod.save(b, drifted)
        return real_load(b, s)

    monkeypatch.setattr(session_mod, "load", drifting_load)
    with pytest.raises(RuntimeError, match="history changed"):
        session_mod.rewind(base, sid, 1)
    # pin 拦截后不落库: 目标轮在磁盘上依然 active
    on_disk = real_load(base, sid)
    assert on_disk["messages"][2]["active"] is True  # "第二问" 未被软删


# ── 任务二: reply 循环只看 active 消息 ────────────────────

class _FakeProv:
    name = "fake"


class _FakeRouter:
    """最小 router 替身: 记录每次 call 收到的 prompt, 回一句无技能标记的答复。"""

    def __init__(self):
        self.prompts = []

    def pick(self, *args, **kwargs):
        return _FakeProv()

    def call(self, prov, system, prompt):
        self.prompts.append(prompt)
        return "SOL 的最终回答(不含技能标记)"


def test_run_loop_only_sees_active_messages(tmp_path):
    base = str(tmp_path)
    sid = _two_turn_session(base)
    session_mod.rewind(base, sid, 1)  # "第二问" 被软删, 有效对话=第一问+第一答
    fake = _FakeRouter()
    session_mod._run(base, fake, {}, sid)  # 同步跑一轮(不经过 kick 线程)
    assert len(fake.prompts) == 1
    assert "第一问" in fake.prompts[0] and "第一答" in fake.prompts[0]  # active 的照常进上下文
    assert "第二问" not in fake.prompts[0]                             # 软删的不进
    # 循环回复正常落库: 新消息拿合法 uid 且 active
    sess = session_mod.load(base, sid)
    last = sess["messages"][-1]
    assert last["role"] == "assistant"
    assert last["content"] == "SOL 的最终回答(不含技能标记)"
    assert last["active"] is True
    assert last["uid"].startswith(sid + "-")
    assert len({m["uid"] for m in sess["messages"]}) == len(sess["messages"])  # uid 全局唯一
