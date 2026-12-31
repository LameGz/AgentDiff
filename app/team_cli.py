"""The team commands are local operations. Git remains the publication step."""
from __future__ import annotations

import json


def register(sub):
    parser = sub.add_parser('team', help='同一项目多人分工、对齐假设、验收和变更复核')
    actions = parser.add_subparsers(dest='action', required=True)
    init = actions.add_parser('init', help='建立个人计划，默认只在当前 Git 工作区保存')
    share = actions.add_parser('share', help='仅将个人计划复制到新的 TEAM/，不含私人更新')
    brief = actions.add_parser('brief', help='只读查看分歧、分工和影响范围，优先读取共享计划')
    compare = actions.add_parser('compare', help='对比独立的 Markdown 审计，自动发现认知分歧与证据缺口')
    update = actions.add_parser('update', help='新增一份记录，写入 TEAM/ 需要 --shared')
    decide = actions.add_parser('decide', help='确认团队约定 key=value，写入 TEAM/ 需要 --shared')
    refresh = actions.add_parser('refresh', help='刷新 TEAM/README.md 静态快照')
    for command in (init, share, brief, compare, update, decide, refresh):
        command.add_argument('--workspace', default='.', help='目标 Git 工作区')
    for command in (init, update, decide):
        command.add_argument('--shared', action='store_true', help='显式写入可提交的 TEAM/')
    decide.add_argument('pairs', nargs='+', help='要确认的决定 key=value，可传多个')
    source = init.add_mutually_exclusive_group(required=True)
    source.add_argument('--plan', help='团队计划 JSON 文件')
    source.add_argument('--goal', help='单任务目标，与 --watch 一起使用')
    init.add_argument('--owner', default='', help='单任务负责人')
    init.add_argument('--watch', action='append', help='单任务的文件或目录，仓库相对路径，可重复')
    init.add_argument('--base', help='显式指定起点，使用 HEAD 的完整祖先提交 ID')
    for command in (brief, compare):
        modes = command.add_mutually_exclusive_group()
        for mode in ('local', 'shared'):
            modes.add_argument('--' + mode, dest='mode', action='store_const', const=mode)
    compare.add_argument('reports', nargs='*', help='逐份指定报告，省略时读取 TEAM/audits/*.md')
    compare.add_argument('--format', choices=['markdown', 'html', 'json', 'prompt'], default='markdown')
    compare.add_argument('--output', help='另存 UTF-8 报告，仅新建文件')
    semantic = compare.add_mutually_exclusive_group()
    semantic.add_argument('--interpretation', help='导入基于 prompt 的语义分组 JSON，逐条校验引文')
    semantic.add_argument('--provider', help='明确将报告正文发给指定 API 模型，默认不联网')
    brief.add_argument('--member', default='', help='标记这位负责人的任务')
    brief.add_argument('--format', choices=['markdown', 'html', 'json'], default='markdown')
    for key in ('task', 'by', 'note'):
        update.add_argument('--' + key, required=True)
    update.add_argument('--state', choices=['open', 'doing', 'blocked', 'submitted', 'accepted'], required=True)
    update.add_argument('--after', action='append', help='当前更新 ID，合并同时引用各版本')
    update.add_argument('--assume', action='append', help='任务假设 key=value，可重复')
    update.add_argument('--evidence', help='提交或验收的依据')


def execute(options):
    from . import team
    if not options.get('cmd') == 'team':
        raise ValueError('需要 team 命令')
    args = dict(options)
    args.pop('cmd')
    action = args.pop('action')
    fmt = args.pop('format', 'json')
    if action == 'compare':
        from . import team_compare, team_store
        from pathlib import Path
        output = args.pop('output', None)
        if output and Path(output).exists():
            raise ValueError('目标文件已存在，请另选新文件名')
        if args['interpretation'] is not None:
            parsed = team_store.load(args['interpretation'])
            if not isinstance(parsed, dict):
                raise ValueError('语义结果应为 JSON 对象')
            args['interpretation'] = parsed
        report = team_compare.compare(**args, prompt=fmt == 'prompt')
        if fmt in ('json', 'prompt'):
            content = json.dumps(report, ensure_ascii=False, indent=2)
        else:
            from . import audit_render
            content = audit_render.html(report) if fmt == 'html' else audit_render.markdown(report)
        if not output:
            return content
        with Path(output).open('x', encoding='utf-8', newline='\n') as file:
            file.write(content)
        return '已保存审计对照'
    if action == 'update':
        values = {}
        for pair in args.pop('assume') or []:
            key, sep, value = pair.partition('=')
            if not sep or key in values:
                raise ValueError('--assume 须为不重复的 key=value')
            values[key] = value
        args['assumptions'] = values
    if action == 'decide':
        values = {}
        for pair in args.pop('pairs') or []:
            key, sep, value = pair.partition('=')
            if not sep or key in values:
                raise ValueError('decide 须为不重复的 key=value')
            values[key] = value
        args['decisions'] = values
    commands = dict(init=team.init, share=team.share, update=team.update, decide=team.decide,
                    refresh=team.refresh, brief=team.brief)
    result = commands[action](**args)
    if fmt == 'json':
        return json.dumps(result, ensure_ascii=False, indent=2)
    from . import team_render
    return team_render.html(result) if fmt == 'html' else team_render.markdown(result)
