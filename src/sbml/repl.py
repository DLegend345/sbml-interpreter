"""Interactive REPL: multi-line input, expression echo, persistent state, readline history."""

from __future__ import annotations

import atexit
import contextlib
import os
import sys
from collections.abc import Callable
from typing import Any

from . import ops
from .diagnostics import Diagnostic, SBMLError, SBMLSyntaxError, render
from .interp import Interpreter, ensure_recursion_headroom
from .lexer import tokenize
from .nodes import BlockNode, dump_ast
from .parser import parse

HELP = """\
Enter statements or an expression.  A statement may span several lines: the prompt
changes to '...>' until braces/brackets balance (a blank line cancels the entry).
A trailing ';' is optional for a single-line statement.

  :help            this text
  :ast <code>      show the AST of a statement list or an expression
  :tokens <code>   show the token stream
  :env             list global variables
  :reset           forget all variables and functions
  :quit            leave (also Ctrl-D)

`fun f(a) = { ... } expr;` defines a function; `fn(a) => expr` makes an anonymous one.
Both close over the scope they are written in."""


def _needs_more(diags: list[Diagnostic]) -> bool:
    return bool(diags) and all(d.message == "unexpected end of input" for d in diags)


def _depth(text: str) -> int:
    """Net open brackets in ``text`` (strings and comments ignored by the lexer)."""
    toks, _ = tokenize(text, "<repl>")
    depth = 0
    for t in toks:
        if t.type in ("LBRACE", "LPAREN", "LBRACKET"):
            depth += 1
        elif t.type in ("RBRACE", "RPAREN", "RBRACKET"):
            depth -= 1
    return depth


def _setup_history(path: str) -> None:
    try:
        import readline
    except (
        ImportError
    ):  # e.g. Windows without pyreadline: history simply is not available
        return
    with contextlib.suppress(OSError):
        readline.read_history_file(path)  # type: ignore[attr-defined]
    readline.set_history_length(1000)  # type: ignore[attr-defined]

    def save_history() -> None:
        with contextlib.suppress(OSError):
            readline.write_history_file(path)  # type: ignore[attr-defined]

    atexit.register(save_history)


class Repl:
    PROMPT = "sbml> "
    CONT = "...>  "

    def __init__(
        self,
        read: Callable[[str], str] = input,
        out: Any = None,
        err: Any = None,
        legacy: bool = False,
    ) -> None:
        self.read = read
        self.out = out if out is not None else sys.stdout
        self.err = err if err is not None else sys.stderr
        self.legacy = legacy
        self.interp = Interpreter(out=self.out)
        self.counter = 0

    # ------------------------------------------------------------ evaluation
    def _source_name(self) -> str:
        self.counter += 1
        return f"<repl:{self.counter}>"

    def _report(self, err: SBMLError) -> None:
        diags = (
            err.diagnostics if isinstance(err, SBMLSyntaxError) else [err.diagnostic()]
        )
        for d in diags:
            print(render(d), file=self.err)

    def feed(self, text: str, final: bool = False) -> bool:
        """Try to execute ``text``.  Returns ``True`` if more input is needed."""
        name = self._source_name()
        try:
            node = parse(text, name, entry="expr", legacy=self.legacy)
        except SBMLSyntaxError:
            node = None
        try:
            if node is not None:
                value = self.interp.eval(node, self.interp.globals)
                if value is not None:
                    ops.write_value(value, self.out)
                return False
            return self._feed_statements(text, name, final)
        except SBMLError as e:
            self._report(e)
        except RecursionError:
            print("error[runtime]: stack overflow", file=self.err)
        return False

    def _feed_statements(self, text: str, name: str, final: bool) -> bool:
        try:
            stmts = parse(text, name, entry="stmts", legacy=self.legacy)
        except SBMLSyntaxError as e:
            if _needs_more(e.diagnostics):
                if _depth(text) == 0 and "\n" not in text.strip():
                    # `x = 1` without the ';' -- forgive it for single-line input.
                    return self._feed_statements(text + ";", name, final)
                if not final:
                    return True
            self._report(e)
            return False
        self.interp.eval(BlockNode(stmts), self.interp.globals)
        return False

    # ------------------------------------------------------------ commands
    def command(self, line: str) -> bool:
        """Handle ``:cmd``.  Returns ``False`` to quit."""
        cmd, _, rest = line.partition(" ")
        if cmd in (":quit", ":q", ":exit"):
            return False
        if cmd == ":help":
            print(HELP, file=self.out)
        elif cmd == ":reset":
            self.interp = Interpreter(out=self.out)
            print("state cleared", file=self.out)
        elif cmd == ":env":
            for k, v in sorted(self.interp.globals.vars.items()):
                print(f"{k} = {v!r}", file=self.out)
        elif cmd == ":tokens":
            toks, _ = tokenize(rest, "<repl>")
            for t in toks:
                print(t, file=self.out)
        elif cmd == ":ast":
            self._show_ast(rest)
        else:
            print(f"unknown command {cmd}; try :help", file=self.err)
        return True

    def _show_ast(self, code: str) -> None:
        for entry in ("expr", "stmts"):
            try:
                tree = parse(code, "<repl>", entry=entry, legacy=self.legacy)
            except SBMLSyntaxError as e:
                last = e
                continue
            nodes = tree if isinstance(tree, tuple) else (tree,)
            for n in nodes:
                print(dump_ast(n, spans=True), file=self.out)
            return
        self._report(last)

    # ------------------------------------------------------------ main loop
    def run(self) -> int:
        ensure_recursion_headroom()
        print("SBML REPL -- :help for help, :quit or Ctrl-D to exit", file=self.out)
        buf: list[str] = []
        while True:
            try:
                line = self.read(self.CONT if buf else self.PROMPT)
            except EOFError:
                print(file=self.out)
                return 0
            except KeyboardInterrupt:
                print("\n(input cancelled)", file=self.out)
                buf.clear()
                continue
            if not buf and line.strip().startswith(":"):
                if not self.command(line.strip()):
                    return 0
                continue
            if not buf and not line.strip():
                continue
            blank = not line.strip()
            buf.append(line)
            text = "\n".join(buf)
            if self.feed(text, final=blank):
                continue
            buf.clear()


def run_repl(legacy: bool = False) -> int:
    if sys.stdin.isatty():
        _setup_history(os.path.expanduser("~/.sbml_history"))
    return Repl(legacy=legacy).run()
