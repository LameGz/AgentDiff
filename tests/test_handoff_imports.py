"""Direct import evidence from Git paths and source strings, without loading a project."""
import pytest


def test_gearlab_direct_imports_and_part():
    from app.handoff_imports import imports
    src = """import 'dart:io';
import 'package:gal/gal.dart';
// import '../wrong.dart';
/* export '../wrong.dart';
   import 'wrong.dart'; */
import '../domain/models.dart' show MotionPhotoData;
import 'app_platform.dart' as platform;
export "public.dart";
part 'album.g.dart';
part of 'wrong.dart';
final example = '''example
import 'wrong.dart';
''';
"""
    files = {'lib/domain/models.dart', 'lib/platform/app_platform.dart', 'lib/platform/public.dart',
             'lib/platform/album.g.dart', 'lib/platform/wrong.dart', 'lib/wrong.dart'}
    assert imports('lib/platform/android.dart', src, files) == ([
        ('lib/domain/models.dart', 6), ('lib/platform/album.g.dart', 9),
        ('lib/platform/app_platform.dart', 7), ('lib/platform/public.dart', 8)], False)


def test_dart_conditional_relative_imports():
    from app.handoff_imports import imports
    src = "import 'stub.dart'\n   if (dart.library.io) 'io.dart' if (dart.library.html) 'dom.dart';"
    assert imports('ui.dart', src, {'io.dart', 'stub.dart', 'dom.dart'}) == (
        [('dom.dart', 1), ('io.dart', 1), ('stub.dart', 1)], False)


def test_ts_multiline_static_imports_reexports_and_literal_require():
    from app.handoff_imports import SUPPORTED, imports
    assert {'.js', '.jsx', '.ts', '.tsx', '.cjs', '.mjs', '.dart', '.py'} <= SUPPORTED
    src = """import type {
  State,
} from '../state';
import 'react';
export { thing as other } from './components';
export * from './compat.js';
const lib = require(/* here */ './lib');
import "./side.css";
const text = "require('./fake')";
const template = `import X from './fake'`;
// require('./fake')
/** import "./fake" */
obj.require('./fake')
export function render() { return null }
"""
    files = {'src/state.ts', 'src/ui/components/index.tsx', 'src/ui/compat.ts',
             'src/ui/lib.js', 'src/ui/fake.js', 'src/ui/side.css'}
    assert imports('src/ui/page.tsx', src, files) == ([
        ('src/state.ts', 1), ('src/ui/compat.ts', 6), ('src/ui/components/index.tsx', 5),
        ('src/ui/lib.js', 7), ('src/ui/side.css', 8)], False)


def test_python_ast_handles_aliases_relative_imports_and_project_prefix():
    from app.handoff_imports import imports
    src = """import os, app.tools as local
from .helpers import value
from .. import settings
from app import config
from fastapi import HTTPException
from . import (
    ui,
    ui as another,
)
example = 'from . import bad'
"""
    files = {'repo/app/__init__.py', 'repo/app/config.py', 'repo/app/tools.py',
             'repo/app/nested/ui.py', 'repo/app/nested/helpers.py', 'repo/app/settings.py',
             'repo/app/nested/bad.py', 'app/tools.py'}
    assert imports('repo/app/nested/main.py', src, files, 'repo') == ([
        ('repo/app/__init__.py', 3), ('repo/app/__init__.py', 4), ('repo/app/config.py', 4),
        ('repo/app/nested/helpers.py', 2), ('repo/app/nested/ui.py', 6),
        ('repo/app/settings.py', 3), ('repo/app/tools.py', 1)], False)


@pytest.mark.parametrize(('path', 'src', 'files'), [
    ('lib/x.ts', "import './a'", {'lib/a.ts', 'lib/a.js'}),
    ('lib/x.ts', "import './a'", {'lib/a.ts', 'lib/a/index.ts'}),
    ('lib/x.ts', "import '../lib/a'", {'lib/a.ts'}),
    ('lib/x.js', "require('../a')", {'a.js'}),
    ('lib/x.js', "require(name)", set()),
    ('lib/x.js', "import './a", {'lib/a.js'}),
    ('lib/x.dart', "import '../a.dart';", {'a.dart'}),
    ('lib/x.dart', "import 'missing.dart';", set()),
    ('lib/x.py', 'from .missing import value', set()),
    ('lib/x.py', 'from .. import value', {'value.py'}),
    ('lib/x.py', 'from . import (', set()),
    ('lib/x.py', 'import package', {'lib/package.py', 'lib/package/__init__.py'}),
])
def test_ambiguous_unresolved_and_escaping_imports_need_review(path, src, files):
    from app.handoff_imports import imports
    assert imports(path, src, files, 'lib') == ([], True)


