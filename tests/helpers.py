"""Shared helpers: run a program on a backend and capture (stdout, error)."""

from __future__ import annotations

import io
from typing import Any

from sbml import SBMLError, link, parse_program, run_program

try:  # the VM arrives in milestone 3; keep the suites runnable before and after
    import sbml.vm  # noqa: F401

    BACKENDS = ["ast", "vm"]
except ImportError:  # pragma: no cover
    BACKENDS = ["ast"]


def execute(
    src: str, backend: str = "ast", *, legacy: bool = False, optimize: bool = False
) -> tuple[str, SBMLError | None, Any]:
    """Run ``src``; returns ``(stdout, error_or_None, final_value)``.  Syntax errors propagate."""
    program = link(parse_program(src, "<test>", legacy=legacy))
    buf = io.StringIO()
    try:
        value = run_program(program, backend, out=buf, optimize=optimize)
    except SBMLError as e:
        return buf.getvalue(), e, None
    return buf.getvalue(), None, value


def out(src: str, backend: str = "ast", **kw: Any) -> str:
    """stdout of a program that must succeed."""
    text, err, _ = execute(src, backend, **kw)
    assert err is None, f"unexpected error: {err.message}"
    return text


def error(src: str, backend: str = "ast", **kw: Any) -> SBMLError:
    """The runtime error of a program that must fail."""
    _, err, _ = execute(src, backend, **kw)
    assert err is not None, "expected a runtime error"
    return err
