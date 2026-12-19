"""CLI flags, exit codes, and the REPL."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from sbml.cli import main
from sbml.repl import Repl

from .helpers import BACKENDS


@pytest.fixture
def src(tmp_path: Path):  # type: ignore[no-untyped-def]
    def make(text: str, name: str = "p.sbml") -> str:
        path = tmp_path / name
        path.write_text(text)
        return str(path)

    return make


def run_cli(capsys, *argv: str):  # type: ignore[no-untyped-def]
    code = main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


# ---------------------------------------------------------------- flags
def test_run_prints_program_output(capsys, src) -> None:  # type: ignore[no-untyped-def]
    code, out, err = run_cli(capsys, src("{ print(1 + 2 * 3); } 0;"))
    assert (code, out, err) == (0, "7\n", "")


def test_dump_tokens(capsys, src) -> None:  # type: ignore[no-untyped-def]
    code, out, _ = run_cli(capsys, "--dump-tokens", src("x = -1;\n"))
    assert code == 0
    assert out.splitlines() == [
        "1:1\tID\t'x'",
        "1:3\tASSIGN\t'='",
        "1:5\tNUMBER\t-1",
        "1:7\tSEMI\t';'",
    ]


def test_dump_ast_matches_legacy_format_and_can_show_spans(capsys, src) -> None:  # type: ignore[no-untyped-def]
    path = src("{ print(1); } 0;")
    _, out, _ = run_cli(capsys, "--dump-ast", path)
    assert out.splitlines() == [
        "Program(0 functions)",
        "  Block(1 stmts)",
        "    Print",
        "      Number(1)",
        "  Number(0)",
    ]
    _, out, _ = run_cli(capsys, "--dump-ast", "--spans", path)
    assert "Print    @1:3-1:12" in out


def test_syntax_error_exit_code_and_stderr(capsys, src) -> None:  # type: ignore[no-untyped-def]
    code, out, err = run_cli(capsys, src("{ print(1 +); } 0;"))
    assert (code, out) == (1, "")
    assert "error[syntax]: unexpected ')'" in err and "^" in err


def test_runtime_error_exit_code_keeps_partial_output(capsys, src) -> None:  # type: ignore[no-untyped-def]
    code, out, err = run_cli(capsys, src("{ print(1); print(1 div 0); } 0;"))
    assert (code, out) == (2, "1\n")
    assert "error[runtime]: divide by zero" in err


def test_missing_file(capsys) -> None:  # type: ignore[no-untyped-def]
    code, _, err = run_cli(capsys, "/definitely/not/here.sbml")
    assert code == 66 and "cannot read" in err


def test_stdin(capsys, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr("sys.stdin", io.StringIO("{ print('hi'); } 0;"))
    assert run_cli(capsys, "-")[:2] == (0, "hi\n")


def test_trace_goes_to_stderr_and_does_not_touch_stdout(capsys, src) -> None:  # type: ignore[no-untyped-def]
    code, out, err = run_cli(capsys, "--trace", src("{ x = 1;\n print(x); } 0;"))
    assert (code, out) == (0, "1\n")
    lines = [ln for ln in err.splitlines() if ln.startswith("[trace]")]
    assert any("assign" in ln and "x = 1;" in ln for ln in lines)
    assert any("print" in ln for ln in lines)


# ---------------------------------------------------------------- Legacy compatibility flags
def test_legacy_flags_use_plain_error_words(capsys, src) -> None:  # type: ignore[no-untyped-def]
    assert run_cli(capsys, "-E", src("{ print(x); } 0;")) == (0, "SEMANTIC ERROR\n", "")
    assert run_cli(capsys, "-E", src("{ print(; } 0;", "b.sbml")) == (
        0,
        "SYNTAX ERROR\n",
        "",
    )
    assert run_cli(capsys, "-E", "/nope.sbml") == (0, "SYNTAX ERROR\n", "")


def test_legacy_strict_flag_restores_inverted_precedence(capsys, src) -> None:  # type: ignore[no-untyped-def]
    path = src("{ print(1 + 2 * 3); } 0;")
    assert run_cli(capsys, "-E", path)[1] == "7\n"
    assert run_cli(capsys, "-E", "--legacy", path)[1] == "9\n"


@pytest.mark.parametrize("backend", BACKENDS)
def test_backend_flag(capsys, src, backend: str) -> None:  # type: ignore[no-untyped-def]
    assert run_cli(capsys, "--backend", backend, src("{ print(6 * 7); } 0;"))[:2] == (
        0,
        "42\n",
    )


# ---------------------------------------------------------------- REPL
def repl_session(lines: list[str]) -> tuple[str, str]:
    feed = iter(lines)

    def read(prompt: str) -> str:
        try:
            return next(feed)
        except StopIteration:
            raise EOFError from None

    out, err = io.StringIO(), io.StringIO()
    Repl(read=read, out=out, err=err).run()
    return out.getvalue(), err.getvalue()


def test_repl_echoes_expressions_and_keeps_state() -> None:
    out, err = repl_session(["x = 20", "x + 22", "y = [1, 2]", "y[1]"])
    assert out.splitlines()[1:3] == ["42", "2"] and err == ""


def test_repl_multiline_statements_and_functions() -> None:
    out, err = repl_session(
        [
            "fun twice(f, v) = {",
            "    r = f(f(v));",
            "} r;",
            "twice(fn(n) => n * 3, 2)",
            "i = 0;",
            "while (i < 2) {",
            "  print(i);",
            "  i = i + 1;",
            "}",
        ]
    )
    assert out.splitlines()[1:] == ["18", "0", "1", ""] and err == ""


def test_repl_closures_persist_between_inputs() -> None:
    out, _ = repl_session(
        [
            "fun mk() = { c = 0; fun inc() = { c = c + 1; } c; } inc;",
            "k = mk();",
            "k()",
            "k()",
        ]
    )
    assert out.splitlines()[1:3] == ["1", "2"]


def test_repl_reports_errors_and_continues() -> None:
    out, err = repl_session(["1 +", "", "x", "5"])
    assert "error[syntax]" in err and "error[runtime]: uninitialized variable x" in err
    assert out.splitlines()[1] == "5"


def test_repl_commands() -> None:
    out, _ = repl_session(["x = 1", ":env", ":ast 1 + 2", ":reset", ":env", ":quit"])
    assert "x = 1" in out and "Binary(+)" in out and "state cleared" in out


def test_repl_history_is_actually_written_at_exit(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Regression: the atexit hook once short-circuited and never saved anything."""
    readline = pytest.importorskip("readline")
    import atexit

    from sbml.repl import _setup_history

    hooks = []
    monkeypatch.setattr(atexit, "register", hooks.append)
    path = tmp_path / "history"
    _setup_history(str(path))
    assert len(hooks) == 1
    readline.clear_history()
    readline.add_history("x = 1")
    hooks[0]()
    assert path.exists()
    readline.clear_history()
    readline.read_history_file(
        str(path)
    )  # round-trip: the on-disk escaping is readline's own
    items = [
        readline.get_history_item(i)
        for i in range(1, readline.get_current_history_length() + 1)
    ]
    assert "x = 1" in items
