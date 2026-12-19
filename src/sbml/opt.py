"""AST optimization passes.  Every pass preserves observable behaviour, errors included.

``fold``   constant folding.  A fold is attempted with the *real* operator semantics
           (:mod:`sbml.ops`); if that would raise (``1 div 0``, ``'a' + 1``) the expression is
           left alone so the error still happens at run time, at the same span.
``dead``   dead-branch elimination: ``if``/``while`` on a literal boolean, and flattening of
           nested blocks (blocks do not create scopes in SBML, so this is always safe).
``cse``    common-subexpression elimination inside one expression.  Only *pure* expressions
           (literals, variables, unary/binary operators, indexing) are shared; a root
           containing any call is skipped, because a call could mutate a captured variable
           between two occurrences.  Occurrences under the right operand of ``andalso`` /
           ``orelse`` are ignored (they may not run).  The first occurrence in evaluation
           order becomes ``CseStore`` and later ones read the hidden variable, so evaluation
           order, and therefore which error is raised first, is unchanged.
"""

from __future__ import annotations

from dataclasses import fields, replace
from typing import Any

from . import ops
from .diagnostics import SBMLRuntimeError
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

MAX_FOLD_BITS = 4096
MAX_FOLD_LEN = 1024
ALL_PASSES = ("fold", "dead", "cse")
Literal = (NumberNode, StringNode, BooleanNode)


def map_children(node: Node, f: Any) -> Node:
    """Rebuild ``node`` with ``f`` applied to every child node (``span`` is preserved)."""
    changes: dict[str, Any] = {}
    for fld in fields(node):
        v = getattr(node, fld.name)
        if isinstance(v, Node):
            nv = f(v)
            if nv is not v:
                changes[fld.name] = nv
        elif isinstance(v, tuple) and v and all(isinstance(x, Node) for x in v):
            nt = tuple(f(x) for x in v)
            if any(a is not b for a, b in zip(nt, v, strict=True)):
                changes[fld.name] = nt
    return replace(node, **changes) if changes else node


def literal_value(n: Node) -> tuple[bool, Any]:
    if isinstance(n, NumberNode):
        return True, n.x
    if isinstance(n, StringNode):
        return True, n.s
    if isinstance(n, BooleanNode):
        return True, n.b
    return False, None


def make_literal(v: Any, like: Node) -> Node | None:
    """Turn a folded Python value back into a literal node (``None`` if it cannot be one)."""
    if type(v) is bool:
        return BooleanNode(v, span=like.span)
    if type(v) is int and v.bit_length() <= MAX_FOLD_BITS:
        return NumberNode(v, span=like.span)
    if type(v) is str and len(v) <= MAX_FOLD_LEN:
        return StringNode(v, span=like.span)
    return None  # floats (2^-1), lists (reference values) and oversized results stay symbolic


