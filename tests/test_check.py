"""The gradual checker: definite errors, possible errors (warnings), and silence on unknowns."""

from __future__ import annotations

import pytest

from sbml import parse_program
from sbml.check import binop_result, check_program
from sbml.cli import main
from sbml.diagnostics import render_all


def check(src: str) -> list[tuple[str, str]]:
    return [(d.severity, d.message) for d in check_program(parse_program(src))]


def body(stmts: str, result: str = "0") -> str:
    return "{ " + stmts + " } " + result + ";"


@pytest.mark.parametrize(
    ("stmts", "message"),
    [
        ("n = 1; s = 'a'; print(n + s);", "type error for +"),
        ("print('a' - 'b');", "type error for -"),
        ("print([1] * [2]);", "type error for *"),
        ("print(1 < 'a');", "type error for <"),
        ("print(1 andalso True);", "type error for andalso"),
        ("print(not 1);", "not on non-bool"),
        ("if (1) { }", "non-boolean condition in if"),
        ("while ('x') { }", "non-boolean condition in while"),
        ("x = 3; print(x[0]);", "indexed non-list/non-string"),
        ("xs = [1]; print(xs['a']);", "non-integer index"),
        ("s = 'abc'; s[0] = 'z';", "cannot assign through non-list index"),
        ("print(5 div 0);", "divide by zero"),
        ("print(5 mod 0);", "divide by zero"),
        ("print(nope);", "uninitialized variable nope"),
        ("t = nope(1);", "undefined function nope"),
        ("t = 3(1);", "value is not callable"),
    ],
)
def test_definite_errors(stmts: str, message: str) -> None:
    assert ("error", message) in check(body(stmts))


def test_arity_and_duplicate_functions() -> None:
    src = "fun f(a, b) = { } a; fun f() = { } 1; " + body("t = f(1);")
    got = check(src)
    assert ("error", "duplicate function f") in got
    src = "fun g(a, b) = { } a; " + body("t = g(1, 2, 3);")
    assert ("error", "wrong number of arguments to g (expected 2, got 3)") in check(src)


@pytest.mark.parametrize(
    "stmts",
    [
        "x = 1; print(x + 2 * 3 - 4 div 2 mod 3 ^ 2);",
        "print('ab' + 'cd'); print('ab' * 3); print([1] + [2]); print([1] * 2);",
        "print(1 < 2 andalso 'a' < 'b' orelse [1] == [1]);",
        "xs = [1, 2, 3]; xs[0] = 9; print(xs[1] + 1); print('abc'[1] + 'x');",
        "i = 0; while (i < 3) { i = i + 1; } print(i);",
        "f = fn(a) => a + 1; print(f(1)); print(f('x'));",  # unknown parameter types stay silent
        "x = 1; x = 'now a string'; print(x + x);",  # two assignments: type is unknown
        "x = 1; fun g() = { x = 'shadow'; } x; print(x + 1);",  # assigned in two scopes: unknown
        "print(1 == 'a'); print([1] != 2);",  # (in)equality accepts anything
    ],
)
def test_valid_code_gets_no_diagnostics(stmts: str) -> None:
    assert check(body(stmts)) == []


def test_unknowns_are_never_reported_gradual_typing() -> None:
    src = "fun add(a, b) = { } a + b;\n" + body(
        "print(add(1, 2)); print(add('x', 'y'));"
    )
    assert check(src) == []


def test_possible_errors_are_warnings_not_errors() -> None:
    src = "{ c = 1; if (c < 2) { v = 'a'; } else { v = 3; } print(v + 1); } 0;"
    got = check(src)
    assert got == [] or all(
        sev == "warning" for sev, _ in got
    )  # v has two assignments: unknown


def test_legacy_quirks_are_flagged_as_warnings() -> None:
    got = check(body("print(True + 1); print(2 ^ -1);"))
    assert ("warning", "bool used as int") in got
    assert ("warning", "negative exponent yields a float, not an int") in got
    assert all(sev == "warning" for sev, _ in got)


def test_scoping_rules_drive_uninitialized_detection() -> None:
    # main variables are invisible to top-level functions (baseline isolation) ...
    assert ("error", "uninitialized variable x") in check(
        "fun g() = { } x; " + body("x = 1; t = g();")
    )
    # ... but closures see their enclosing scope, even for names assigned later.
    ok = "fun mk() = { fun get() = { } n; n = 5; } get;\n" + body(
        "g = mk(); print(g());"
    )
    assert check(ok) == []
    assert check(body("f = fn() => later; later = 1; print(f());")) == []


def test_flow_insensitive_types_do_not_invent_errors_for_loops() -> None:
    src = body(
        "a = 0; b = 1; i = 0; while (i < 10) { t = a + b; a = b; b = t; i = i + 1; } print(a);"
    )
    assert check(src) == []


def test_binop_result_table() -> None:
    assert binop_result("+", "int", "bool") == "int"
    assert binop_result("+", "str", "int") is None
    assert binop_result("*", "list", "int") == "list"
    assert binop_result("*", "int", "list") is None
    assert binop_result("<", "str", "str") == "bool"
    assert binop_result("==", "fn", "int") == "bool"
    assert binop_result("andalso", "bool", "bool") == "bool"


def test_diagnostics_carry_spans_and_notes_and_render_with_carets() -> None:
    (d,) = check_program(parse_program("{ print(1 + 'a'); } 0;"))
    assert d.span is not None and d.span.text() == "1 + 'a'"
    assert d.notes == ["left is int, right is str"]
    assert "^^^^^^^" in render_all([d])


def test_cli_check_exit_codes(capsys, tmp_path) -> None:  # type: ignore[no-untyped-def]
    bad, ok, warn = tmp_path / "bad.sbml", tmp_path / "ok.sbml", tmp_path / "warn.sbml"
    bad.write_text("{ print(1 + 'a'); } 0;")
    ok.write_text("{ print(1 + 2); } 0;")
    warn.write_text("{ print(True + 1); } 0;")
    assert main(["--check", str(ok)]) == 0
    assert main(["--check", str(warn)]) == 0  # warnings alone do not fail the check
    assert main(["--check", str(bad)]) == 1
    err = capsys.readouterr().err
    assert (
        "error[type]: type error for +" in err
        and "warning[type]: bool used as int" in err
    )


def test_check_does_not_run_the_program(capsys, tmp_path) -> None:  # type: ignore[no-untyped-def]
    p = tmp_path / "p.sbml"
    p.write_text("{ print('side effect'); } 0;")
    assert main(["--check", str(p)]) == 0
    assert capsys.readouterr().out == ""
