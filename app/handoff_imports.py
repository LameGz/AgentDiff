"""Direct imports over a caller-supplied Git tree. Never execute or load project code."""
from __future__ import annotations

import ast
import json
import posixpath
import re


_JS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.mts', '.cts')
SUPPORTED = frozenset(('.py', '.dart', *_JS))


def _python(path, source, files, root):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return [], True

    found, partial = set(), False
    package = path[len(root):].split('/')[:-1]
    src_root = root + 'src/'
    has_src_layout = any(f.startswith(src_root) and f.endswith('.py') for f in files)
    abs_roots = (root, src_root) if has_src_layout else (root,)

    def known_package(name):
        top = name.partition('.')[0]
        return any(base + top + '/__init__.py' in files for base in abs_roots)

    def record(stem, line):
        nonlocal partial
        choices = {stem + '.py', stem + '/__init__.py'} & files
        if len(choices) > 1:
            partial = True
        elif choices and path not in choices:
            found.add((next(iter(choices)), line))
        return bool(choices)

    def record_abs(module_name, line):
        rel = module_name.replace('.', '/')
        return any(record(base + rel, line) for base in abs_roots)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                if not record_abs(name.name, node.lineno) and known_package(name.name):
                    partial = True
        elif isinstance(node, ast.ImportFrom):
            if node.level > len(package) + 1:
                partial = True
                continue
            if any(name.name == '*' for name in node.names):
                partial = True
            if node.level:
                parent = package[:len(package) - node.level + 1]
                parts = parent + (node.module.split('.') if node.module else [])
                stem = root + '/'.join(parts)
                matched = bool(parts) and record(stem, node.lineno)
                if stem + '.py' not in files:
                    for name in node.names:
                        if name.name == '*':
                            continue
                        child = root + '/'.join([*parts, name.name])
                        matched |= record(child, node.lineno)
                if not matched:
                    partial = True
            else:
                parts = node.module.split('.') if node.module else []
                matched = False
                for base in abs_roots:
                    stem = base + '/'.join(parts)
                    hit = bool(parts) and record(stem, node.lineno)
                    if stem + '.py' not in files:
                        for name in node.names:
                            if name.name == '*':
                                continue
                            child = base + '/'.join([*parts, name.name])
                            hit |= record(child, node.lineno)
                    matched |= hit
                if not matched and node.module and known_package(node.module):
                    partial = True
        elif isinstance(node, ast.Call):
            func = node.func
            is_dyn = (
                (isinstance(func, ast.Name) and func.id in ('__import__', 'import_module'))
                or (isinstance(func, ast.Attribute) and func.attr == 'import_module')
            )
            if is_dyn:
                if (len(node.args) == 1 and not node.keywords
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)
                        and re.fullmatch(r'[A-Za-z_][\w.]*', node.args[0].value)):
                    if not record_abs(node.args[0].value, node.lineno):
                        partial = True
                else:
                    partial = True
    return sorted(found), partial


# Match comments and entire literals first so import-like text inside them is inert.
_COMMENT = re.compile(r'/\*|\*/')
_JS_REGEXP = re.compile(r'/(?:\\[^\r\n]|\[(?:\\[^\r\n]|[^\]\\\r\n])*\]|[^/\\\[\r\n])+/[dgimsuvy]*(?![\w$])')
_REGEXP_AFTER = frozenset(('=', '(', '[', ',', ':', '?', '!', 'return', 'throw', 'case'))
_JSX_TEXT = re.compile(r'[^<>{};=()]+(?=[<{])')
_TOKEN = re.compile(
    r'//[^\n]*|/\*|'
    r'''(?P<q>"""|'{3}|["'`])(?:\\.|[^\\])*?(?P=q)|'''
    r'[\w$]+|\S', re.DOTALL)


