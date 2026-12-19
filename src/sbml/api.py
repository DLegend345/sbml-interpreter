"""High-level API: parse, link, check, and run SBML programs on either backend."""

from __future__ import annotations

from typing import Any

from .interp import Interpreter, Tracer, ensure_recursion_headroom
from .modules import ModuleResolver
from .nodes import ProgramNode
from .parser import parse

BACKENDS = ("ast", "vm")


def parse_program(
    text: str, name: str = "<input>", *, legacy: bool = False
) -> ProgramNode:
    result: ProgramNode = parse(text, name, legacy=legacy)
    return result


def link(
    program: ProgramNode,
    origin: str | None = None,
    resolver: ModuleResolver | None = None,
) -> ProgramNode:
    return (resolver or ModuleResolver()).link(program, origin)


def run_program(
    program: ProgramNode,
    backend: str = "ast",
    out: Any = None,
    tracer: Tracer | None = None,
    optimize: bool = False,
) -> Any:
    """Execute a (linked) program and return the value of its final expression."""
    ensure_recursion_headroom()
    if optimize:
        from .opt import optimize as run_opt

        program = run_opt(program)
    if backend == "ast":
        return Interpreter(out=out, tracer=tracer).run_program(program)
    if backend == "vm":
        from .compiler import compile_program
        from .vm import VM

        return VM(out=out, tracer=tracer).run(
            compile_program(program, trace=tracer is not None)
        )
    raise ValueError(f"unknown backend {backend!r} (choose from {', '.join(BACKENDS)})")


def run_source(
    text: str,
    name: str = "<input>",
    *,
    backend: str = "ast",
    out: Any = None,
    legacy: bool = False,
    optimize: bool = False,
) -> Any:
    program = link(parse_program(text, name, legacy=legacy), None)
    return run_program(program, backend, out, optimize=optimize)