def test_resolved_evidence_is_retained_while_another_import_is_unresolved():
    from app.handoff_imports import imports
    src = "import X from './shared'; import './shared';\nimport './other';"
    assert imports('entry.jsx', src, {'shared.jsx'}) == ([('shared.jsx', 1)], True)


@pytest.mark.parametrize('path', ['entry.tsx', 'entry.jsx'])
def test_jsx_apostrophes_do_not_swallow_later_imports_or_expressions(path):
    from app.handoff_imports import imports
    src = """import './first';
const page = <p title="it's ok">Don't forget
  {require('./second')} user's name</p>;
import './last';
"""
    files = {'first.js', 'second.js', 'last.js'}
    assert imports(path, src, files) == ([('first.js', 1), ('last.js', 4), ('second.js', 3)], False)
    assert imports(path, "<p>Don't {require(name)}</p>", files) == ([], True)
    # A closing JavaScript brace need not end a JSX expression.
    assert imports(path, "function f() {}\nimport './last'\n<div/>", files) == ([('last.js', 2)], False)


def test_js_regex_literals_are_inert_but_division_does_not_hide_imports():
    from app.handoff_imports import imports
    src = r"""const quotes = /['"]/g;
const escaped = /don't\/[a/]/i;
const example = /require('wrong')/;
const value = a / require('./divisor') / b;
import './next';
"""
    assert imports('entry.js', src, {'divisor.js', 'next.js'}) == (
        [('divisor.js', 4), ('next.js', 5)], False)
    assert imports('entry.ts', 'const text = /[\'"]/; import(name)', set()) == ([], True)
    assert imports('entry.ts', 'const ratio = obj.return / require(name) / b', set()) == ([], True)


def test_gearlab_dart_identifiers_nested_comments_and_raw_strings():
    from app.handoff_imports import imports
    src = """/* outer /* inner */
    import 'in_comment.dart';
    */
import r'data.dart';
void export() { parts.map((part) => part); }
"""
    assert imports('ui.dart', src, {'in_comment.dart', 'data.dart'}) == ([('data.dart', 4)], False)


def test_missing_absolute_python_module_below_local_package_is_partial():
    from app.handoff_imports import imports
    for stmt in ['from app.missing import x', 'import app.missing']:
        assert imports('main.py', stmt, {'app/__init__.py'}) == ([], True)


def test_python_package_initializer_does_not_depend_on_itself():
    from app.handoff_imports import imports
    assert imports('pkg/__init__.py', 'from . import ui', {'pkg/__init__.py', 'pkg/ui.py'}) == (
        [('pkg/ui.py', 1)], False)


def test_dotted_ts_stems_and_unresolved_from_clause():
    from app.handoff_imports import imports
    src = "import './repo.service';\nimport x from missing;"
    assert imports('main.ts', src, {'repo.service.ts'}) == ([('repo.service.ts', 1)], True)


@pytest.mark.parametrize('options', [
    b'{"baseUrl": ".", "paths": {"@/*": ["./src/*"]}}',
    b'{"baseUrl": "./src", "paths": {"@/*": ["*"]}}',
    b'{"paths": {"@/*": ["src/*"], "other/*": ["./other/*"]}}',
])
def test_tsconfig_aliases_record_config_and_target_line_evidence(options):
    from app.handoff_imports import imports
    src = """import { foo } from '@vendor/package';
import { cn } from '@/lib/utils';
export * from '@/button';
import './style.css'
"""
    config = ('web/tsconfig.json', b'{"compilerOptions":' + options + b'}')
    files = {config[0], 'web/src/button/index.tsx', 'web/src/lib/utils.ts',
             'web/src/projects/style.css', 'src/lib/utils.ts'}
    assert imports('web/src/projects/ui.tsx', src, files, 'web', tsconfig=config) == ([
        ('web/src/button/index.tsx', 3), ('web/src/lib/utils.ts', 2),
        ('web/src/projects/style.css', 4), ('web/tsconfig.json', 2), ('web/tsconfig.json', 3)], False)


