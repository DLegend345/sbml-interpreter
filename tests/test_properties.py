"""Property-based tests for the parser, the precedence table, and the whole pipeline.

Uses Hypothesis when it is installed (``pip install -e .[dev]``) and falls back to a
deterministic seeded loop otherwise, so the properties always run -- in CI and on a bare
checkout alike.  Every property takes a ``random.Random``-like source, so both modes share
one generator.
"""

from __future__ import annotations

import functools
import os
import random
from collections.abc import Callable
from typing import Any

import pytest

from sbml import SBMLError, SBMLSyntaxError, parse_program
from sbml.check import check_program
from sbml.diagnostics import render_all
from sbml.lexer import tokenize
from sbml.nodes import (
    BinaryNode,
    BooleanNode,
    FunctionCallNode,
    IndexNode,
    LambdaNode,
    ListNode,
    Node,
    NumberNode,
    UnaryNode,
    VarNode,
)
from sbml.parser import parse
from sbml.unparse import expr as unparse_expr
from sbml.unparse import unparse

from .gen import SOUP, Gen, gen_program
from .helpers import execute

try:
    if os.environ.get("SBML_NO_HYPOTHESIS"):  # CI runs the suite both ways
        raise ImportError("hypothesis disabled by SBML_NO_HYPOTHESIS")
    from hypothesis import HealthCheck, given, settings
    from hypothesis import strategies as st

    HAVE_HYPOTHESIS = True
except ImportError:  # pragma: no cover - exercised when hypothesis is absent
    HAVE_HYPOTHESIS = False

FALLBACK_EXAMPLES = 150


def prop(fn: Callable[[Any], None]) -> Any:
    """Run ``fn(rng)`` under Hypothesis if available, else over fixed seeds."""
    if HAVE_HYPOTHESIS:
        wrapped = given(st.randoms(use_true_random=False))(fn)
        return settings(
            max_examples=200, deadline=None, suppress_health_check=list(HealthCheck)
        )(wrapped)

    @functools.wraps(fn)
    def run_seed(seed: int) -> None:
        fn(random.Random(seed))

    # ``wraps`` copies ``__wrapped__``, which would make pytest look for an ``rng`` fixture.
    del run_seed.__wrapped__
    return pytest.mark.parametrize("seed", range(FALLBACK_EXAMPLES))(run_seed)


# ---------------------------------------------------------------- expression trees
BIN_PREC = {
    "orelse": 1,
    "andalso": 2,
    "<": 3,
    "<=": 3,
    "==": 3,
    "!=": 3,
    ">=": 3,
    ">": 3,
    "+": 4,
    "-": 4,
    "*": 5,
    "/": 5,
    "div": 5,
    "mod": 5,
    "^": 6,
}
NONASSOC = {3}
RIGHT_ASSOC = {6}
PREFIX_PREC, ATOM_PREC = 7, 9


def random_tree(rng: Any, depth: int) -> Node:
    if depth <= 0 or rng.random() < 0.2:
        return rng.choice(
            [
                lambda: NumberNode(rng.randint(-9, 99)),
                lambda: VarNode(rng.choice("abc")),
                lambda: BooleanNode(rng.random() < 0.5),
            ]
        )()
    k = rng.random()
    if k < 0.62:
        return BinaryNode(
            rng.choice(sorted(BIN_PREC)),
            random_tree(rng, depth - 1),
            random_tree(rng, depth - 1),
        )
    if k < 0.72:
        return UnaryNode("not", random_tree(rng, depth - 1))
    if k < 0.82:
        return IndexNode(random_tree(rng, depth - 1), random_tree(rng, depth - 1))
    if k < 0.9:
        return FunctionCallNode(
            VarNode("f"),
            tuple(random_tree(rng, depth - 1) for _ in range(rng.randint(0, 2))),
        )
    if k < 0.95:
        return ListNode(
            tuple(random_tree(rng, depth - 1) for _ in range(rng.randint(0, 3)))
        )
    return LambdaNode(("x",), random_tree(rng, depth - 1))


def prec(n: Node) -> int:
    if isinstance(n, BinaryNode):
        return BIN_PREC[n.op]
    if isinstance(n, UnaryNode):
        return PREFIX_PREC
    if isinstance(n, LambdaNode):
        return 0
    return ATOM_PREC


def minimal(n: Node) -> str:
    """Print ``n`` with the *fewest* parentheses the conventional precedence table allows."""

    def wrap(child: Node, need: bool) -> str:
        return f"({minimal(child)})" if need else minimal(child)

    if isinstance(n, BinaryNode):
        p = BIN_PREC[n.op]
        left_paren = prec(n.l) < p or (
            prec(n.l) == p and (p in NONASSOC or p in RIGHT_ASSOC)
        )
        right_paren = prec(n.r) < p or (
            prec(n.r) == p and (p in NONASSOC or p not in RIGHT_ASSOC)
        )
        return f"{wrap(n.l, left_paren)} {n.op} {wrap(n.r, right_paren)}"
    if isinstance(n, UnaryNode):
        return f"not {wrap(n.val, prec(n.val) < ATOM_PREC)}"
    if isinstance(n, IndexNode):
        return f"{wrap(n.base, prec(n.base) < ATOM_PREC)}[{minimal(n.idx)}]"
    if isinstance(n, FunctionCallNode):
        return f"f({', '.join(minimal(a) for a in n.args)})"
    if isinstance(n, ListNode):
        return "[" + ", ".join(minimal(i) for i in n.items) + "]"
    if isinstance(n, LambdaNode):
        return f"fn(x) => {minimal(n.body)}"
    return (
        unparse_expr(n).strip("()")
        if isinstance(n, NumberNode) and n.x < 0
        else unparse_expr(n)
    )


