"""Optimizer: each pass does its job, and none of them changes observable behaviour."""

from __future__ import annotations

import pytest

from sbml import parse_program
from sbml.nodes import (
    BinaryNode,
    BlockNode,
    BooleanNode,
    CseStoreNode,
    NumberNode,
    PrintNode,
    StringNode,
)
from sbml.opt import Optimizer, optimize
from sbml.unparse import unparse

from .helpers import BACKENDS, execute


def opt(src: str, passes: tuple[str, ...] = ("fold", "dead", "cse")):
    return optimize(parse_program(src), passes)


def printed_exprs(program) -> list:  # type: ignore[no-untyped-def]
    return [s.expr for s in program.main_block.stmts if isinstance(s, PrintNode)]


# ---------------------------------------------------------------- constant folding
def test_folds_arithmetic_comparisons_strings_and_booleans() -> None:
    p = opt(
        "{ print(2 * 3 + 4); print(1 < 2 andalso True); print('a' + 'b'); print(not False); print('abc'[1]); } 0;"
    )
    assert printed_exprs(p) == [
        NumberNode(10),
        BooleanNode(True),
        StringNode("ab"),
        BooleanNode(True),
        StringNode("b"),
    ]


def test_fold_respects_the_chosen_precedence_table_because_it_works_on_the_tree() -> (
    None
):
    legacy = optimize(parse_program("{ print(1 + 2 * 3); } 0;", legacy=True))
    assert printed_exprs(legacy) == [NumberNode(9)]
    assert printed_exprs(opt("{ print(1 + 2 * 3); } 0;")) == [NumberNode(7)]


@pytest.mark.parametrize(
    "expr",
    [
        "1 div 0",
        "1 mod 0",
        "'a' + 1",
        "1 < 'a'",
        "'abc'[9]",
        "not 1",
        "2 ^ -1",
        "[1] + [2]",
    ],
)
def test_folding_never_removes_a_runtime_error_or_changes_a_float(expr: str) -> None:
    src = f"{{ print({expr}); }} 0;"
    folded = isinstance(
        printed_exprs(opt(src))[0], (NumberNode, StringNode, BooleanNode)
    )
    assert not folded  # every case either errors or yields a non-literal (float / list)
    for backend in BACKENDS:
        base, got = execute(src, backend), execute(src, backend, optimize=True)
        assert base[0] == got[0]
        assert (base[1] and (base[1].message, base[1].span)) == (
            got[1] and (got[1].message, got[1].span)
        )


def test_short_circuit_with_constant_left_side_drops_the_right_side() -> None:
    p = opt("{ print(False andalso (1 div 0 == 0)); print(True orelse f(1)); } 0;")
    assert printed_exprs(p) == [BooleanNode(False), BooleanNode(True)]


def test_huge_constants_are_not_folded_into_the_program() -> None:
    (e,) = printed_exprs(opt("{ print(2 ^ 100000); } 0;"))
    assert isinstance(e, BinaryNode)
    (e,) = printed_exprs(opt("{ print('ab' * 100000); } 0;"))
    assert isinstance(e, BinaryNode)


# ---------------------------------------------------------------- dead branches
def test_if_on_a_literal_keeps_only_the_live_branch() -> None:
    p = opt(
        "{ if (1 < 2) { print('yes'); } else { print('no'); } if (2 < 1) { print('x'); } } 0;"
    )
    assert unparse(p).count("print") == 1 and '"yes"' in unparse(p)


def test_while_false_disappears_and_while_true_stays() -> None:
    p = opt("{ while (1 > 2) { print(1); } i = 0; while (True) { i = i + 1; } } 0;")
    kinds = [type(s).__name__ for s in p.main_block.stmts]
    assert kinds == ["AssignNode", "WhileNode"]


def test_nested_blocks_are_flattened() -> None:
    p = opt("{ x = 1; { y = 2; { z = 3; } } print(x + y + z); } 0;")
    assert (
        all(not isinstance(s, BlockNode) for s in p.main_block.stmts)
        and len(p.main_block.stmts) == 4
    )


