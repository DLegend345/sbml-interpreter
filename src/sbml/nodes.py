"""Immutable, span-carrying AST nodes.

Node attribute names and ``str()`` labels match the original baseline, so ``-P``/``--dump-ast``
output for legacy-compatible programs is byte-for-byte identical.  Nodes are pure data:
evaluation lives in :mod:`sbml.interp`, compilation in :mod:`sbml.compiler`, and rewrites in
:mod:`sbml.opt`.  Sequences are tuples so nodes are hashable and structurally comparable
(``span`` is excluded from equality).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .spans import Span


@dataclass(frozen=True)
class Node:
    span: Span | None = field(default=None, compare=False, repr=False, kw_only=True)

    def children(self) -> tuple[Node, ...]:
        return ()

    def label(self) -> str:
        return type(self).__name__

    def __str__(self) -> str:
        return self.label()


# ---------------------------------------------------------------- literals / variables
@dataclass(frozen=True)
class NumberNode(Node):
    x: int

    def label(self) -> str:
        return f"Number({self.x})"


@dataclass(frozen=True)
class StringNode(Node):
    s: str

    def label(self) -> str:
        return f"String({self.s!r})"


@dataclass(frozen=True)
class BooleanNode(Node):
    b: bool

    def label(self) -> str:
        return f"Boolean({self.b})"


@dataclass(frozen=True)
class ListNode(Node):
    items: tuple[Node, ...]

    def children(self) -> tuple[Node, ...]:
        return self.items

    def label(self) -> str:
        return f"List({len(self.items)} elts)"


@dataclass(frozen=True)
class VarNode(Node):
    name: str

    def label(self) -> str:
        return f"Var({self.name})"


# ---------------------------------------------------------------- expressions
@dataclass(frozen=True)
class IndexNode(Node):
    base: Node
    idx: Node

    def children(self) -> tuple[Node, ...]:
        return (self.base, self.idx)

    def label(self) -> str:
        return "Index"


@dataclass(frozen=True)
class UnaryNode(Node):
    op: str
    val: Node

    def children(self) -> tuple[Node, ...]:
        return (self.val,)

    def label(self) -> str:
        return f"Unary({self.op})"


@dataclass(frozen=True)
class BinaryNode(Node):
    op: str
    l: Node  # noqa: E741 - attribute names mirror the baseline AST
    r: Node

    def children(self) -> tuple[Node, ...]:
        return (self.l, self.r)

    def label(self) -> str:
        return f"Binary({self.op})"


@dataclass(frozen=True)
class FunctionCallNode(Node):
    """``callee(args...)``.  The baseline only had ``name(args)``; ``callee`` generalises it."""

    callee: Node
    args: tuple[Node, ...]

    @property
    def name(self) -> str | None:
        return self.callee.name if isinstance(self.callee, VarNode) else None

    def children(self) -> tuple[Node, ...]:
        # The baseline dump shape: ``Call(f)`` with only the arguments as children.
        if isinstance(self.callee, VarNode):
            return self.args
        return (self.callee, *self.args)

    def label(self) -> str:
        return f"Call({self.name})" if self.name is not None else "Call"


@dataclass(frozen=True)
class CseStoreNode(Node):
    """Optimizer-internal: evaluate ``expr``, remember it in hidden variable ``name``, yield it.

    Later occurrences of the same pure expression are replaced by ``VarNode(name)``.  Hidden
    names start with ``%`` so they can never collide with source identifiers.
    """

    name: str
    expr: Node

    def children(self) -> tuple[Node, ...]:
        return (self.expr,)

    def label(self) -> str:
        return f"CseStore({self.name})"


@dataclass(frozen=True)
class LambdaNode(Node):
    """Anonymous function ``fn (params) => expr``; closes over its defining scope."""

    params: tuple[str, ...]
    body: Node

    def children(self) -> tuple[Node, ...]:
        return (self.body,)

    def label(self) -> str:
        return f"Lambda/{len(self.params)}"


# ---------------------------------------------------------------- statements
@dataclass(frozen=True)
class BlockNode(Node):
    stmts: tuple[Node, ...]

    def children(self) -> tuple[Node, ...]:
        return self.stmts

    def label(self) -> str:
        return f"Block({len(self.stmts)} stmts)"


@dataclass(frozen=True)
class AssignNode(Node):
    left: Node
    right: Node

    def children(self) -> tuple[Node, ...]:
        return (self.left, self.right)

    def label(self) -> str:
        return "Assign"


@dataclass(frozen=True)
class PrintNode(Node):
    expr: Node

    def children(self) -> tuple[Node, ...]:
        return (self.expr,)

    def label(self) -> str:
        return "Print"


@dataclass(frozen=True)
class IfNode(Node):
    cond: Node
    tblock: Node
    eblock: Node | None = None

    def children(self) -> tuple[Node, ...]:
        return (self.cond, self.tblock) + ((self.eblock,) if self.eblock is not None else ())

    def label(self) -> str:
        return "If"


@dataclass(frozen=True)
class WhileNode(Node):
    cond: Node
    body: Node

    def children(self) -> tuple[Node, ...]:
        return (self.cond, self.body)

    def label(self) -> str:
        return "While"


@dataclass(frozen=True)
class FunctionDefNode(Node):
    """``fun name(params) = { body } ret;``  (top level = isolated; nested = closure)."""

    name: str
    params: tuple[str, ...]
    body: BlockNode
    ret: Node

    def children(self) -> tuple[Node, ...]:
        return (self.body, self.ret)

    def label(self) -> str:
        return f"FunctionDef({self.name}/{len(self.params)})"


@dataclass(frozen=True)
class ImportNode(Node):
    path: str

    def label(self) -> str:
        return f"Import({self.path!r})"


@dataclass(frozen=True)
class ProgramNode(Node):
    fdefs: tuple[FunctionDefNode, ...]
    main_block: BlockNode
    main_expr: Node
    imports: tuple[ImportNode, ...] = ()

    def children(self) -> tuple[Node, ...]:
        return (*self.imports, *self.fdefs, self.main_block, self.main_expr)

    def label(self) -> str:
        return f"Program({len(self.fdefs)} functions)"


STATEMENTS = (AssignNode, PrintNode, IfNode, WhileNode, BlockNode, FunctionDefNode)


def dump_ast(node: Node, indent: int = 0, spans: bool = False) -> str:
    """Render the tree in the baseline ``-P`` format (optionally annotated with spans)."""
    lines: list[str] = []

    def walk(n: Node, depth: int) -> None:
        text = "  " * depth + str(n)
        if spans and n.span is not None:
            text += f"    @{n.span}"
        lines.append(text)
        for ch in n.children():
            walk(ch, depth + 1)

    walk(node, indent)
    return "\n".join(lines)


def print_ast(node: Node, indent: int = 0, spans: bool = False, file: Any = None) -> None:
    print(dump_ast(node, indent, spans), file=file)