def parse_expr(text: str) -> Node:
    result: Node = parse(text, "<prop>", entry="expr")
    return result


@prop
def test_minimal_parenthesisation_parses_back_to_the_same_tree(rng: Any) -> None:
    tree = random_tree(rng, 5)
    text = minimal(tree)
    assert parse_expr(text) == tree, text


@prop
def test_full_parenthesisation_is_precedence_independent(rng: Any) -> None:
    tree = random_tree(rng, 5)
    assert parse_expr(unparse_expr(tree)) == tree


@prop
def test_adding_redundant_parentheses_never_changes_the_tree(rng: Any) -> None:
    tree = random_tree(rng, 4)
    text = minimal(tree)
    assert parse_expr(f"(({text}))") == parse_expr(text)


@prop
def test_left_associativity_of_additive_and_multiplicative_chains(rng: Any) -> None:
    ops = [rng.choice(["+", "-"]) for _ in range(rng.randint(2, 6))]
    text = "1" + "".join(f" {o} {i + 2}" for i, o in enumerate(ops))
    tree = parse_expr(text)
    for o in reversed(
        ops
    ):  # the *last* operator must be the root of a left-leaning chain
        assert (
            isinstance(tree, BinaryNode)
            and tree.op == o
            and isinstance(tree.r, NumberNode)
        )
        tree = tree.l
    assert tree == NumberNode(1)


@prop
def test_power_is_right_associative_and_binds_tighter_than_times(rng: Any) -> None:
    n = rng.randint(2, 5)
    tree = parse_expr(" ^ ".join(str(i + 1) for i in range(n)))
    for i in range(n - 1):
        assert (
            isinstance(tree, BinaryNode)
            and tree.op == "^"
            and tree.l == NumberNode(i + 1)
        )
        tree = tree.r
    mixed = parse_expr("1 * 2 ^ 3 * 4")
    assert mixed == BinaryNode(
        "*",
        BinaryNode("*", NumberNode(1), BinaryNode("^", NumberNode(2), NumberNode(3))),
        NumberNode(4),
    )


# ---------------------------------------------------------------- whole programs
@prop
def test_unparse_then_parse_is_the_identity_on_programs(rng: Any) -> None:
    program = parse_program(Gen(rng, closures=rng.random() < 0.5).program())
    assert parse_program(unparse(program)) == program


@prop
def test_valid_programs_never_crash_the_pipeline(rng: Any) -> None:
    src = gen_program(rng, closures=True)
    program = parse_program(src)
    check_program(program)  # the checker may report anything, but must never raise
    for backend in ("ast", "vm"):
        _, err, _ = execute(src, backend)
        assert err is None or isinstance(err, SBMLError)


@prop
def test_checker_reports_no_errors_on_well_typed_programs(rng: Any) -> None:
    """Soundness of the *error* severity: programs built without ill-typed pieces are clean."""
    src = Gen(rng, closures=True, wild=0.0).program()
    errors = [d for d in check_program(parse_program(src)) if d.severity == "error"]
    assert not errors, (src, [d.message for d in errors])


# ---------------------------------------------------------------- robustness
def mutate(rng: Any, src: str) -> str:
    toks = src.split()
    for _ in range(rng.randint(1, 4)):
        k = rng.random()
        if toks and k < 0.4:
            del toks[rng.randrange(len(toks))]
        elif toks and k < 0.7:
            toks[rng.randrange(len(toks))] = rng.choice(SOUP + ["@", "'", "#", "=>"])
        else:
            toks.insert(rng.randrange(len(toks) + 1), rng.choice(SOUP))
    return " ".join(toks)


@prop
def test_garbage_input_only_ever_raises_a_syntax_error_with_valid_spans(
    rng: Any,
) -> None:
    src = (
        mutate(rng, gen_program(rng, closures=True))
        if rng.random() < 0.7
        else (
            "{ "
            + " ".join(rng.choice(SOUP) for _ in range(rng.randint(0, 16)))
            + " } 0;"
        )
    )
    toks, _ = tokenize(src)  # the lexer itself must never raise
    assert all(0 <= t.span.start <= t.span.end <= len(src) for t in toks)
    try:
        parse_program(src)
    except SBMLSyntaxError as e:
        assert 1 <= len(e.diagnostics) <= 10
        for d in e.diagnostics:
            assert d.span is not None and 0 <= d.span.start <= d.span.end <= len(src)
        text = render_all(e.diagnostics)  # rendering must not raise either
        assert "error[syntax]" in text and "^" in text


@prop
def test_optimizer_preserves_behaviour_on_random_programs(rng: Any) -> None:
    src = gen_program(rng, closures=rng.random() < 0.5)
    a = execute(src, "ast")
    b = execute(src, "ast", optimize=True)
    assert (a[0], a[2], a[1] and a[1].message) == (b[0], b[2], b[1] and b[1].message), (
        src
    )