def test_dead_code_pass_alone() -> None:
    o = Optimizer(("dead",))
    o.run(parse_program("{ if (True) { x = 1; } } 0;"))
    assert o.stats["dead_branches"] == 1 and o.stats["folded"] == 0


def test_unknown_pass_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown optimization pass"):
        Optimizer(("magic",))


# ---------------------------------------------------------------- CSE
def count_stores(p) -> int:  # type: ignore[no-untyped-def]
    def walk(n) -> int:  # type: ignore[no-untyped-def]
        return isinstance(n, CseStoreNode) + sum(walk(c) for c in n.children())

    return walk(p)


def test_cse_shares_a_repeated_pure_subexpression_once() -> None:
    p = opt("{ a = 3; b = 4; print((a * b + 1) * (a * b + 1)); } 0;", ("cse",))
    assert count_stores(p) == 1
    assert unparse(p).count("a * b") == 1


def test_cse_picks_the_largest_repeat_first_then_the_inner_one() -> None:
    p = opt(
        "{ a = 1; b = 2; print(((a + b) * 2) + ((a + b) * 2) + (a + b)); } 0;", ("cse",)
    )
    assert count_stores(p) == 2
    assert (
        execute(
            "{ a = 1; b = 2; print(((a + b) * 2) + ((a + b) * 2) + (a + b)); } 0;",
            "ast",
            optimize=True,
        )[0]
        == "15\n"
    )


def test_cse_never_crosses_a_call_that_could_mutate_a_captured_variable() -> None:
    src = (
        "{ n = 1; bump = fn() => 0; fun inc() = { n = n + 1; } n;\n"
        "  print((n + 1) * 10 + inc() + (n + 1)); } 0;"
    )
    assert count_stores(opt(src, ("cse",))) == 0
    for backend in BACKENDS:
        assert execute(src, backend, optimize=True)[0] == execute(src, backend)[0]


def test_cse_ignores_occurrences_that_may_not_run() -> None:
    src = "{ a = 1; b = 2; print(False andalso (a + b) * (a + b) > 0); } 0;"
    assert (
        count_stores(opt(src, ("cse",))) == 0
    )  # right operand of andalso is conditional
    src = "{ a = 1; b = 2; print((a + b > 0) andalso (a + b) * (a + b) > 0); } 0;"
    assert count_stores(opt(src, ("cse",))) == 0  # only one *unconditional* occurrence
    assert execute(src, "vm", optimize=True)[0] == "True\n"


def test_cse_keeps_error_order_the_first_failure_still_wins() -> None:
    src = "{ s = 'a'; print((s + 1) * 2 + (s + 1) + (1 div 0)); } 0;"
    base, got = execute(src, "ast"), execute(src, "ast", optimize=True)
    assert base[1].message == got[1].message == "type error for +"
    assert base[1].span == got[1].span


def test_cse_does_not_share_list_literals_which_are_reference_values() -> None:
    src = "{ a = [1]; b = [1]; a[0] = 9; print(b); } 0;"
    assert execute(src, "ast", optimize=True)[0] == "[1]\n"


@pytest.mark.parametrize("backend", BACKENDS)
def test_cse_temporaries_are_visible_to_both_backends_and_do_not_clash(
    backend: str,
) -> None:
    src = (
        "fun f(a) = { } (a + 1) * (a + 1);\n"
        "{ x = 2; y = (x * x) + (x * x); z = (x - 1) * (x - 1); print(y); print(z); print(f(3)); } f(1) + f(2);"
    )
    assert execute(src, backend, optimize=True)[:1] == execute(src, "ast")[:1]
    assert execute(src, backend, optimize=True)[2] == 13


def test_optimization_is_stable_after_one_run() -> None:
    src = "{ a = 1; b = 2; print((a + b) * (a + b)); if (1 < 2) { print(2 * 3); } } 0;"
    once = opt(src)
    assert optimize(once, ("fold", "dead")) == once
