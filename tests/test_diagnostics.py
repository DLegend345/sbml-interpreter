"""Spans on tokens and nodes, and caret-snippet rendering of syntax/runtime errors."""

from __future__ import annotations

import random

import pytest

from sbml import SBMLSyntaxError, parse_program
from sbml.diagnostics import render, render_all
from sbml.lexer import tokenize
from sbml.nodes import (
    AssignNode,
    BinaryNode,
    FunctionCallNode,
    FunctionDefNode,
    LambdaNode,
    Node,
    ProgramNode,
)

from .gen import gen_program
from .helpers import error


def syntax_errors(src: str, name: str = "t.sbml"):
    with pytest.raises(SBMLSyntaxError) as ei:
        parse_program(src, name)
    return ei.value.diagnostics


def find(node: Node, cls: type) -> Node:
    if isinstance(node, cls):
        return node
    for ch in node.children():
        try:
            return find(ch, cls)
        except LookupError:
            continue
    raise LookupError(cls.__name__)


# ---------------------------------------------------------------- tokens
def test_tokens_carry_line_and_column() -> None:
    toks, diags = tokenize("x = 1;\n  print(x);\n")
    assert not diags
    assert [(t.type, t.span.line, t.span.col) for t in toks[:3]] == [
        ("ID", 1, 1),
        ("ASSIGN", 1, 3),
        ("NUMBER", 1, 5),
    ]
    pr = next(t for t in toks if t.type == "PRINT")
    assert (pr.span.line, pr.span.col) == (2, 3)


def test_fused_negative_literal_spans_both_characters() -> None:
    toks, _ = tokenize("x = -42;")
    num = next(t for t in toks if t.type == "NUMBER")
    assert (num.value, num.span.text()) == (-42, "-42")


def test_comments_are_skipped_but_spans_stay_right() -> None:
    toks, _ = tokenize("# hi\nx # trailing\n")
    assert [(t.type, t.span.line) for t in toks] == [("ID", 2)]


# ---------------------------------------------------------------- node spans
def test_node_spans_cover_their_source_text() -> None:
    src = "fun f(a) = { t = a; } t;\n{ y = f(1 + 2); z = fn(q) => q; } y;"
    prog = parse_program(src)
    assert isinstance(prog, ProgramNode)
    assert find(prog, FunctionDefNode).span.text() == "fun f(a) = { t = a; } t;"
    assert find(prog.main_block, AssignNode).span.text() == "y = f(1 + 2);"
    assert find(prog, BinaryNode).span.text() == "1 + 2"
    assert find(prog.main_block, FunctionCallNode).span.text() == "f(1 + 2)"
    assert find(prog, LambdaNode).span.text() == "fn(q) => q"
    assert (prog.main_block.span.line, prog.main_expr.span.text()) == (2, "y")


def walk(n: Node):
    yield n
    for ch in n.children():
        yield from walk(ch)


@pytest.mark.parametrize("seed", range(60))
def test_every_node_has_a_span_nested_in_its_parent(seed: int) -> None:
    src = gen_program(random.Random(seed), closures=True)
    prog = parse_program(src)
    for parent in walk(prog):
        assert parent.span is not None, parent
        assert 0 <= parent.span.start <= parent.span.end <= len(src)
        for ch in parent.children():
            assert ch.span is not None, ch
            assert (
                parent.span.start <= ch.span.start and ch.span.end <= parent.span.end
            ), (
                parent,
                ch,
            )


# ---------------------------------------------------------------- syntax diagnostics
def test_syntax_error_snippet_with_carets() -> None:
    (d,) = syntax_errors("{ print(1 +); } 0;")
    assert render(d).splitlines() == [
        "error[syntax]: unexpected ')'",
        " --> t.sbml:1:12",
        "  |",
        "1 | { print(1 +); } 0;",
        "  |            ^",
    ]


def test_recovery_reports_several_errors_in_one_pass() -> None:
    ds = syntax_errors("{\n  x = ;\n  print(1);\n  y = (2 +;\n  print(2) \n} 0;")
    assert [(d.span.line, d.span.col) for d in ds] == [(2, 7), (4, 11), (5, 11)]
    assert all(d.severity == "error" for d in ds)


def test_missing_semicolon_points_just_past_the_previous_token() -> None:
    (d, *_) = syntax_errors("{ print(1) } 0;")
    assert d.message == "expected ';'"
    assert (d.span.line, d.span.col) == (1, 11)  # right after `print(1)`
    assert d.notes == ["found '}' instead"]


def test_missing_semicolon_at_a_line_break_is_reported_on_the_line_that_needs_it() -> (
    None
):
    (d,) = syntax_errors("{\n  x = 1\n  y = 2;\n} 0;")
    assert (d.message, d.span.line, d.span.col) == ("expected ';'", 2, 8)
    text = render(d)
    assert "2 |   x = 1" in text and "found identifier y instead" in text


def test_a_stray_token_mid_statement_keeps_the_plain_message() -> None:
    (d, *_) = syntax_errors("{ x = 1 2; } 0;")
    assert d.message == "unexpected number 2"
    assert d.span.col == 9


def test_unexpected_end_of_input_points_at_the_last_token() -> None:
    (d,) = syntax_errors("{ print(1);\n")
    assert d.message == "unexpected end of input"
    assert (d.span.line, d.span.col) == (1, 12)


def test_lexical_errors() -> None:
    (d,) = syntax_errors("{ x = 1 @ 2; } 0;")
    assert (d.message, d.span.col) == ("unexpected character '@'", 9)
    (d,) = syntax_errors("{ x = 'abc; } 0;")
    assert d.message == "unterminated string literal" and d.span.col == 7


def test_caret_alignment_with_tabs_and_wide_spans() -> None:
    (d,) = syntax_errors("{\n\tx = 1 @;\n} 0;")
    lines = render(d).splitlines()
    assert lines[3] == "2 | \tx = 1 @;"
    assert lines[4] == "  | \t      ^"  # tab preserved in the padding so carets line up


def test_runtime_error_rendering_includes_caret_and_frames() -> None:
    src = "fun inner(n) = { } 1 div n;\nfun outer(n) = { } inner(n - 1);\n{ print(outer(1)); } 0;\n"
    text = render(error(src).diagnostic())
    assert "error[runtime]: divide by zero" in text
    assert "1 | fun inner(n) = { } 1 div n;" in text
    assert "^^^^^^^" in text
    assert "= in function `inner` (called at <test>:2:" in text
    assert "= in function `outer` (called at <test>:3:" in text


def test_render_all_summarises() -> None:
    ds = syntax_errors("{ x = ; y = ; } 0;")
    assert render_all(ds).splitlines()[-1] == "2 errors"


def test_diagnostics_are_capped() -> None:
    src = "{ " + "x = ; " * 30 + "} 0;"
    assert len(syntax_errors(src)) <= 10
