"""Language semantics, run on every available backend."""

from __future__ import annotations

import pytest

from .helpers import BACKENDS, error, out

pytestmark = pytest.mark.parametrize("backend", BACKENDS)


def prog(body: str, result: str = "0") -> str:
    return "{ " + body + " } " + result + ";"


# ---------------------------------------------------------------- precedence (conventional)
@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("1 + 2 * 3", "7"),
        ("2 * 3 + 1", "7"),
        ("(1 + 2) * 3", "9"),
        ("2 * 3 ^ 2", "18"),
        ("2 ^ 3 ^ 2", "512"),
        ("10 - 2 - 3", "5"),
        ("100 div 5 div 2", "10"),
        ("7 mod 4 * 2", "6"),
        ("1 < 2 andalso 2 < 3", "True"),
        ("False andalso True orelse True", "True"),
        ("True orelse False andalso False", "True"),
        ("not True orelse True", "True"),
        ("not False == False", "False"),
        ("2 + 3 < 6", "True"),
        ("1 + 2 * 3 == 7", "True"),
    ],
)
def test_conventional_precedence(backend: str, expr: str, expected: str) -> None:
    assert out(prog(f"print({expr});"), backend).strip() == expected


def test_index_and_call_bind_tightest(backend: str) -> None:
    src = "fun f(n) = { } n * 2; " + prog(
        "xs = [1, 2, 3]; print(1 + xs[1]); print(0 - xs[0] + 5); print(2 * f(3) + 1);"
    )
    assert out(src, backend).split() == ["3", "4", "13"]


def test_minus_lexing(backend: str) -> None:
    body = "x = 3; print(x-1); print(x -1); print(x - 1); print(-2 ^ 2); print(2--3); print((4)-1);"
    assert out(prog(body), backend).split() == ["2", "2", "2", "4", "5", "3"]


# ---------------------------------------------------------------- values and operators
def test_value_semantics_and_aliasing(backend: str) -> None:
    body = "a = [1, 2]; b = a; b[0] = 9; print(a); c = a + [3]; c[1] = 7; print(a); print(c);"
    assert out(prog(body), backend).splitlines() == ["[9, 2]", "[9, 2]", "[9, 7, 3]"]


def test_strings_and_lists(backend: str) -> None:
    body = "print('ab' + 'cd'); print('ab' * 3); print([1] * 3); print('xyz'[2]); print([[1], [2, 3]][1][0]);"
    assert out(prog(body), backend).splitlines() == [
        "abcd",
        "ababab",
        "[1, 1, 1]",
        "z",
        "2",
    ]


def test_short_circuit_skips_errors(backend: str) -> None:
    assert out(
        prog("print(False andalso (1 div 0 == 0)); print(True orelse (1 div 0 == 0));"),
        backend,
    ).split() == ["False", "True"]


def test_while_and_if(backend: str) -> None:
    body = "i = 0; s = 0; while (i < 5) { if (i mod 2 == 0) { s = s + i; } else { s = s - 1; } i = i + 1; } print(s);"
    assert out(prog(body), backend).strip() == "4"


def test_main_expression_is_returned(backend: str) -> None:
    from .helpers import execute

    _, err, value = execute("{ x = 6; } x * 7;", backend)
    assert err is None and value == 42


# ---------------------------------------------------------------- functions & recursion
def test_toplevel_recursion(backend: str) -> None:
    src = (
        "fun fact(n) = { r = 1; i = 1; while (i <= n) { r = r * i; i = i + 1; } } r;\n"
        "fun pow2(n) = { r = 1; while (n > 0) { r = r * 2; n = n - 1; } } r;\n"
        + prog("print(fact(10)); print(pow2(16));")
    )
    assert out(src, backend).split() == ["3628800", "65536"]


def test_recursion_through_a_function_value(backend: str) -> None:
    # SBML has no if-expression, so recursion goes through statements in the body.
    src = "fun sumto(n) = { r = 0; if (n > 0) { r = n + sumto(n - 1); } } r;\n" + prog(
        "print(sumto(10)); print(sumto(0));"
    )
    assert out(src, backend).split() == ["55", "0"]


def test_mutual_recursion(backend: str) -> None:
    src = (
        "fun even(n) = { r = True; if (n > 0) { r = odd(n - 1); } } r;\n"
        "fun odd(n) = { r = False; if (n > 0) { r = even(n - 1); } } r;\n"
        + prog("print(even(10)); print(odd(7)); print(even(7));")
    )
    assert out(src, backend).split() == ["True", "True", "False"]


def test_toplevel_functions_are_isolated(backend: str) -> None:
    e = error("fun g() = { } x; " + prog("x = 1; print(g());"), backend)
    assert e.message == "uninitialized variable x"


def test_locals_do_not_leak(backend: str) -> None:
    src = "fun f(n) = { y = n; } y; " + prog("print(f(1)); print(y);")
    assert error(src, backend).message == "uninitialized variable y"


