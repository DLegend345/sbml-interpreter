"""legacy-compatible runner: exact ``-P`` / ``-E`` behaviour with plain error words."""

from __future__ import annotations

from typing import Any

from .api import link, parse_program, run_program
from .diagnostics import SBMLSyntaxError
from .nodes import print_ast


def run_legacy(
    mode: str,
    text: str,
    *,
    legacy: bool = True,
    backend: str = "ast",
    out: Any = None,
) -> None:
    """Mimic ``sbml_main.py`` output: the AST (``-P``), program output (``-E``), or the words
    ``SYNTAX ERROR`` / ``SEMANTIC ERROR``.  Defaults to the baseline's inverted precedence table."""
    try:
        program = parse_program(text, legacy=legacy)
    except SBMLSyntaxError:
        print("SYNTAX ERROR", file=out)
        return
    if mode == "-P":
        print_ast(program, file=out)
        return
    if mode == "-E":
        try:
            run_program(link(program), backend, out)
        except Exception:  # The baseline reported *every* failure as a semantic error
            print("SEMANTIC ERROR", file=out)
        return
    print("SYNTAX ERROR", file=out)
