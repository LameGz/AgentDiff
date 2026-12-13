"""资源定位: 源码相对路径 > 包内资源(wheel 安装态)。

三种运行形态共用同一套解析:
  源码开发(git clone)   app/ 的上级就是仓库根, ../config.yaml ../templates 都真实存在
  uvx/pipx 安装         资源由 hatch force-include 映射进包内(app/config.default.yaml 等)
  Docker/桌面打包        入口先把 AGENTDIFF_DATA/CONFIG 环境变量指到目标目录
"""
from __future__ import annotations

import os

from .env import setting

HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.join(HERE, "..")


def first_existing(*paths: str) -> str:
    """多级回退: 第一个真实存在的路径; 全不存在时返回最后一个(调用方自行兜底)。"""
    for p in paths:
        if p and os.path.exists(p):
            return p
    return paths[-1]


def repo_root() -> str | None:
    """源码模式返回仓库根(上级有 run.py/pyproject.toml 标记), 安装态返回 None。"""
    for marker in ("run.py", "pyproject.toml"):
        if os.path.exists(os.path.join(_REPO, marker)):
            return os.path.abspath(_REPO)
    return None


def user_home() -> str:
    """Use the existing local installation in place. Never silently relocate credentials."""
    env = setting("HOME")
    if env:
        return env
    appdata = os.environ.get("APPDATA")
    current = os.path.join(appdata, "agentdiff") if appdata else os.path.expanduser("~/.agentdiff")
    legacy = os.path.join(appdata, "agent-tree") if appdata else os.path.expanduser("~/.agent-tree")
    if not os.path.exists(current) and os.path.isdir(legacy):
        return legacy
    return current


def default_home() -> str:
    """数据根: 源码模式=仓库根(数据落 repo/data), 安装态=用户目录。"""
    return repo_root() or user_home()


# 内置模板: 源码态在 ../templates, 安装态由 force-include 映射到 app/templates(只读)。
DEFAULT_TEMPLATES = first_existing(
    os.path.join(_REPO, "templates"),
    os.path.join(HERE, "templates"),
)

# 用户自放工作流的文件夹: 源码态=仓库 workflows/, 安装态=用户目录下(可写, serve 时建)。
DEFAULT_WORKFLOWS = first_existing(
    os.path.join(_REPO, "workflows"),
    os.path.join(user_home(), "workflows"),
)

# 配置底版: 源码态=config.yaml, 安装态=包内只读默认(入口首启会拷到用户目录)。
DEFAULT_CONFIG = first_existing(
    os.path.join(_REPO, "config.yaml"),
    os.path.join(HERE, "config.default.yaml"),
)
