"""Core shared utilities for AgentDiff: deterministic hashing, path guards, secret filtering, and task DAG expansion.

Pure Python standard library (3.10+). Zero workbench or network dependencies.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

__all__ = [
    "SENSITIVE_PATH_PARTS",
    "credential_line",
    "digest",
    "expand_tasks",
    "is_sensitive_path",
    "safe_relative",
    "safe_text",
]

SENSITIVE_PATH_PARTS = frozenset({
    ".env",
    "secrets.env",
    "credentials.json",
    "providers.json",
    "jev.json",
    ".ssh",
    ".aws",
    ".git",
    ".gnupg",
})

_SECRET_PATTERNS = (
    # Known vendor/API token formats with strict left boundary so prose words
    # like "risk-assessment", "task-scheduler", or "disk-space" never false-positive.
    re.compile(r"(?<![A-Za-z0-9])sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{16,}"),
    re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{3,}\.[A-Za-z0-9_-]+"),
    re.compile(r"(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[A-Za-z0-9-]{16,}"),
    re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"),
    re.compile(r"(?i)(?<![a-z0-9])[a-z][a-z0-9+.-]{0,31}://[^\s/@:?#]*:[^\s/@?#]+@[^\s/]+"),
)

# High-signal explicit credential assignments or Bearer tokens: only reject values
# that look like real secrets (digits+letters or high length), never code references
# like `api_key=os.environ` or `Bearer token_from_config`.
_BEARER_RE = re.compile(r"(?i)(?<![a-z0-9])bearer\s+([A-Za-z0-9._~+/=-]{16,})")
_ASSIGN_SECRET_RE = re.compile(
    r"""(?ix)(?<![a-z0-9])(?:api[_-]?key|(?:access[_-]?|auth[_-]?|refresh[_-]?)?token|
    secret(?:[_-]?key)?|client[_-]?secret|password|passwd)
    ['"]?\s*[:=]\s*['"]?([A-Za-z0-9._~+/=!@#$%^&*?-]{16,})"""
)
_CODE_REFERENCE = re.compile(
    r"(?i)(?:os\.environ|env|process\.env|settings|config)(?:\.[a-z_][a-z_0-9]*)+"
)


def _looks_like_real_secret(value: str) -> bool:
    value = value.rstrip(".")
    if _CODE_REFERENCE.fullmatch(value):
        return False
    if re.fullmatch(r"[a-z]+(?:[_.-][a-z]+)+|[A-Z]+(?:_[A-Z]+)+", value):
        return False
    # Even a repeated test secret in an explicit assignment must stay out of reports.
    return len(value) >= 20 or not value.isalpha() or not (value.islower() or value.isupper())


def credential_line(text: str) -> int | None:
    """Find the first suspicious line without exposing the match, including split assignments."""
    offsets = [m.start() for pattern in _SECRET_PATTERNS if (m := pattern.search(text))]
    for pattern in (_BEARER_RE, _ASSIGN_SECRET_RE):
        for match in pattern.finditer(text):
            if _looks_like_real_secret(match[1]):
                offsets.append(match.start(1))
                break
    return 1 + text.count("\n", 0, min(offsets)) if offsets else None


def digest(value) -> str:
    """Canonical SHA-256 hex digest over JSON-serializable data."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def safe_relative(value) -> str | None:
    """Normalize and validate a repository-relative POSIX path without traversal."""
    if not isinstance(value, str) or not value or len(value) > 256:
        return None
    if ":" in value or any(ord(c) < 32 for c in value):
        return None
    rel = value.replace("\\", "/")
    if rel.startswith("/") or (len(rel) > 1 and rel[1] == ":"):
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return "/".join(parts)


def is_sensitive_path(path: str) -> bool:
    """Return True if any segment refers to credential/VCS metadata files."""
    if not isinstance(path, str):
        return True
    for part in path.replace("\\", "/").split("/"):
        low = part.lower()
        if low in SENSITIVE_PATH_PARTS or low.startswith(".env.") or low.endswith((".pem", ".key", ".p12", ".pfx")):
            return True
    return False


def safe_text(text: str) -> bool:
    """Return False if text contains likely credential material, without false-positives on prose."""
    return isinstance(text, str) and credential_line(text) is None


# ── Deterministic bounded task-tree expansion ─────────────────────────────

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


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_meta(node: dict) -> dict | None:
    out: dict = {}
    if "contract" in node:
        if not isinstance(node["contract"], dict):
            return None
        out["contract"] = copy.deepcopy(node["contract"])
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
        if not isinstance(mods, list) or not all(isinstance(m, str) and m in MODALITIES for m in mods):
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


def expand_tasks(raw, max_nodes: int = 96, max_depth: int = 4) -> list[dict] | None:
    """Validate and flatten a bounded, topologically ordered task DAG without mutating input."""
    if not isinstance(raw, list) or not raw:
        return None
    if not _is_int(max_nodes) or max_nodes < 1:
        return None
    if not _is_int(max_depth) or max_depth < 1:
        return None
    if len(raw) > max_nodes:
        return None

    seen: set[str] = set()
    has_hierarchy = False
    has_explicit_role = False
    staged: list[dict] = []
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
        seen_refs: set[str] = set()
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
            if len(children) > max_nodes or len(stack) + len(staged) + len(children) >= max_nodes:
                return None
            if role != "coordinator":
                return None
            if depth + 1 > max_depth:
                return None
            has_hierarchy = True
            for child in reversed(children):
                stack.append((child, depth + 1, nid))

        staged.append({
            "id": nid,
            "title": title,
            "task": task_text,
            "needs": needs,
            "parent_id": parent_id,
            "depth": depth,
            "role": role,
            "meta": meta,
        })

    out: list[dict] = []
    for entry in staged:
        node_out: dict = {
            "id": entry["id"],
            "title": entry["title"],
            "task": entry["task"],
            "needs": entry["needs"],
        }
        if has_hierarchy or has_explicit_role:
            node_out["parent_id"] = entry["parent_id"]
            node_out["depth"] = entry["depth"]
            node_out["role"] = entry["role"]
        for key in _META_KEY_ORDER:
            if key in entry["meta"]:
                node_out[key] = entry["meta"][key]
        out.append(node_out)
    return out
