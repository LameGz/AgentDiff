# workflows/ — 用户自定义工作流文件夹

把你常用的工作流 YAML 放进这个目录,agentdiff 会:

1. `load_template` 在内置 templates/ 找不到时来这里找(同名直接可用);
2. `start_auto`(POST /api/run 不带 template)让 Jev 决策模型在
   "内置模板 + 这个文件夹"里挑最合适的一条,挑选留痕(flow.picked 事件)。

## 最小模板契约

```yaml
name: my-flow            # 唯一名,start_auto 的候选 id
title: 人话标题
description: 一句话说清适合什么需求(Jev 拿这句做选择依据,写准)
max_rework: 2            # 可选,审查打回预算
max_parallel: 4          # 可选,波内并发上限
steps:
  - id: step-a
    title: 步骤名
    kind: prompt         # prompt | review | agent | derive
    role: worker         # planner | worker | reviewer
    system: 你是……
    needs: []            # 可选,缺省=吃全部前置产物
```

- `kind: review` 的步骤输出 `⟦rework:步骤id⟧` 可打回重做;
- `kind: agent` 的步骤是步内 agentic loop(skills 白名单 + max_rounds);
- `kind: derive` 的步骤由 PRD 衍生后续步骤(见 templates/prd-derive.yaml);
- 步骤写 `provider: 名字` 可钉死通道(不参与分档/升级);
- 不想让装备包注入某步: 加 `no_pack: true`。