def test_arity_error_and_not_callable(backend: str) -> None:
    assert (
        "wrong number of arguments to f"
        in error("fun f(a, b) = { } a; " + prog("t = f(1);"), backend).message
    )
    assert error(prog("x = 3; t = x(1);"), backend).message == "undefined function x"
    assert error(prog("print((1)(2));"), backend).message == "value is not callable"


def test_variable_function_wins_over_global_name(backend: str) -> None:
    src = "fun f() = { } 1; " + prog("print(f()); f = fn() => 2; print(f());")
    assert out(src, backend).split() == ["1", "2"]


def test_call_depth_limit(backend: str) -> None:
    e = error("fun f(n) = { } f(n + 1); " + prog("print(f(0));"), backend)
    assert "maximum call depth" in e.message
    assert len(e.frames) > 100  # the traceback is recorded


# ---------------------------------------------------------------- closures
def test_counter_closures_share_state(backend: str) -> None:
    src = (
        "fun make(start) = { c = start; fun next() = { c = c + 1; } c; } next;\n"
        + prog(
            "a = make(0); b = make(100); print(a()); print(a()); print(b()); print(a());"
        )
    )
    assert out(src, backend).split() == ["1", "2", "101", "3"]


def test_two_closures_over_one_scope_share_variables(backend: str) -> None:
    src = (
        "fun pair() = { n = 0; fun inc() = { n = n + 1; } n; fun get() = { } n; } [inc, get];\n"
        + prog("p = pair(); t = p[0](); t = p[0](); print(p[1]());")
    )
    assert out(src, backend).strip() == "2"


def test_closure_captures_by_reference_not_by_value(backend: str) -> None:
    body = "x = 1; f = fn() => x; x = 2; print(f());"
    assert out(prog(body), backend).strip() == "2"


def test_curried_lambdas(backend: str) -> None:
    body = "add = fn(a) => fn(b) => fn(c) => a + b * c; print(add(1)(2)(3));"
    assert out(prog(body), backend).strip() == "7"


def test_lambda_body_extends_as_far_right_as_possible(backend: str) -> None:
    assert out(prog("f = fn(x) => x + 1 * 2; print(f(5));"), backend).strip() == "7"


def test_higher_order_map(backend: str) -> None:
    src = (
        "fun map(f, xs) = { i = 0; r = []; while (i < 3) { r = r + [f(xs[i])]; i = i + 1; } } r;\n"
        + prog("k = 10; print(map(fn(v) => v * v + k, [1, 2, 3]));")
    )
    assert out(src, backend).strip() == "[11, 14, 19]"


def test_nested_recursive_function(backend: str) -> None:
    body = "fun fact(n) = { r = 1; if (n > 1) { r = n * fact(n - 1); } } r; print(fact(6));"
    assert out(prog(body), backend).strip() == "720"


def test_nested_function_sees_enclosing_main_scope(backend: str) -> None:
    body = "base = 100; fun addb(n) = { } n + base; print(addb(5)); base = 200; print(addb(5));"
    assert out(prog(body), backend).split() == ["105", "205"]


def test_assignment_prefers_enclosing_binding_else_creates_local(backend: str) -> None:
    # `fresh` is created in `inner`'s own scope, so `outer` cannot see it ...
    leak = (
        "fun outer() = { fun inner() = { fresh = 3; } 0; t = inner(); } fresh;\n"
        + prog("print(outer());")
    )
    assert error(leak, backend).message == "uninitialized variable fresh"
    # ... while `shared` already exists in `outer`, so `inner` updates that binding.
    ok = (
        "fun outer() = { shared = 1; fun inner() = { shared = 2; fresh = 3; } 0; t = inner(); } shared;\n"
        + prog("print(outer());")
    )
    assert out(ok, backend).strip() == "2"


def test_parameters_shadow_outer_names(backend: str) -> None:
    body = "x = 1; fun f(x) = { x = x + 10; } x; print(f(5)); print(x);"
    assert out(prog(body), backend).split() == ["15", "1"]


def test_function_values_print_and_compare(backend: str) -> None:
    body = "f = fn(a, b) => a; fun g() = { } 1; print(f); print(g); print(f == f); print(f == g);"
    assert out(prog(body), backend).splitlines() == [
        "<fn <lambda>/2>",
        "<fn g/0>",
        "True",
        "False",
    ]


def test_runtime_error_has_span_and_call_frames(backend: str) -> None:
    src = "fun inner(n) = { } 1 div n;\nfun outer(n) = { } inner(n - 1);\n{ print(outer(1)); } 0;\n"
    e = error(src, backend)
    assert e.message == "divide by zero"
    assert e.span is not None and (e.span.line, e.span.col) == (
        1,
        20,
    )  # the `1 div n` expression
    assert [name for name, _ in e.frames] == ["inner", "outer"]
