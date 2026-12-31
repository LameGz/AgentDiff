"""Optional Python review hints. Never execute the project or clear a file-level finding."""
from __future__ import annotations

import ast
from collections import defaultdict, deque
import re


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_DYNAMIC = {
    'globals', 'locals', 'vars', 'eval', 'exec', 'compile', '__import__', 'import_module',
    'getattr', 'setattr', 'delattr', 'hasattr', '__getattr__', '__getattribute__',
    '__dict__', '__globals__', 'modules',
}


def _parse(source: bytes) -> ast.Module | None:
    if not isinstance(source, bytes) or len(source) > 256 * 1024:
        return None
    try:
        text = source.decode('utf-8-sig')
        for header in text.split('\n', 2)[:2]:
            cookie = re.match(r'^\s*#.*?coding[=:]\s*([-\w.]+)', header)
            if cookie and cookie[1].lower() not in {'utf-8', 'utf8', 'utf_8'}:
                return None
        tree = ast.parse(text)
        # Parsing alone accepts e.g. return outside a function. Validate without running it.
        compile(tree, '<handoff>', 'exec', dont_inherit=True)
    except (ValueError, TypeError, SyntaxError, OverflowError, RecursionError):
        return None

    for node in ast.walk(tree):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            return None
        if isinstance(node, ast.alias) and (node.name == '*' or node.name in _DYNAMIC):
            return None
        if isinstance(node, ast.Name) and node.id in _DYNAMIC:
            return None
        if isinstance(node, ast.Attribute) and node.attr in _DYNAMIC:
            if not (node.attr == 'compile' and isinstance(node.value, ast.Name) and node.value.id == 're'):
                return None
        if isinstance(node, _FUNCTIONS) and node.name in _DYNAMIC:
            return None
    return tree


_RE_FLAGS = frozenset({'I', 'IGNORECASE', 'M', 'MULTILINE', 'S', 'DOTALL', 'X', 'VERBOSE', 'A', 'ASCII'})
_PURE_CONSTRUCTORS = frozenset({'frozenset', 'set', 'tuple', 'list', 'dict'})


def _is_pure_expr(node, constants: set[str]) -> bool:
    """True for side-effect-free module constant expressions (literals, containers, re.compile)."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.JoinedStr):
        return all(
            isinstance(v, ast.Constant)
            or (isinstance(v, ast.FormattedValue) and _is_pure_expr(v.value, constants))
            for v in node.values
        )
    if isinstance(node, ast.Name) and node.id in constants:
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Not, ast.Invert)):
        return _is_pure_expr(node.operand, constants)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.BitOr)):
        return _is_pure_expr(node.left, constants) and _is_pure_expr(node.right, constants)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_pure_expr(el, constants) for el in node.elts)
    if isinstance(node, ast.Dict):
        return all((k is not None and _is_pure_expr(k, constants)) and _is_pure_expr(v, constants)
                   for k, v in zip(node.keys, node.values))
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.value.id == 're' and node.attr in _RE_FLAGS:
            return True
        if node.value.id in constants and node.attr == 'pattern':
            return True
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id in _PURE_CONSTRUCTORS:
            return (all(_is_pure_expr(a, constants) for a in node.args)
                    and all(kw.arg is not None and _is_pure_expr(kw.value, constants) for kw in node.keywords))
        if (isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                and node.func.value.id == 're' and node.func.attr == 'compile'):
            return (1 <= len(node.args) <= 2 and not node.keywords
                    and all(_is_pure_expr(a, constants) for a in node.args))
    return False


def _is_main_guard(node) -> bool:
    if not isinstance(node, ast.If) or node.orelse:
        return False
    test = node.test
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name)
            and test.left.id == '__name__' and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Eq) and len(test.comparators) == 1
            and isinstance(test.comparators[0], ast.Constant)
            and test.comparators[0].value == '__main__')


def _functions(tree):
    """Separate function bodies from the module skeleton, including their signatures."""
    bodies, callers = {}, defaultdict(set)
    constants: set[str] = set()
    for index, node in enumerate(tree.body):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if index == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and _is_pure_expr(node.value, constants)):
            constants.add(node.targets[0].id)
            continue
        if (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                and node.value is not None and _is_pure_expr(node.value, constants)):
            constants.add(node.target.id)
            continue
        if _is_main_guard(node):
            continue
        if not isinstance(node, _FUNCTIONS) or node.name in bodies or node.decorator_list:
            return None
        defaults = [*node.args.defaults, *node.args.kw_defaults]
        if any(d is not None and not isinstance(d, ast.Constant) for d in defaults):
            return None
        # Count a reference passed as a callback as well as a direct call.
        bodies[node.name] = tuple(ast.dump(stmt) for stmt in node.body)
        for item in ast.walk(node):
            if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load):
                callers[item.id].add(node.name)
        node.body = []
        if any(isinstance(item, ast.Call) for item in ast.walk(node)):
            return None
    return ast.dump(tree), bodies, callers


def changed_symbols(before: bytes, after: bytes) -> set[str] | None:
    """Return changed top-level functions and possible callers, or None for file review."""
    left, right = _parse(before), _parse(after)
    if left is None or right is None:
        return None
    try:
        old, new = _functions(left), _functions(right)
    except RecursionError:
        return None
    if old is None or new is None:
        return None
    old_header, old_body, old_callers = old
    new_header, new_body, new_callers = new
    if old_header != new_header:
        return None
    changed = {name for name in old_body if old_body[name] != new_body[name]}
    queue = deque(changed)
    while queue:
        name = queue.popleft()
        for caller in old_callers[name] | new_callers[name]:
            if caller not in changed:
                changed.add(caller)
                queue.append(caller)
    return changed or None


def imported_symbols(source: bytes, line: int) -> set[str] | None:
    """Original names in a simple top-level from-import starting at the given line."""
    if type(line) is not int or line < 1:
        return None
    tree = _parse(source)
    if tree is None:
        return None
    statements = [node for node in tree.body if node.lineno == line]
    if len(statements) != 1 or not isinstance(statements[0], ast.ImportFrom):
        return None
    target = statements[0]
    if not target.module or target.module == '__future__':
        return None
    package = target.module.partition('.')[0]
    for node in ast.walk(tree):
        # A second, module-wide binding makes this line insufficient evidence.
        if isinstance(node, ast.Import):
            for alias in node.names:
                # "import pkg.ui" also binds pkg and can expose pkg.payment.
                if ((not alias.asname and alias.name.partition('.')[0] == package)
                        or alias.name == target.module or target.module.startswith(alias.name + '.')
                        or alias.name.endswith('.' + target.module)):
                    return None
        elif isinstance(node, ast.ImportFrom) and node is not target:
            if any(alias.name == target.module.rsplit('.', 1)[-1] for alias in node.names):
                return None
    return {alias.name for alias in target.names}