def _specifiers(source, dart, jsx=False):
    tokens, lines = [], []
    line, end = 1, 0
    while (m := _TOKEN.search(source, end)) is not None:
        word = m[0]
        line += source.count('\n', end, m.start())
        end = m.end()
        # Restrict slash handling to expression starts. A division operator
        # must never hide a require() on its right.
        if (not dart and word == '/' and (not tokens or tokens[-2:] == ['=', '>']
                or (tokens[-1] in _REGEXP_AFTER and tokens[-2:-1] != ['.']))):
            literal = _JS_REGEXP.match(source, m.start())
            if literal:
                word, end = literal[0], literal.end()
        # Plain JSX text can contain apostrophes. Stop at the next tag or
        # expression, leaving attribute strings and embedded JS to the lexer.
        if jsx and word in ('>', '}') and tokens and tokens[-1] != '=':
            plain = _JSX_TEXT.match(source, end)
            if plain and "'" in plain[0] and not re.search(r'\b(?:import|export|require)\b', plain[0]):
                end = plain.end()
                word += plain[0]
        if word == '/*':
            depth = 1
            for marker in _COMMENT.finditer(source, end):
                depth += int(dart) if marker[0] == '/*' else -1
                if not depth:
                    end = marker.end()
                    break
            else:
                yield None, line
                break
            word = source[m.start():end]
        if word in ('"', "'", '`'):
            yield None, line
            break
        if not word.startswith(('//', '/*')):
            tokens.append(word)
            lines.append(line)
        line += word.count('\n')
    tokens.extend([''] * 4)
    for i, line in enumerate(lines):
        keyword, arg = tokens[i], tokens[i + 1]
        if tokens[i - 1] == '.':
            continue
        if dart:
            if keyword not in ('import', 'export', 'part'):
                continue
            j = i + 2 if arg == 'r' else i + 1
            if not tokens[j].startswith(("'", '"')):  # part of, or an ordinary identifier
                continue
            yield tokens[j], line
            j += 1
            while tokens[j] == 'if':  # conditional import/export
                while tokens[j] not in ('', ';', ')', 'import', 'export', 'part'):
                    j += 1
                if tokens[j] != ')':
                    yield None, line
                    break
                yield tokens[j + 1], line
                j += 2
        elif keyword in ('require', 'import') and arg == '(':
            yield tokens[i + 2] if tokens[i + 3] == ')' else None, line
        elif keyword == 'import' and arg.startswith(("'", '"')):
            yield arg, line
        elif ((keyword == 'import' and arg != '.') or
              (keyword == 'export' and arg in ('{', '*', 'type'))):
            # Skip a possibly multiline list of imported names, never a later statement.
            for j in range(i + 1, len(lines)):
                if tokens[j] == 'from' and tokens[j + 1].startswith(("'", '"')):
                    yield tokens[j + 1], line
                    break
                if tokens[j] in (';', 'import', 'export', '('):
                    if keyword == 'import':
                        yield None, line
                    break
                if tokens[j] == '=':  # import name = require(...)
                    break
            else:
                if keyword == 'import':
                    yield None, line


def _local(parent, spec):
    """Resolve against the workspace and reject even temporary escapes above it."""
    parts = parent.split('/') if parent else []
    for piece in spec.split('/'):
        if piece == '..':
            if not parts:
                return None
            parts.pop()
        elif piece not in ('', '.'):
            parts.append(piece)
    return '/'.join(parts)


def _js_choices(target, files):
    suffix = posixpath.splitext(target)[1]
    variants = {target}
    if suffix not in _JS:  # e.g. "./user.service" may refer to user.service.ts
        variants.update(target + ending for ext in _JS for ending in (ext, '/index' + ext))
    elif target not in files:
        # TypeScript often names the emitted JS file in the import.
        substitutes = {'.js': ('.ts', '.tsx'), '.mjs': ('.mts',), '.cjs': ('.cts',)}
        variants.update(target[:-len(suffix)] + ext for ext in substitutes.get(suffix, ()))
    return variants & files


_JSONC_COMMENT = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)


def _strip_jsonc_comments(text: str) -> str:
    """Strip // and /* */ comments outside JSON strings while keeping strict JSON rules."""
    return _JSONC_COMMENT.sub(lambda m: m[0] if m[0].startswith('"') else '', text)


