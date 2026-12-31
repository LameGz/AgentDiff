"""Python review hints are optional. Ambiguity must retain the file-level review."""
import pytest


TWO = b"""\
def refund(amount):
    return amount - 1

def receipt(order):
    return str(order)
"""


def test_change_with_two_independent_functions():
    from app.handoff_symbols import changed_symbols
    assert changed_symbols(TWO, TWO.replace(b'- 1', b'- 2')) == {'refund'}
    assert changed_symbols(TWO, TWO.replace(b'str(order)', b'f"ID-{order}"')) == {'receipt'}
    both = TWO.replace(b'- 1', b'- 2').replace(b'str(order)', b'repr(order)')
    assert changed_symbols(TWO, both) == {'refund', 'receipt'}


def test_static_callers_include_async_and_cycles_but_not_quoted_names():
    from app.handoff_symbols import changed_symbols
    before = b"""\
from __future__ import annotations

def inner(n: int) -> int:
    return wrapper(n - 1) if n else 2

def wrapper(n=0):
    return inner(n)

async def render(n):
    return wrapper(n)

def callback():
    return render

def unrelated():
    return "inner(n)"
"""
    assert changed_symbols(before, before.replace(b'else 2', b'else 3')) == {
        'inner', 'wrapper', 'render', 'callback'}
    assert changed_symbols(before, before.replace(b'return wrapper(n)\n', b'return wrapper(n + 1)\n')) == {
        'render', 'callback'}


@pytest.mark.parametrize('after', [
    TWO,
    b'# formatting only\n' + TWO,
    TWO.replace(b'refund', b'refund_v2'),
    TWO.split(b'\ndef receipt')[0],
    TWO + b'\ndef extra(): return 1',
    TWO.replace(b'def refund', b'async def refund'),
    TWO.replace(b'refund(amount)', b'refund(amount, fee=1)'),
    TWO.replace(b'refund(amount)', b'refund(amount: int)'),
    TWO.replace(b'amount - 1', b'await other()'),
    TWO.replace(b'amount - 1', b'('),
    TWO + b'\nprint("changed")',
    b'\xff' + TWO,
])
def test_only_an_explainable_body_change_is_narrowed(after):
    from app.handoff_symbols import changed_symbols
    assert changed_symbols(TWO, after) is None
    assert changed_symbols(after, TWO) is None


@pytest.mark.parametrize('prefix', [
    b'@cached\n',
    b'def extra(x=setup()): return x\n',
    b'from dependency import *\n',
    b'import hooks\nhooks.register()\n',
    b'cache = build_cache()\n',
    b'def caller(): return globals()["refund"](2)\n',
    b'def caller(): return getattr(module, "refund")(2)\n',
    b'def caller(): return module.__dict__["refund"]\n',
    b'def caller():\n    global cache\n    cache = 1\n',
    b'def refund(): pass\n',
    b'class Pricing:\n    def apply(self): return refund(2)\n',
])
def test_uncertain_module_is_never_narrowed_even_for_a_local_edit(prefix):
    from app.handoff_symbols import changed_symbols
    assert changed_symbols(prefix + TWO, prefix + TWO.replace(b'- 1', b'- 2')) is None


def test_base_module_and_signature_must_be_stable():
    from app.handoff_symbols import changed_symbols
    base = b'RATE = 3\n' + TWO.replace(b'refund(amount)', b'refund(amount=30)')
    changed = base.replace(b'- 1', b'- 2')
    assert changed_symbols(base, changed) == {'refund'}
    for variant in (changed.replace(b'RATE = 3', b'RATE = 4'),
                    changed.replace(b'amount=30', b'amount=31'),
                    changed.replace(b'RATE = 3', b'import time')):
        assert changed_symbols(base, variant) is None


def test_imported_names_are_original_names_at_the_statement_start():
    from app.handoff_symbols import imported_symbols
    source = b"""\
import os
from .payment import (
    refund as settle,
    receipt,
)
from .payment import audit
print(settle(10))
"""
    assert imported_symbols(source, 2) == {'refund', 'receipt'}
    assert imported_symbols(source, 6) == {'audit'}
    for line in [0, 1, 3, 7, 8, True]:
        assert imported_symbols(source, line) is None


@pytest.mark.parametrize('source', [
    b'import payment as tx',
    b'from . import payment',
    b'from payment import *',
    b'from payment import receipt; from another import other',
    b'from payment import receipt\nfrom payment import *',
    b'from payment import receipt\nimport payment as tx',
    b'from payment import receipt\nimport payment.cli\npayment.refund(2)',
    b'from pkg.payment import receipt\nimport pkg.ui\npkg.payment.refund(2)',
    b'from pkg.payment import receipt\nfrom pkg import payment as tx',
    b'from payment import receipt\ngetattr(tx, name)',
    b'from payment import receipt\nget = globals',
    b'from payment import receipt\nimport importlib\nimportlib.import_module(name)',
    b'from payment import receipt\nfrom importlib import import_module as load\nload(name)',
    b'from payment import receipt\nexec(source)',
    b'from payment import receipt\n__import__("payment")',
    b'from payment import receipt\nprint(',
    b'from payment import receipt\nreturn 1',
    b'from payment import receipt\n\xff',
])
def test_broad_dynamic_or_invalid_imports_are_uncertain(source):
    from app.handoff_symbols import imported_symbols
    assert imported_symbols(source, 1) is None


def test_pure_module_constants_regex_and_main_guard_still_narrow_safely():
    from app.handoff_symbols import changed_symbols
    before = b"""\
import re

MAX_BYTES: int = 32 * 1024
FLAGS = frozenset({'a', 'b'})
PAT = re.compile(r'[a-z]+', re.I)

def parse(text):
    return PAT.findall(text)

def format_out(items):
    return ','.join(items)

if __name__ == '__main__':
    print(parse('hi'))
"""
    after = before.replace(b'PAT.findall(text)', b'PAT.findall(text.strip())')
    assert changed_symbols(before, after) == {'parse'}
    assert changed_symbols(before, before.replace(b'32 * 1024', b'64 * 1024')) is None
