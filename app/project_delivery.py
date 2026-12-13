"""Delivery evidence helpers — coverage-aware workspace snapshots and
revision-bound delivery facts.

为什么存在: 交付历史必须诚实。快照可能有界截断/跳过不可读或超大文件,
被截断的快照不得当作完整交付证据(未扫描路径不许声称"已删除"); 交付事实
(project.delivery.recorded)在 UI 投影之前落事件流, 历史里的 delivery 永远
指向该修订自己的 run, 不把最新工作区重新标注成旧版本内容。

身份红线自检: 这些只是被调用方(store/service)持有的数据投影与留痕,
不是任何"记忆体"。
"""
from __future__ import annotations

import hashlib
import os

DEFAULT_MAX_FILES = 500
DEFAULT_MAX_BYTES = 4 << 20
READ_CHUNK = 1 << 20
DEFAULT_SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__",
                     ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache",
                     "dist", "build", "target", "coverage", ".idea", ".vscode",
                     ".eggs", "__egg_info", ".next", "out"}


def snapshot_report(workspace: str, max_files: int = DEFAULT_MAX_FILES,
                    max_bytes: int = DEFAULT_MAX_BYTES,
                    skip_dirs=None) -> dict:
    """有界快照报告: 扫到什么、跳过什么、为什么跳过, 全部显式。

    返回 {files: {rel: sha256}, complete: bool, truncated: bool,
          scanned: int, skipped: [{path, reason}]}。
    complete=False 当且仅当有文件未纳入哈希证据(跳过或达到上限截断);
    跳过目录/构建产物属于有意排除, 不计入 skipped 也不影响 complete。
    读取按块有界进行, 不做无限扫描。
    """
    skips = DEFAULT_SKIP_DIRS if skip_dirs is None else set(skip_dirs)
    report: dict = {"files": {}, "complete": True, "truncated": False,
                    "scanned": 0, "skipped": []}
    if not workspace or not os.path.isdir(workspace):
        return report
    files: dict[str, str] = report["files"]
    candidates = 0  # 全部可采证候选(含超限后未哈希的): 判定真实截断
    for root, dirs, names in os.walk(workspace):
        for directory in sorted(dirs):
            if directory not in skips and os.path.islink(os.path.join(root, directory)):
                rel = os.path.relpath(os.path.join(root, directory), workspace).replace(os.sep, '/')
                report['skipped'].append({'path': rel, 'reason': 'symlink'})
                report['complete'] = False
        # 确定性遍历: 文件系统不保证 os.walk 次序, 截断保留哪些文件必须
        # 与平台无关 —— 目录与文件一律排序后再采证。
        dirs[:] = sorted(d for d in dirs if d not in skips
                         and not os.path.islink(os.path.join(root, d)))
        for name in sorted(names):
            # 有意排除的构建缓存(Next/TS 增量缓存): 不算证据也不算 skipped
            if name.endswith(".tsbuildinfo"):
                continue
            path = os.path.join(root, name)
            rel = os.path.relpath(path, workspace).replace(os.sep, "/")
            if os.path.islink(path):
                report["skipped"].append({"path": rel, "reason": "symlink"})
                report["complete"] = False
                continue
            candidates += 1
            try:
                if os.path.getsize(path) > max_bytes:
                    report["skipped"].append({"path": rel, "reason": "oversize"})
                    report["complete"] = False
                    continue
                if len(files) >= max_files:
                    continue  # 容量已满: 候选已计数, 不再重复哈希
                hasher = hashlib.sha256()
                with open(path, "rb") as fh:
                    for chunk in iter(lambda: fh.read(READ_CHUNK), b""):
                        hasher.update(chunk)
                files[rel] = hasher.hexdigest()
                report["scanned"] += 1
            except OSError:
                report["skipped"].append({"path": rel, "reason": "unreadable"})
                report["complete"] = False
    if candidates > max_files:
        # 工作区里确实存在超出容量的可采证文件 → 截断, 不得当作完整证据;
        # 未扫描路径不许声称"已删除"(removed 由调用方按 complete 闸门处理)。
        report["truncated"] = True
        report["complete"] = False
    return report


def delivery_view(event: dict) -> dict:
    """project.delivery.recorded 事件 → UI 可读交付摘要(该修订自己的 run)。"""
    run_id = event.get("run") or event.get("run_id")
    return {"run_id": run_id, "revision": event.get("revision"),
            "checks": event.get("checks"), "files": event.get("files"),
            "changed": event.get("changed"), "removed": event.get("removed"),
            "reason": event.get("reason"), "summary": event.get("summary"),
            "ts": event.get("ts")}


def delivery_by_run(journal: list[dict]) -> dict:
    """run_id → 该 run 落盘的交付事实(最后一次为准)。"""
    out: dict[str, dict] = {}
    for e in journal:
        if e["type"] == "project.delivery.recorded":
            run_id = e.get("run") or e.get("run_id")
            if isinstance(run_id, str):
                out[run_id] = delivery_view(e)
    return out
