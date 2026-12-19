"""Tree-walking evaluator (the reference execution backend)."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

from . import ops
from .diagnostics import SBMLRuntimeError
from .env import (
    MAX_CALL_DEPTH,
    Closure,
    Scope,
    assign,
    define,
    lookup,
    resolve_callee,
)
from .nodes import (
    STATEMENTS,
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

Tracer = Callable[[str], None]


def describe_stmt(node: Node) -> str:
    """One-line, source-anchored description used by ``--trace``."""
    sp = node.span
    where = f"{sp.line}:{sp.col}" if sp and sp.source else "?"
    text = ""
    if sp and sp.source:
        text = sp.text().strip().splitlines()[0] if sp.text().strip() else ""
        if len(text) > 60:
            text = text[:57] + "..."
    return f"{where:>7}  {type(node).__name__.removesuffix('Node').lower():<8} {text}"


class Interpreter:
    def __init__(
        self,
        out: Any = None,
        tracer: Tracer | None = None,
        max_depth: int = MAX_CALL_DEPTH,
    ) -> None:
        self.out = out
        self.tracer = tracer
        self.max_depth = max_depth
        self.depth = 0
        self.functions: dict[str, Closure] = {}
        self.globals = Scope()
        self._dispatch: dict[type, Callable[[Any, Scope], Any]] = {
            cls: getattr(self, "eval_" + cls.__name__)
            for cls in (
                NumberNode,
                StringNode,
                BooleanNode,
                ListNode,
                VarNode,
                IndexNode,
                UnaryNode,
                BinaryNode,
                FunctionCallNode,
                LambdaNode,
                BlockNode,
                AssignNode,
                PrintNode,
                IfNode,
                WhileNode,
                FunctionDefNode,
                CseStoreNode,
            )
        }

    # ------------------------------------------------------------ entry points
    def run_program(self, program: ProgramNode) -> Any:
        """Run a whole program; returns the value of the final expression."""
        self.functions.clear()
        for f in program.fdefs:
            if f.name in self.functions:
                raise SBMLRuntimeError(f"duplicate function {f.name}", f.span)
            self.functions[f.name] = Closure(f.name, f.params, f, None)
        self.globals = Scope()
        self.depth = 0
        try:
            self.eval(program.main_block, self.globals)
            return self.eval(program.main_expr, self.globals)
        except RecursionError:
            raise SBMLRuntimeError(
                "stack overflow (expression nested too deeply)"
            ) from None

    def eval(self, node: Node, scope: Scope) -> Any:
        fn = self._dispatch.get(type(node))
        if fn is None:
            raise SBMLRuntimeError(f"cannot evaluate {node}", node.span)
        if self.tracer is not None and isinstance(node, STATEMENTS):
            self.tracer(describe_stmt(node))
        return fn(node, scope)

    # ------------------------------------------------------------ expressions
    def eval_NumberNode(self, n: NumberNode, scope: Scope) -> Any:
        return n.x

    def eval_StringNode(self, n: StringNode, scope: Scope) -> Any:
        return n.s

    def eval_BooleanNode(self, n: BooleanNode, scope: Scope) -> Any:
        return n.b

    def eval_ListNode(self, n: ListNode, scope: Scope) -> Any:
        return [self.eval(e, scope) for e in n.items]

    def eval_VarNode(self, n: VarNode, scope: Scope) -> Any:
        try:
            return lookup(scope, n.name)
        except SBMLRuntimeError as e:
            raise e.at(n.span) from None

    def eval_IndexNode(self, n: IndexNode, scope: Scope) -> Any:
        b = self.eval(n.base, scope)
        i = self.eval(n.idx, scope)
        try:
            return ops.index_get(b, i)
        except SBMLRuntimeError as e:
            raise e.at(n.span) from None

    def eval_UnaryNode(self, n: UnaryNode, scope: Scope) -> Any:
        v = self.eval(n.val, scope)
        try:
            return ops.unary_op(n.op, v)
        except SBMLRuntimeError as e:
            raise e.at(n.val.span) from None

    def eval_BinaryNode(self, n: BinaryNode, scope: Scope) -> Any:
        if n.op in ops.SHORT_CIRCUIT:
            return self._short_circuit(n, scope)
        a = self.eval(n.l, scope)
        b = self.eval(n.r, scope)
        try:
            return ops.binary_op(n.op, a, b)
        except SBMLRuntimeError as e:
            raise e.at(n.span) from None

    def _short_circuit(self, n: BinaryNode, scope: Scope) -> bool:
        stop_on = n.op == "orelse"
        what = f"{n.op} on non-bool"
        a = self.eval(n.l, scope)
        self._need_bool(a, what, n.l)
        if a is stop_on:
            return stop_on
        b = self.eval(n.r, scope)
        self._need_bool(b, what, n.r)
        return b

    @staticmethod
    def _need_bool(v: Any, what: str, node: Node) -> None:
        try:
            ops.check_bool(v, what)
        except SBMLRuntimeError as e:
            raise e.at(node.span) from None

    def eval_CseStoreNode(self, n: CseStoreNode, scope: Scope) -> Any:
        v = self.eval(n.expr, scope)
        assign(scope, n.name, v)
        return v

    def eval_LambdaNode(self, n: LambdaNode, scope: Scope) -> Any:
        return Closure(None, n.params, n, scope)

    def eval_FunctionCallNode(self, n: FunctionCallNode, scope: Scope) -> Any:
        if isinstance(n.callee, VarNode):
            try:
                fn = resolve_callee(scope, n.callee.name, self.functions)
            except SBMLRuntimeError as e:
                raise e.at(n.callee.span) from None
        else:
            fn = self.eval(n.callee, scope)
        args = [self.eval(a, scope) for a in n.args]
        return self.call(fn, args, n)

    def call(self, fn: Any, args: list[Any], site: Node) -> Any:
        name = fn.name or "<lambda>" if isinstance(fn, Closure) else "?"
        try:
            if not isinstance(fn, Closure):
                raise SBMLRuntimeError("value is not callable")
            if len(args) != len(fn.params):
                raise SBMLRuntimeError(
                    f"wrong number of arguments to {name} "
                    f"(expected {len(fn.params)}, got {len(args)})"
                )
            if self.depth >= self.max_depth:
                raise SBMLRuntimeError(
                    f"maximum call depth ({self.max_depth}) exceeded"
                )
        except SBMLRuntimeError as e:
            raise e.at(site.span) from None
        frame = Scope(fn.env)
        for pname, val in zip(fn.params, args, strict=True):
            frame.vars[pname] = val
        self.depth += 1
        try:
            proto = fn.proto
            if isinstance(proto, FunctionDefNode):
                self.eval(proto.body, frame)
                return self.eval(proto.ret, frame)
            return self.eval(proto.body, frame)
        except SBMLRuntimeError as e:
            e.frames.append((name, site.span))
            raise
        finally:
            self.depth -= 1

    # ------------------------------------------------------------ statements
    def eval_BlockNode(self, n: BlockNode, scope: Scope) -> None:
        for s in n.stmts:
            self.eval(s, scope)

    def eval_AssignNode(self, n: AssignNode, scope: Scope) -> None:
        v = self.eval(n.right, scope)
        left = n.left
        if isinstance(left, VarNode):
            assign(scope, left.name, v)
            return
        if isinstance(left, IndexNode):
            base = self.eval(left.base, scope)
            idx = self.eval(left.idx, scope)
            try:
                ops.index_set(base, idx, v)
            except SBMLRuntimeError as e:
                raise e.at(left.span) from None
            return
        raise SBMLRuntimeError("invalid assignment", left.span)

    def eval_PrintNode(self, n: PrintNode, scope: Scope) -> None:
        v = self.eval(n.expr, scope)
        try:
            ops.write_value(v, self.out)
        except SBMLRuntimeError as e:
            raise e.at(n.span) from None

    def _cond(self, cond: Node, scope: Scope, what: str) -> bool:
        c = self.eval(cond, scope)
        self._need_bool(c, what, cond)
        return c

    def eval_IfNode(self, n: IfNode, scope: Scope) -> None:
        if self._cond(n.cond, scope, "non-boolean condition in if"):
            self.eval(n.tblock, scope)
        elif n.eblock is not None:
            self.eval(n.eblock, scope)

    def eval_WhileNode(self, n: WhileNode, scope: Scope) -> None:
        while self._cond(n.cond, scope, "non-boolean condition in while"):
            self.eval(n.body, scope)

    def eval_FunctionDefNode(self, n: FunctionDefNode, scope: Scope) -> None:
        # Nested ``fun``: bind a closure over the current scope (so it can recurse by name).
        define(scope, n.name, Closure(n.name, n.params, n, scope))


def ensure_recursion_headroom(limit: int = 30000) -> None:
    """Deep SBML recursion needs a deeper Python stack than the default."""
    if sys.getrecursionlimit() < limit:
        sys.setrecursionlimit(limit)
