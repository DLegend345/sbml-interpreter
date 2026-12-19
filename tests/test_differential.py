"""Differential tests: AST evaluator vs bytecode VM (vs optimized variants).

Two executions are *equivalent* when they agree on stdout, on success/failure, and -- for
failures -- on the error message, the exact error span, and the call-frame names.
"""

from __future__ import annotations

import io
import random
from typing import Any

import pytest

from sbml import SBMLRuntimeError, link, parse_program, run_program
from sbml.cli import main as cli_main

from .corpus import LEGACY_COMPAT
from .gen import gen_program
from .helpers import execute

EXAMPLES = __import__("pathlib").Path(__file__).resolve().parent.parent / "examples"


def signature(
    src: str, backend: str, *, legacy: bool = False, optimize: bool = False
) -> tuple[Any, ...]:
    out, err, value = execute(src, backend, legacy=legacy, optimize=optimize)
    if err is None:
        return (out, "ok", repr(value))
    span = (err.span.start, err.span.end) if err.span else None
    return (out, "error", err.message, span, tuple(name for name, _ in err.frames))


def valid_corpus() -> dict[str, str]:
    out = {}
    for name, src in LEGACY_COMPAT.items():
        try:
            parse_program(src)
        except Exception:
            continue  # syntax-error cases are covered by the golden suite
        out[name] = src
    return out


@pytest.mark.parametrize("name", sorted(valid_corpus()))
def test_corpus_vm_matches_ast(name: str) -> None:
    src = valid_corpus()[name]
    assert signature(src, "vm") == signature(src, "ast")


@pytest.mark.parametrize("name", sorted(valid_corpus()))
def test_corpus_optimizer_preserves_behaviour(name: str) -> None:
    src = valid_corpus()[name]
    base = signature(src, "ast")
    assert signature(src, "ast", optimize=True) == base
    assert signature(src, "vm", optimize=True) == base


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.sbml")), ids=lambda p: p.name)
def test_examples_agree_everywhere(path) -> None:  # type: ignore[no-untyped-def]
    src = path.read_text()
    base = signature(src, "ast")
    for backend in ("ast", "vm"):
        for opt in (False, True):
            assert signature(src, backend, optimize=opt) == base, (backend, opt)


@pytest.mark.parametrize("seed", range(300))
def test_random_programs_all_four_configurations_agree(seed: int) -> None:
    src = gen_program(random.Random(seed), closures=(seed % 2 == 0))
    base = signature(src, "ast")
    assert signature(src, "vm") == base, src
    assert signature(src, "ast", optimize=True) == base, src
    assert signature(src, "vm", optimize=True) == base, src


def test_random_programs_exercise_both_success_and_failure() -> None:
    """Guard against a generator that silently only produces trivially-passing programs."""
    kinds = {"ok": 0, "error": 0}
    printed = 0
    for seed in range(120):
        sig = signature(gen_program(random.Random(seed), closures=True), "ast")
        kinds[sig[1]] += 1
        printed += bool(sig[0])
    assert kinds["ok"] >= 20 and kinds["error"] >= 5 and printed >= 60, (kinds, printed)


@pytest.mark.parametrize("seed", range(60))
def test_trace_streams_match_between_backends(seed: int) -> None:
    src = gen_program(random.Random(1000 + seed), closures=True)
    program = link(parse_program(src))
    traces: dict[str, list[str]] = {}
    for backend in ("ast", "vm"):
        lines: list[str] = []
        try:
            run_program(program, backend, out=io.StringIO(), tracer=lines.append)
        except SBMLRuntimeError:
            pass
        traces[backend] = lines
    assert traces["vm"] == traces["ast"]
    assert traces["ast"], "expected at least one traced statement"


def test_cli_backends_agree_on_examples(capsys) -> None:  # type: ignore[no-untyped-def]
    for path in sorted(EXAMPLES.glob("*.sbml")):
        outs = []
        for flags in ([], ["--backend", "vm"], ["--opt"], ["--backend", "vm", "--opt"]):
            code = cli_main([*flags, str(path)])
            cap = capsys.readouterr()
            outs.append((code, cap.out, cap.err))
        assert all(o == outs[0] for o in outs), path.name


def test_deep_recursion_hits_the_same_limit_on_both_backends() -> None:
    src = "fun d(n) = { } d(n + 1); { print(d(0)); } 0;"
    a, b = signature(src, "ast"), signature(src, "vm")
    assert a == b and a[1] == "error" and "maximum call depth" in a[2]