class Optimizer:
    def __init__(self, passes: tuple[str, ...] = ALL_PASSES) -> None:
        unknown = set(passes) - set(ALL_PASSES)
        if unknown:
            raise ValueError(
                f"unknown optimization pass(es): {', '.join(sorted(unknown))}"
            )
        self.passes = passes
        self.stats = {"folded": 0, "dead_branches": 0, "blocks_flattened": 0, "cse": 0}
        self._tmp = 0

    def run(self, program: ProgramNode) -> ProgramNode:
        node: Node = program
        for _ in range(
            4
        ):  # fold and dead-branch feed each other; converges in 1-2 rounds
            before = node
            if "fold" in self.passes:
                node = self.fold(node)
            if "dead" in self.passes:
                node = self.dead(node)
            if node == before:
                break
        if "cse" in self.passes:
            node = self.cse_pass(node)
        assert isinstance(node, ProgramNode)
        return node

    # ------------------------------------------------------------ constant folding
    def fold(self, n: Node) -> Node:
        n = map_children(n, self.fold)
        if isinstance(n, BinaryNode):
            return self._fold_binary(n)
        if isinstance(n, UnaryNode):
            ok, v = literal_value(n.val)
            if ok:
                try:
                    lit = make_literal(ops.unary_op(n.op, v), n)
                except SBMLRuntimeError:
                    return n
                if lit is not None:
                    self.stats["folded"] += 1
                    return lit
        elif (
            isinstance(n, IndexNode)
            and isinstance(n.base, StringNode)
            and isinstance(n.idx, NumberNode)
        ):
            try:
                lit = make_literal(ops.index_get(n.base.s, n.idx.x), n)
            except SBMLRuntimeError:
                return n
            if lit is not None:
                self.stats["folded"] += 1
                return lit
        return n

    def _fold_binary(self, n: BinaryNode) -> Node:
        lok, lv = literal_value(n.l)
        if n.op in ops.SHORT_CIRCUIT:
            # `False andalso e` / `True orelse e` never evaluate `e`; the result is fixed.
            if isinstance(n.l, BooleanNode):
                if lv is (n.op == "orelse"):
                    self.stats["folded"] += 1
                    return BooleanNode(lv, span=n.span)
                if isinstance(
                    n.r, BooleanNode
                ):  # `True andalso b` / `False orelse b` is just b
                    self.stats["folded"] += 1
                    return BooleanNode(n.r.b, span=n.span)
            return n
        rok, rv = literal_value(n.r)
        if not (lok and rok):
            return n
        try:
            lit = make_literal(ops.binary_op(n.op, lv, rv), n)
        except SBMLRuntimeError:
            return n
        if lit is None:
            return n
        self.stats["folded"] += 1
        return lit

    # ------------------------------------------------------------ dead branches / flattening
    def dead(self, n: Node) -> Node:
        n = map_children(n, self.dead)
        if isinstance(n, IfNode) and isinstance(n.cond, BooleanNode):
            self.stats["dead_branches"] += 1
            if n.cond.b:
                return n.tblock
            return n.eblock if n.eblock is not None else BlockNode((), span=n.span)
        if (
            isinstance(n, WhileNode)
            and isinstance(n.cond, BooleanNode)
            and not n.cond.b
        ):
            self.stats["dead_branches"] += 1
            return BlockNode((), span=n.span)
        if isinstance(n, BlockNode):
            flat: list[Node] = []
            changed = False
            for s in n.stmts:
                if isinstance(s, BlockNode):
                    self.stats["blocks_flattened"] += 1
                    changed = True
                    flat.extend(s.stmts)
                else:
                    flat.append(s)
            if changed:
                return replace(n, stmts=tuple(flat))
        return n

    # ------------------------------------------------------------ CSE
    def cse_pass(self, n: Node) -> Node:
        n = map_children(n, self.cse_pass)
        if isinstance(n, AssignNode):
            return replace(n, right=self.cse_root(n.right))
        if isinstance(n, PrintNode):
            return replace(n, expr=self.cse_root(n.expr))
        if isinstance(n, (IfNode, WhileNode)):
            return replace(n, cond=self.cse_root(n.cond))
        if isinstance(n, FunctionDefNode):
            return replace(n, ret=self.cse_root(n.ret))
        if isinstance(n, LambdaNode):
            return replace(n, body=self.cse_root(n.body))
        if isinstance(n, ProgramNode):
            return replace(n, main_expr=self.cse_root(n.main_expr))
        return n

    def cse_root(self, root: Node) -> Node:
        if _contains(root, FunctionCallNode):
            return root
        while True:
            counts: dict[Node, int] = {}
            _collect(root, counts)
            dups = [x for x, c in counts.items() if c > 1]
            if not dups:
                return root
            target = max(dups, key=_size)
            self._tmp += 1
            name = f"%cse{self._tmp}"
            seen = [False]

            def rewrite(
                x: Node,
                target: Node = target,
                name: str = name,
                seen: list[bool] = seen,
            ) -> Node:
                if x == target and _pure(x):
                    if seen[0]:
                        return VarNode(name, span=x.span)
                    seen[0] = True
                    return CseStoreNode(name, map_children(x, rewrite), span=x.span)
                return _rewrite_unconditional(x, rewrite)

            root = rewrite(root)
            self.stats["cse"] += 1


def _contains(n: Node, cls: type) -> bool:
    return isinstance(n, cls) or any(_contains(c, cls) for c in n.children())


def _size(n: Node) -> int:
    return 1 + sum(_size(c) for c in n.children())


def _pure(n: Node) -> bool:
    if isinstance(n, (NumberNode, StringNode, BooleanNode, VarNode)):
        return True
    if isinstance(n, (UnaryNode, BinaryNode, IndexNode)):
        return all(_pure(c) for c in n.children())
    return False


def _candidate(n: Node) -> bool:
    return isinstance(n, (UnaryNode, BinaryNode, IndexNode)) and _pure(n)


def _unconditional_children(n: Node) -> tuple[Node, ...]:
    """Children that always run when ``n`` runs (the right side of andalso/orelse may not)."""
    if isinstance(n, BinaryNode) and n.op in ops.SHORT_CIRCUIT:
        return (n.l,)
    if isinstance(n, (LambdaNode, CseStoreNode)):
        return () if isinstance(n, LambdaNode) else (n.expr,)
    return n.children()


def _collect(n: Node, counts: dict[Node, int]) -> None:
    for c in _unconditional_children(n):
        _collect(c, counts)
    if _candidate(n):
        counts[n] = counts.get(n, 0) + 1


def _rewrite_unconditional(n: Node, rewrite: Any) -> Node:
    """Apply ``rewrite`` (in evaluation order) to unconditional children only."""
    if isinstance(n, BinaryNode) and n.op in ops.SHORT_CIRCUIT:
        return replace(n, l=rewrite(n.l))
    if isinstance(n, (LambdaNode,)):
        return n
    if isinstance(n, ListNode):
        return replace(n, items=tuple(rewrite(c) for c in n.items))
    return map_children(n, rewrite)


def optimize(program: ProgramNode, passes: tuple[str, ...] = ALL_PASSES) -> ProgramNode:
    return Optimizer(passes).run(program)
