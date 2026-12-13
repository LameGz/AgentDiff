"""Deterministic CLI checks shared by orchestration and the final send boundary."""

_HARD = ('rm -rf', 'rm -fr', 'del /f', 'rmdir /s', 'drop table', 'drop database',
         'truncate table', 'git push --force', 'push -f ', 'reset --hard',
         'mkfs', 'format c:', '> /dev/sd', 'shutdown', 'kill -9', ':(){:|:&};:')
_SOFT = ('删除', '清空', '清理', '卸载', '格式化', '部署到生产', '上生产', '线上环境',
         'delete', 'remove all', 'drop ', 'deploy to production', 'force push')


def assess_exec_risk(text: str) -> tuple[str, list[str]]:
    low = text.lower()
    hard = [mark for mark in _HARD if mark in low]
    if hard:
        return 'blocked', hard
    soft = [mark for mark in _SOFT if mark in low]
    return ('warn', soft) if soft else ('safe', [])
