---
description: agentdiff 编排服务懒启用+引导: 拉起服务→引导(技能/key/免费模型)→开直播页
argument-hint: '[start|stop|status|open], 缺省 start'
---

执行 agentdiff 服务控制(控制器: ctl.py):

1. 按参数执行: `python ctl.py ${ARGUMENTS:-start}`
2. start 自动: 健康检查 → 后台拉起(加载 secrets.env) → 浏览器开直播页(锁定最近 run)
3. **启用三件事(逐项过, 缺哪项引导哪项)**:
   ① **技能库**: `curl 127.0.0.1:18096/api/skills` 看库; 空库/缺货时提供两个选项——
      a) GitHub 导入(问用户要仓库链接, POST /api/skills/import-url {url, cat})
      b) 粘贴 SKILL.md(POST /api/skills/import {text}); 推荐仓库: Leonxlnx/taste-skill, ythx-101/live-panel-skill
   ② **key**: `curl /api/setup` 看缺哪些; 提示用户填进 repo 根 secrets.env(绝不写进仓库), 填完 ctl.py stop+start 生效
   ③ **免费模型雷达**: `curl /api/models/free` 报告 OpenRouter $0 与 opencode zen 免费档;
      用户点头就用 POST /api/providers/adopt 一键接入 light 档(opencode 免费档免 key 即用)
4. 编排需求: 优先 agentdiff_* MCP 工具(MCP 未连本会话时 curl /api/run 同效); "停掉"→ ctl.py stop
