"""Command-line interface: ``sbml [options] [file]`` (REPL when no file is given)."""

from __future__ import annotations

import argparse
import contextlib
import sys
from typing import Any

from . import __version__
from .api import BACKENDS, link, parse_program, run_program
from .compat import run_legacy
from .diagnostics import (
    Diagnostic,
    SBMLError,
    SBMLImportError,
    SBMLRuntimeError,
    SBMLSyntaxError,
    render_all,
)
from .lexer import tokenize
from .modules import ModuleResolver
from .nodes import ProgramNode, dump_ast

EXIT_OK, EXIT_ERROR, EXIT_RUNTIME, EXIT_USAGE, EXIT_NOINPUT = 0, 1, 2, 64, 66


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="sbml",
        description="SBML interpreter: tree-walk evaluator and bytecode VM. "
        "With no FILE, starts an interactive REPL.",
    )
    ap.add_argument("file", nargs="?", help="program file ('-' reads stdin)")
    g = ap.add_argument_group(
        "legacy-compatible modes (plain 'SYNTAX ERROR'/'SEMANTIC ERROR' output)"
    )
    g.add_argument(
        "-E", dest="legacy_eval", action="store_true", help="evaluate, baseline style"
    )
    g.add_argument(
        "-P",
        dest="legacy_print",
        action="store_true",
        help="print the AST, baseline style",
    )
    g.add_argument(
        "--legacy",
        "--legacy-precedence",
        dest="legacy",
        action="store_true",
        help="strict baseline front end: inverted precedence table, fused minus, no extensions",
    )
    g = ap.add_argument_group("inspection")
    g.add_argument(
        "--dump-tokens", action="store_true", help="print tokens with line:col and exit"
    )
    g.add_argument("--dump-ast", action="store_true", help="print the AST and exit")
    g.add_argument(
        "--spans", action="store_true", help="annotate --dump-ast with source spans"
    )
    g.add_argument(
        "--check", action="store_true", help="gradual type check; do not run"
    )
    g.add_argument(
        "--dump-bytecode", action="store_true", help="print compiled bytecode and exit"
    )
    g = ap.add_argument_group("execution")
    g.add_argument(
        "--backend", choices=BACKENDS, default="ast", help="execution backend"
    )
    g.add_argument(
        "--opt", action="store_true", help="run optimization passes before executing"
    )
    g.add_argument(
        "--show-opt",
        action="store_true",
        help="print the AST before/after --opt and exit",
    )
    g.add_argument("--trace", action="store_true", help="trace execution to stderr")
    g.add_argument(
        "-i",
        "--interactive",
        action="store_true",
        help="enter the REPL after running FILE",
    )
    ap.add_argument("--version", action="version", version=f"sbml {__version__}")
    return ap


def _emit(diags: list[Diagnostic], err: Any) -> None:
    print(render_all(diags), file=err)


def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _frontend(
    args: argparse.Namespace, text: str, name: str, err: Any
) -> ProgramNode | None:
    try:
        return parse_program(text, name, legacy=args.legacy)
    except SBMLSyntaxError as e:
        _emit(e.diagnostics, err)
        return None


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    out, err = sys.stdout, sys.stderr

    if args.file is None and not (args.legacy_eval or args.legacy_print):
        from .repl import run_repl

        return run_repl(legacy=args.legacy)
    if args.file is None:
        print("SYNTAX ERROR", file=out)
        return EXIT_OK

    name = "<stdin>" if args.file == "-" else args.file
    try:
        text = _read(args.file)
    except OSError as e:
        if args.legacy_eval or args.legacy_print:
            print(
                "SYNTAX ERROR", file=out
            )  # The baseline reported unreadable files this way
            return EXIT_OK
        print(f"sbml: cannot read {args.file}: {e.strerror}", file=err)
        return EXIT_NOINPUT

    if args.legacy_eval or args.legacy_print:
        run_legacy(
            "-P" if args.legacy_print else "-E",
            text,
            legacy=args.legacy,
            backend=args.backend,
        )
        return EXIT_OK

    if args.dump_tokens:
        toks, diags = tokenize(text, name, legacy=args.legacy)
        for t in toks:
            print(t, file=out)
        if diags:
            _emit(diags, err)
            return EXIT_ERROR
        return EXIT_OK

    program = _frontend(args, text, name, err)
    if program is None:
        return EXIT_ERROR
    if args.dump_ast:
        print(dump_ast(program, spans=args.spans), file=out)
        return EXIT_OK

    resolver = ModuleResolver(legacy=args.legacy)
    try:
        origin = None if args.file == "-" else args.file
        linked = link(program, origin, resolver)
    except SBMLImportError as e:
        _emit([e.diagnostic()], err)
        return EXIT_ERROR
    except SBMLSyntaxError as e:  # a syntax error inside an imported module
        _emit(e.diagnostics, err)
        return EXIT_ERROR

    if args.check:
        from .check import check_program

        diags = check_program(linked)
        if diags:
            _emit(diags, err)
        return EXIT_ERROR if any(d.severity == "error" for d in diags) else EXIT_OK

    if args.show_opt or args.opt:
        from .opt import optimize

        optimized = optimize(linked)
        if args.show_opt:
            from .unparse import unparse

            print("== before optimization ==\n" + dump_ast(linked), file=out)
            print("\n== after optimization ==\n" + dump_ast(optimized), file=out)
            print("\n== optimized source ==\n" + unparse(optimized), file=out)
            return EXIT_OK
        linked = optimized

    if args.dump_bytecode:
        from .bytecode import disassemble
        from .compiler import compile_program

        print(disassemble(compile_program(linked)), file=out)
        return EXIT_OK

    tracer = None
    if args.trace:

        def tracer(line: str) -> None:
            print("[trace] " + line, file=err)

    try:
        run_program(linked, args.backend, out=None, tracer=tracer)
    except SBMLError as e:
        _emit([e.diagnostic()], err)
        return EXIT_RUNTIME if isinstance(e, SBMLRuntimeError) else EXIT_ERROR
    except RecursionError:
        print("error[runtime]: stack overflow", file=err)
        return EXIT_RUNTIME

    if args.interactive:
        from .repl import run_repl

        return run_repl(legacy=args.legacy)
    return EXIT_OK


def entry() -> None:  # pragma: no cover - console-script wrapper
    with contextlib.suppress(BrokenPipeError):
        sys.exit(main())


if __name__ == "__main__":  # pragma: no cover
    entry()
