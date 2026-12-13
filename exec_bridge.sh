#!/usr/bin/env bash
# agentdiff CLI 执行器桥: stdin=prompt, stdout=结果
# 供容器内 ssh 回宿主机调用 hermes(带工具执行能力)
p=$(cat)
exec "$HOME/.local/bin/hermes" -z "$p" --ignore-user-config