@pytest.mark.parametrize('raw', [
    b'{"compilerOptions":{"paths":{"@/*":["./src/*"]}},}',
    b'{"compilerOptions":{"paths":{"@/*":["./src/*"]}},"other":NaN}',
    b'{"compilerOptions":{"paths":{"@/*":["./src/*"],"@/*":["./src/*"]}}}',
    b'{"compilerOptions":{"paths":{"@/*":["./src/*","./fallback/*"]}}}',
    b'{"compilerOptions":{"paths":{"@/*":["./src/*"],"@/button":["./elsewhere"]}}}',
    b'{"compilerOptions":{"baseUrl":"/","paths":{"@/*":["./src/*"]}}}',
    b'{"compilerOptions":{"baseUrl":"../web","paths":{"@/*":["./src/*"]}}}',
    b'{"compilerOptions":{"paths":{"@/*":["../web/src/*"]}}}',
    b'{"compilerOptions":{"paths":{"@/*":["./src/*"]}},"extends":"some-config"}',
    b'{"compilerOptions":{"paths":{"@/*":[{}]}}}',
    b'{"compilerOptions":[]}', b'{}', b'[]', b'\xff',
])
def test_invalid_or_unsupported_tsconfig_does_not_guess_aliases(raw):
    from app.handoff_imports import imports
    files = {'web/tsconfig.json', 'web/src/button.tsx'}
    config = ('web/tsconfig.json', raw)
    assert imports('web/index.ts', "import '@/button'", files, 'web', tsconfig=config) == ([], True)


def test_alias_requires_ancestor_config_and_cannot_escape_workspace():
    from app.handoff_imports import imports
    raw = b'{"compilerOptions":{"paths":{"@/*":["./src/*"]}}}'
    files = {'a/tsconfig.json', 'a/src/button.tsx', 'b/tsconfig.json', 'b/src/button.tsx'}
    for config in [None, ('a/tsconfig.json', raw)]:
        assert imports('b/x.ts', "import '@/button'", files, tsconfig=config) == ([], True)
    result, partial = imports('b/x.ts', "import '@/../../a/src/button'", files, 'b',
                              tsconfig=('b/tsconfig.json', raw))
    assert partial and ('a/src/button.tsx', 1) not in result


def test_python_src_layout_wildcard_and_dynamic_importlib():
    from app.handoff_imports import imports
    files = {'src/pkg/__init__.py', 'src/pkg/a.py', 'src/pkg/b.py', 'pkg/__init__.py', 'pkg/mod.py'}
    assert imports('src/pkg/a.py', 'from pkg import b\n', files) == (
        [('pkg/__init__.py', 1), ('src/pkg/__init__.py', 1), ('src/pkg/b.py', 1)], False)
    src_only = {'src/pkg/__init__.py', 'src/pkg/a.py', 'src/pkg/b.py'}
    assert imports('src/pkg/a.py', 'from pkg import b\n', src_only) == (
        [('src/pkg/__init__.py', 1), ('src/pkg/b.py', 1)], False)
    star_found, star_partial = imports('main.py', 'from pkg import *\n', {'pkg/__init__.py', 'pkg/mod.py'})
    assert star_found == [('pkg/__init__.py', 1)] and star_partial is True
    dyn_found, dyn_partial = imports(
        'main.py', "import importlib\nimportlib.import_module('pkg.mod')\n",
        {'main.py', 'pkg/__init__.py', 'pkg/mod.py'})
    assert dyn_found == [('pkg/mod.py', 2)] and dyn_partial is False
    unk_found, unk_partial = imports(
        'main.py', 'import importlib\nimportlib.import_module(name)\n',
        {'main.py', 'pkg/__init__.py', 'pkg/mod.py'})
    assert unk_found == [] and unk_partial is True


def test_dart_self_package_import_and_jsonc_tsconfig():
    from app.handoff_imports import imports
    dart_files = {'pubspec.yaml', 'lib/a.dart', 'lib/b.dart'}
    pubspec = ('pubspec.yaml', b'name: my_app\nversion: 1.0.0\n')
    assert imports('lib/a.dart', "import 'package:my_app/b.dart';\nimport 'package:gal/gal.dart';\n",
                   dart_files, pubspec=pubspec) == ([('lib/b.dart', 1), ('pubspec.yaml', 1)], False)
    assert imports('lib/a.dart', "import 'package:my_app/missing.dart';\n",
                   dart_files, pubspec=pubspec) == ([], True)

    jsonc = b'{\n  // path aliases\n  "compilerOptions": { /* comment */ "paths": { "@/*": ["./src/*"] } }\n}'
    ts_files = {'web/tsconfig.json', 'web/src/button.tsx'}
    assert imports('web/index.ts', "import '@/button'", ts_files, 'web',
                   tsconfig=('web/tsconfig.json', jsonc)) == (
        [('web/src/button.tsx', 1), ('web/tsconfig.json', 1)], False)
