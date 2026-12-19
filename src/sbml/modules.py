"""Module imports with cycle detection.

``import "path.sbml";`` (before the top-level ``fun`` definitions) pulls in the top-level
functions of another SBML file.  A module is an ordinary program; its ``{ ... } expr;`` main
part is parsed but **not run**.  Paths resolve relative to the importing file.  A module is
loaded once even if imported along several paths (diamond imports), and a cycle such as
``a -> b -> a`` is reported with the full chain and the offending ``import`` span.

Imported functions are merged into one flat function namespace; a name clash is the same
"duplicate function" error as two clashing definitions in one file.  Namespacing
(``import "m" as m;``) is a documented extension point, see ``docs/extensions.md``.
"""

from __future__ import annotations

import os
import posixpath
from dataclasses import replace

from .diagnostics import SBMLImportError
from .nodes import FunctionDefNode, ProgramNode
from .parser import parse


class ModuleResolver:
    def __init__(self, files: dict[str, str] | None = None, legacy: bool = False):
        """``files`` is an optional in-memory file system (used by tests and the REPL)."""
        self.files = files
        self.legacy = legacy
        self._cache: dict[str, tuple[FunctionDefNode, ...]] = {}
        self._stack: list[str] = []

    # -- file system abstraction
    def _canon(self, path: str, origin: str | None) -> str:
        if self.files is not None:
            base = posixpath.dirname(origin) if origin else ""
            return posixpath.normpath(posixpath.join(base, path))
        base = os.path.dirname(origin) if origin else os.getcwd()
        return os.path.realpath(os.path.join(base, path))

    def _read(self, canon: str) -> str:
        if self.files is not None:
            return self.files[canon]
        with open(canon, encoding="utf-8") as fh:
            return fh.read()

    def _label(self, canon: str) -> str:
        return (
            posixpath.basename(canon)
            if self.files is not None
            else os.path.basename(canon)
        )

    # -- linking
    def link(self, program: ProgramNode, origin: str | None = None) -> ProgramNode:
        """Return ``program`` with imported functions prepended and ``imports`` cleared."""
        if not program.imports:
            return program
        # The entry file is on the stack too, so ``a -> b -> a`` is caught when ``a`` is the entry.
        entry = self._canon(origin, None) if origin else None
        if entry is not None:
            self._stack.append(entry)
        try:
            deps = self._imports_of(program, origin)
        finally:
            if entry is not None:
                self._stack.pop()
        return replace(program, fdefs=deps + program.fdefs, imports=())

    def _imports_of(
        self, program: ProgramNode, origin: str | None
    ) -> tuple[FunctionDefNode, ...]:
        out: list[FunctionDefNode] = []
        for imp in program.imports:
            canon = self._canon(imp.path, origin)
            if canon in self._stack:
                chain = [*self._stack[self._stack.index(canon) :], canon]
                raise SBMLImportError(
                    "import cycle: " + " -> ".join(self._label(c) for c in chain),
                    imp.span,
                )
            for f in self._load(canon, imp):
                if f not in out:  # diamond import: same function object seen twice
                    out.append(f)
        return tuple(out)

    def _load(self, canon: str, imp: object) -> tuple[FunctionDefNode, ...]:
        if canon in self._cache:
            return self._cache[canon]
        try:
            text = self._read(canon)
        except (OSError, KeyError):
            raise SBMLImportError(
                f"cannot import {self._label(canon)!r}: file not found",
                getattr(imp, "span", None),
            ) from None
        module = parse(text, canon, legacy=self.legacy)
        self._stack.append(canon)
        try:
            deps = self._imports_of(module, canon)
        finally:
            self._stack.pop()
        result = deps + tuple(f for f in module.fdefs if f not in deps)
        self._cache[canon] = result
        return result
