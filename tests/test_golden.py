"""Golden tests: the new implementation, in legacy mode, must match the untouched baseline reference."""

from __future__ import annotations

import io
import random

import pytest

from sbml.compat import run_legacy

from .corpus import FIXED_FROM_LEGACY, LEGACY_COMPAT
from .gen import gen_program, gen_soup
from .oracle import run_reference


def new_output(
    mode: str, program: str, *, legacy: bool = True, backend: str = "ast"
) -> str:
    buf = io.StringIO()
    run_legacy(mode, program, legacy=legacy, backend=backend, out=buf)
    return buf.getvalue()


@pytest.mark.parametrize("mode", ["-P", "-E"])
@pytest.mark.parametrize("name", sorted(LEGACY_COMPAT))
def test_corpus_matches_legacy(name: str, mode: str) -> None:
    program = LEGACY_COMPAT[name]
    assert new_output(mode, program) == run_reference(mode, program)


@pytest.mark.parametrize("name", sorted(FIXED_FROM_LEGACY))
def test_documented_fixes(name: str) -> None:
    program, legacy_out, new_out = FIXED_FROM_LEGACY[name]
    assert run_reference("-E", program) == legacy_out  # what baseline did
    assert new_output("-E", program, legacy=False) == new_out  # what we do now


def test_huge_exponent_is_an_error_not_a_hang() -> None:
    # baseline spins forever here, so it cannot be a golden case.
    assert (
        new_output("-E", "{ print(10000000000 ^ 100000000); } 0;") == "SEMANTIC ERROR\n"
    )
    assert new_output("-E", "{ print(2 ^ 100); } 0;") == f"{2**100}\n"


def test_new_reserved_words_are_the_only_identifier_regression() -> None:
    # `fn` and `import` are keywords in the extended language but plain identifiers in legacy mode;
    # every other identifier (including ones that merely start with them) is unaffected.
    assert new_output("-E", "{ fn = 1; print(fn); } 0;", legacy=True) == "1\n"
    assert (
        new_output("-E", "{ fn = 1; print(fn); } 0;", legacy=False) == "SYNTAX ERROR\n"
    )
    assert (
        new_output(
            "-E", "{ fnx = 1; importer = 2; print(fnx + importer); } 0;", legacy=False
        )
        == "3\n"
    )


def test_legacy_mode_rejects_every_extension() -> None:
    for prog in [
        "{ f = fn(x) => x; } 0;",
        "{ fun f() = { } 1; } 0;",
        "fun f() = { } fn() => 1; { } 0;",
        "{ print((1)(2)); } 0;",
        "import 'm'; { } 0;",
        "{ # comment\n } 0;",
    ]:
        assert new_output("-E", prog, legacy=True) == "SYNTAX ERROR\n", prog


@pytest.mark.parametrize("seed", range(150))
def test_random_valid_programs_match_legacy(seed: int) -> None:
    program = gen_program(random.Random(seed))
    for mode in ("-P", "-E"):
        assert new_output(mode, program) == run_reference(mode, program), program


@pytest.mark.parametrize("seed", range(250))
def test_token_soup_matches_legacy(seed: int) -> None:
    """Mostly-invalid programs: both parsers must agree on accept/reject *and* tree shape."""
    program = gen_soup(random.Random(10_000 + seed))
    assert new_output("-P", program) == run_reference("-P", program), program
