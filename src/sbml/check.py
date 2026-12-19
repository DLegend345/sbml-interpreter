"""Gradual static checker (``--check``).

Types are *sets* of possible concrete types drawn from ``int bool str list fn``; the special
member ``any`` means "unknown" and silences all diagnostics that depend on it (gradual typing:
no annotations are needed, and what cannot be known is never reported).

Severity rules
* **error**   -- every possible type combination fails, so the operation fails whenever it runs.
* **warning** -- some combinations fail, or the program relies on a documented baseline quirk
  (``bool`` used as ``int``, ``^`` with a negative exponent producing a float).

Variable types are flow-insensitive and only tracked for names assigned in exactly one
scope; parameters and names assigned in several scopes are ``any``.  Name resolution follows
the real scoping rules (top-level functions are isolated, nested ``fun``/``fn`` see their
enclosing scopes), so an identifier that is never bound anywhere it could be seen is a
definite ``uninitialized variable`` error.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .diagnostics import Diagnostic
from .nodes import (
    AssignNode,
    BinaryNode,
    BlockNode,
    BooleanNode,
    CseStoreNode,
    FunctionCallNode,
    FunctionDefNode,
    IfNode,
    IndexNode,
    LambdaNode,
    ListNode,
    Node,
    NumberNode,
    PrintNode,
    ProgramNode,
    StringNode,
    UnaryNode,
    VarNode,
    WhileNode,
)

ANY = frozenset({"any"})
NUM = ("int", "bool")


def _ts(*names: str) -> frozenset[str]:
    return frozenset(names)


def binop_result(op: str, a: str, b: str) -> str | None:
    """Result type of ``a op b`` for concrete types, or ``None`` if the operation is invalid."""
    num = a in NUM and b in NUM
    if op == "+":
        return "int" if num else a if a == b and a in ("str", "list") else None
    if op in ("-", "/", "div", "mod", "^"):
        return "int" if num else None
    if op == "*":
        if num:
            return "int"
        return a if a in ("str", "list") and b in NUM else None
    if op in ("<", "<=", ">", ">="):
        return "bool" if num or (a == b and a in ("str", "list")) else None
    if op in ("==", "!="):
        return "bool"
    if op in ("andalso", "orelse"):
        return "bool" if a == b == "bool" else None
    return None


@dataclass
class Scope:
    id: int
    parent: Scope | None = None
    declared: set[str] = field(default_factory=set)

    def sees(self, name: str) -> bool:
        s: Scope | None = self
        while s is not None:
            if name in s.declared:
                return True
            s = s.parent
        return False


class Checker:
    def __init__(self, program: ProgramNode) -> None:
        self.program = program
        self.diags: list[Diagnostic] = []
        self.functions = {f.name: f for f in program.fdefs}
        self.var_types: dict[str, frozenset[str]] = {}
        self.assigned_in: dict[
            str, set[int]
        ] = {}  # name -> ids of scopes that assign it
        self.reporting = False
        self._seen: set[tuple[int, int, str]] = set()

    # ------------------------------------------------------------ driver
    def run(self) -> list[Diagnostic]:
        self.reporting = False
        for _ in range(6):  # grow variable types to a fixed point (the lattice is tiny)
            before = dict(self.var_types)
            self.walk_program()
            if before == self.var_types:
                break
        self.finalize_types()
        self.reporting = True
        seen_names: set[str] = set()
        for f in self.program.fdefs:
            if f.name in seen_names:
                self.error(f"duplicate function {f.name}", f.span)
            seen_names.add(f.name)
        self.walk_program()
        self.diags.sort(
            key=lambda d: (d.span.start if d.span else 0, d.severity != "error")
        )
        return self.diags

    def walk_program(self) -> None:
        self._scope_counter = 0
        for f in self.program.fdefs:
            self.function_body(f, None)
        main = self.new_scope(None)
        self.block(self.program.main_block, main)
        self.expr(self.program.main_expr, main)

    def new_scope(self, parent: Scope | None) -> Scope:
        self._scope_counter += 1
        return Scope(self._scope_counter, parent)

    def finalize_types(self) -> None:
        for name, scopes in self.assigned_in.items():
            t = self.var_types.get(name, ANY)
            if len(scopes) != 1 or "any" in t or len(t) != 1:
                self.var_types[name] = ANY

    # ------------------------------------------------------------ reporting
    def _emit(
        self, severity: str, msg: str, span, notes: list[str] | None = None
    ) -> None:
        if not self.reporting:
            return
        key = (span.start if span else -1, span.end if span else -1, msg)
        if key in self._seen:
            return
        self._seen.add(key)
        self.diags.append(Diagnostic(severity, "type", msg, span, notes or []))

    def error(self, msg: str, span, notes: list[str] | None = None) -> None:
        self._emit("error", msg, span, notes)

    def warn(self, msg: str, span, notes: list[str] | None = None) -> None:
        self._emit("warning", msg, span, notes)

    # ------------------------------------------------------------ declarations
    def declare(self, scope: Scope, body: Node) -> None:
        """Names bound in ``scope`` by ``body`` (not descending into nested functions)."""
        for n in _stmts(body):
            if isinstance(n, AssignNode) and isinstance(n.left, VarNode):
                scope.declared.add(n.left.name)
                self.assigned_in.setdefault(n.left.name, set()).add(scope.id)
            elif isinstance(n, FunctionDefNode):
                scope.declared.add(n.name)
                self.assigned_in.setdefault(n.name, set()).add(scope.id)

    def function_body(self, f: FunctionDefNode, parent: Scope | None) -> None:
        scope = self.new_scope(parent)
        for p in f.params:
            scope.declared.add(p)
            self.var_types[p] = ANY
            self.assigned_in.setdefault(p, set()).update({scope.id, -1})
        self.block(f.body, scope)
        self.expr(f.ret, scope)

    # ------------------------------------------------------------ statements
    def block(self, b: BlockNode, scope: Scope) -> None:
        self.declare(scope, b)
        for s in b.stmts:
            self.stmt(s, scope)

    def stmt(self, n: Node, scope: Scope) -> None:
        if isinstance(n, BlockNode):
            for s in n.stmts:
                self.stmt(s, scope)
        elif isinstance(n, AssignNode):
            t = self.expr(n.right, scope)
            if isinstance(n.left, VarNode):
                cur = self.var_types.get(n.left.name, frozenset())
                self.var_types[n.left.name] = cur | t
            elif isinstance(n.left, IndexNode):
                bt = self.expr(n.left.base, scope)
                it = self.expr(n.left.idx, scope)
                self.check_index(n.left, bt, it, store=True)
            else:
                self.error("invalid assignment target", n.left.span)
        elif isinstance(n, PrintNode):
            self.expr(n.expr, scope)
        elif isinstance(n, IfNode):
            self.condition(n.cond, scope, "if")
            self.stmt(n.tblock, scope)
            if n.eblock is not None:
                self.stmt(n.eblock, scope)
        elif isinstance(n, WhileNode):
            self.condition(n.cond, scope, "while")
            self.stmt(n.body, scope)
        elif isinstance(n, FunctionDefNode):
            self.function_body(n, scope)

    def condition(self, cond: Node, scope: Scope, what: str) -> None:
        t = self.expr(cond, scope)
        if "any" in t or t == _ts("bool"):
            return
        if "bool" not in t:
            self.error(
                f"non-boolean condition in {what}",
                cond.span,
                [f"this has type {_show(t)}"],
            )
        else:
            self.warn(
                f"condition in {what} may not be a boolean",
                cond.span,
                [f"possible types: {_show(t)}"],
            )

    # ------------------------------------------------------------ expressions
    def expr(self, n: Node, scope: Scope) -> frozenset[str]:
        if isinstance(n, NumberNode):
            return _ts("int")
        if isinstance(n, StringNode):
            return _ts("str")
        if isinstance(n, BooleanNode):
            return _ts("bool")
        if isinstance(n, ListNode):
            for i in n.items:
                self.expr(i, scope)
            return _ts("list")
        if isinstance(n, VarNode):
            if not scope.sees(n.name):
                self.error(
                    f"uninitialized variable {n.name}",
                    n.span,
                    ["this name is never assigned anywhere it could be seen from here"],
                )
                return ANY
            return self.var_types.get(n.name, ANY if self.reporting else frozenset())
        if isinstance(n, CseStoreNode):
            return self.expr(n.expr, scope)
        if isinstance(n, UnaryNode):
            return self.unary(n, scope)
        if isinstance(n, BinaryNode):
            return self.binary(n, scope)
        if isinstance(n, IndexNode):
            bt, it = self.expr(n.base, scope), self.expr(n.idx, scope)
            return self.check_index(n, bt, it, store=False)
        if isinstance(n, LambdaNode):
            inner = self.new_scope(scope)
            for p in n.params:
                inner.declared.add(p)
                self.var_types[p] = ANY
                self.assigned_in.setdefault(p, set()).update({inner.id, -1})
            self.expr(n.body, inner)
            return _ts("fn")
        if isinstance(n, FunctionCallNode):
            return self.call(n, scope)
        return ANY

    def unary(self, n: UnaryNode, scope: Scope) -> frozenset[str]:
        t = self.expr(n.val, scope)
        if "any" not in t and t != _ts("bool"):
            if "bool" in t:
                self.warn(
                    "`not` operand may not be a boolean",
                    n.val.span,
                    [f"possible types: {_show(t)}"],
                )
            else:
                self.error(
                    "not on non-bool", n.val.span, [f"operand has type {_show(t)}"]
                )
        return _ts("bool")

    def binary(self, n: BinaryNode, scope: Scope) -> frozenset[str]:
        lt, rt = self.expr(n.l, scope), self.expr(n.r, scope)
        if n.op in ("div", "/", "mod") and isinstance(n.r, NumberNode) and n.r.x == 0:
            self.error("divide by zero", n.span, ["the divisor is the literal 0"])
        if n.op == "^" and isinstance(n.r, NumberNode) and n.r.x < 0:
            self.warn(
                "negative exponent yields a float, not an int",
                n.r.span,
                ["Baseline behaviour, kept for compatibility"],
            )
        if "any" in lt or "any" in rt:
            return (
                _ts("bool")
                if n.op in ("<", "<=", ">", ">=", "==", "!=", "andalso", "orelse")
                else ANY
            )
        results: set[str] = set()
        bad = 0
        total = 0
        for a in lt:
            for b in rt:
                total += 1
                r = binop_result(n.op, a, b)
                if r is None:
                    bad += 1
                else:
                    results.add(r)
        note = [f"left is {_show(lt)}, right is {_show(rt)}"]
        if bad == total:
            self.error(f"type error for {n.op}", n.span, note)
        elif bad:
            self.warn(f"type error for {n.op} is possible", n.span, note)
        elif (
            n.op not in ("==", "!=", "andalso", "orelse")
            and "bool" in (lt | rt)
            and not (lt | rt) & {"str", "list"}
        ):
            self.warn(
                "bool used as int",
                n.span,
                [
                    "the baseline treats True/False as 1/0; `--check` flags it as a likely mistake"
                ],
            )
        return frozenset(results) or ANY

    def check_index(
        self, n: IndexNode, bt: frozenset[str], it: frozenset[str], store: bool
    ) -> frozenset[str]:
        if "any" not in it and it != _ts("int"):
            if "int" not in it and "bool" not in it:
                self.error(
                    "non-integer index" if not store else "bad assignment index",
                    n.idx.span,
                    [f"index has type {_show(it)}"],
                )
            elif "int" not in it:
                self.warn("bool used as index", n.idx.span)
        if "any" in bt:
            return ANY
        ok = _ts("list") if store else _ts("list", "str")
        if not (bt & ok):
            msg = (
                "cannot assign through non-list index"
                if store
                else "indexed non-list/non-string"
            )
            self.error(msg, n.base.span, [f"base has type {_show(bt)}"])
            return ANY
        if bt - ok:
            self.warn(
                "indexing a value that may not be a list"
                + ("" if store else " or string"),
                n.base.span,
                [f"possible types: {_show(bt)}"],
            )
        return _ts("str") if bt == _ts("str") else ANY

    def call(self, n: FunctionCallNode, scope: Scope) -> frozenset[str]:
        for a in n.args:
            self.expr(a, scope)
        callee = n.callee
        if not isinstance(callee, VarNode):
            ct = self.expr(callee, scope)
            if "any" not in ct and "fn" not in ct:
                self.error(
                    "value is not callable",
                    callee.span,
                    [f"callee has type {_show(ct)}"],
                )
            return ANY
        shadowed = scope.sees(callee.name)
        f = self.functions.get(callee.name)
        if f is None and not shadowed:
            self.error(f"undefined function {callee.name}", callee.span)
        elif f is not None and not shadowed and len(f.params) != len(n.args):
            self.error(
                f"wrong number of arguments to {callee.name} "
                f"(expected {len(f.params)}, got {len(n.args)})",
                n.span,
                [
                    f"`fun {callee.name}({', '.join(f.params)})` is defined at line {f.span.line}"
                    if f.span
                    else ""
                ],
            )
        return ANY


def _stmts(body: Node):
    """All statements under ``body`` without entering nested function bodies."""
    stack = [body]
    while stack:
        n = stack.pop()
        yield n
        if isinstance(n, FunctionDefNode):
            continue
        stack.extend(
            c
            for c in n.children()
            if isinstance(
                c,
                (BlockNode, AssignNode, IfNode, WhileNode, FunctionDefNode, PrintNode),
            )
        )


def _show(t: frozenset[str]) -> str:
    return "/".join(sorted(t))


def check_program(program: ProgramNode) -> list[Diagnostic]:
    """Run the gradual checker; returns diagnostics sorted by position."""
    return Checker(program).run()