def _aliases(config, path, files, root):
    """Only trust simple, single-target paths in an ancestor's tsconfig (strict JSON + comments)."""
    if config is None:
        return {}
    filename, raw = config
    directory = posixpath.dirname(filename)
    if (filename not in files or not filename.startswith(root) or '..' in filename.split('/')
            or posixpath.basename(filename) != 'tsconfig.json' or len(raw) > 65536
            or (directory and not path.startswith(directory + '/'))):
        return {}

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    def invalid(_):
        raise ValueError

    try:
        cleaned = _strip_jsonc_comments(raw.decode('utf-8-sig'))
        cfg = json.loads(cleaned, object_pairs_hook=unique, parse_constant=invalid)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(cfg, dict) or 'extends' in cfg or not isinstance(cfg.get('compilerOptions'), dict):
        return {}
    options = cfg['compilerOptions']
    base, paths = options.get('baseUrl', '.'), options.get('paths')
    if (not isinstance(paths, dict) or len(paths) > 64 or not isinstance(base, str) or len(base) > 256
            or not re.fullmatch(r'[\w.@~-]+(?:/[\w.@~-]+)*/?', base) or '..' in base.split('/')):
        return {}
    aliases = {}
    for key, targets in paths.items():
        if not re.fullmatch(r'(?:[\w@~#-][\w@~#.-]*/)+\*', key):
            return {}  # Unsupported exact mappings can shadow a broader wildcard.
        if (not isinstance(targets, list) or len(targets) != 1 or not isinstance(targets[0], str)
                or len(targets[0]) > 256 or not re.fullmatch(r'(?:[\w.@~-]+/)*\*', targets[0])
                or '..' in targets[0].split('/')):
            aliases[key[:-1]] = None
        else:
            aliases[key[:-1]] = posixpath.normpath(posixpath.join(directory, base, targets[0][:-1]))
    return aliases


def _dart_package(pubspec, path, files, root):
    """Read only the top-level package name from an ancestor pubspec.yaml."""
    if pubspec is None:
        return None
    filename, raw = pubspec
    directory = posixpath.dirname(filename)
    if (filename not in files or not filename.startswith(root) or '..' in filename.split('/')
            or posixpath.basename(filename) != 'pubspec.yaml' or len(raw) > 65536
            or (directory and not path.startswith(directory + '/'))):
        return None
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeError:
        return None
    for line in text.splitlines():
        m = re.match(r'^name\s*:\s*["\']?([A-Za-z_][A-Za-z0-9_]*)["\']?\s*(?:#.*)?$', line)
        if m:
            lib_dir = posixpath.join(directory, 'lib') if directory else 'lib'
            return m[1], lib_dir, filename
    return None


def imports(path: str, source: str, files: set[str], prefix: str = '', *,
            tsconfig: tuple[str, bytes] | None = None,
            pubspec: tuple[str, bytes] | None = None) -> tuple[list[tuple[str, int]], bool]:
    """Return unique (Git path, statement line) pairs and a flag for unresolved local references."""
    root = prefix.rstrip('/') + '/' if prefix not in ('', '.') else ''
    suffix = posixpath.splitext(path)[1].lower()
    if suffix not in SUPPORTED or not path.startswith(root) or '..' in path.split('/'):
        return [], True
    source = source.lstrip('\ufeff')
    if suffix == '.py':
        return _python(path, source, files, root)
    parent = posixpath.dirname(path[len(root):])
    dart = suffix == '.dart'
    aliases = {} if dart else _aliases(tsconfig, path, files, root)
    dart_pkg = _dart_package(pubspec, path, files, root) if dart else None
    found, partial = set(), False
    for literal, line in _specifiers(source, dart, suffix in ('.jsx', '.tsx')):
        if not literal or not literal.startswith(("'", '"')) or '\\' in literal:
            partial = True
            continue
        spec = literal[1:-1]
        if dart and spec.startswith('dart:'):
            continue
        if dart and spec.startswith('package:'):
            if dart_pkg and spec.startswith(f'package:{dart_pkg[0]}/'):
                tail = spec[len(f'package:{dart_pkg[0]}/'):]
                if not tail or tail.startswith('/') or '..' in tail.split('/'):
                    partial = True
                    continue
                target = posixpath.normpath(posixpath.join(dart_pkg[1], tail))
                if target in files:
                    found.add((dart_pkg[2], line))
                    found.add((target, line))
                else:
                    partial = True
            continue
        keys = [key for key in aliases if spec.startswith(key)]
        if keys:
            base = aliases[keys[0]]
            tail = spec[len(keys[0]):]
            if len(keys) > 1 or not base or not tail or tail.startswith('/') or '..' in tail.split('/'):
                partial = True
                continue
            found.add((tsconfig[0], line))
            target = posixpath.normpath(posixpath.join(base, tail))
        else:
            if not dart and not spec.startswith(('.', '/', '@/', '~/', '#')):
                continue
            local = _local(parent, spec)
            if not local or not spec or spec.startswith(('/', '@/', '~/', '#')) or ':' in spec:
                partial = True
                continue
            target = root + local
        choices = {target} & files if dart else _js_choices(target, files)
        if len(choices) == 1:
            found.add((next(iter(choices)), line))
        else:
            partial = True
    return sorted(found), partial
