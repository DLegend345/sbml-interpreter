"""Environments and closure values.

Scoping model (documented in README):

* A *scope* is a dict plus a parent link.  Blocks do **not** create scopes (as in the baseline).
* A call creates a new scope whose parent is the closure's captured scope, so lookups follow
  the *lexical* chain and a closure keeps its defining scope alive (true closures).
* ``x = v`` updates the nearest enclosing scope that already binds ``x``; otherwise it
  creates ``x`` in the current scope.  Parameters and nested ``fun`` names are always local.
* Top-level ``fun`` definitions are isolated: their scope has no parent, exactly like the baseline
  (they cannot see ``main`` variables).  Only nested ``fun``/``fn`` capture their surroundings.
"""

from __future__ import annotations

from typing import Any

from .diagnostics import SBMLRuntimeError


class Scope:
    __slots__ = ("parent", "vars")

    def __init__(self, parent: Scope | None = None) -> None:
        self.vars: dict[str, Any] = {}
        self.parent = parent

    def find(self, name: str) -> Scope | None:
        s: Scope | None = self
        while s is not None:
            if name in s.vars:
                return s
            s = s.parent
        return None


def lookup(scope: Scope, name: str) -> Any:
    owner = scope.find(name)
    if owner is None:
        raise SBMLRuntimeError(f"uninitialized variable {name}")
    return owner.vars[name]


def assign(scope: Scope, name: str, value: Any) -> None:
    owner = scope.find(name)
    (owner or scope).vars[name] = value


def define(scope: Scope, name: str, value: Any) -> None:
    scope.vars[name] = value


class Closure:
    """A function value: a prototype (AST node or bytecode object) plus its captured scope."""

    __slots__ = ("env", "name", "params", "proto")

    def __init__(
        self, name: str | None, params: tuple[str, ...], proto: Any, env: Scope | None
    ):
        self.name = name
        self.params = params
        self.proto = proto
        self.env = env

    def __repr__(self) -> str:
        return f"<fn {self.name or '<lambda>'}/{len(self.params)}>"

    __str__ = __repr__


def resolve_callee(scope: Scope, name: str, functions: dict[str, Closure]) -> Closure:
    """Resolve ``name(...)``: a callable variable wins, then a top-level function."""
    owner = scope.find(name)
    if owner is not None and isinstance(owner.vars[name], Closure):
        return owner.vars[name]
    fn = functions.get(name)
    if fn is None:
        raise SBMLRuntimeError(f"undefined function {name}")
    return fn


MAX_CALL_DEPTH = 500
