"""AST -> SBML source, for ``--show-opt`` and debugging.

Output is for reading: binary operands are parenthesised explicitly, and the optimizer's
hidden ``CseStore`` renders as ``(%cse1 := expr)`` (not valid SBML).  Strings round-trip for
ordinary text; exotic backslash sequences inherit the baseline's lossy unescaping.
"""

from __future__ import annotations

from .nodes import (
    AssignNode,
    BinaryNode,
    BlockNode,
    BooleanNode,
    CseStoreNode,
    FunctionCallNode,
    FunctionDefNode,
    IfNode,
    ImportNode,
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


def _string(s: str) -> str:
    esc = (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return f'"{esc}"'


def expr(n: Node) -> str:
    if isinstance(n, NumberNode):
        return f"({n.x})" if n.x < 0 else str(n.x)
    if isinstance(n, StringNode):
        return _string(n.s)
    if isinstance(n, BooleanNode):
        return "True" if n.b else "False"
    if isinstance(n, VarNode):
        return n.name
    if isinstance(n, ListNode):
        return "[" + ", ".join(expr(i) for i in n.items) + "]"
    if isinstance(n, IndexNode):
        return f"{expr(n.base)}[{expr(n.idx)}]"
    if isinstance(n, UnaryNode):
        return f"({n.op} {expr(n.val)})"
    if isinstance(n, BinaryNode):
        return f"({expr(n.l)} {n.op} {expr(n.r)})"
    if isinstance(n, FunctionCallNode):
        return f"{expr(n.callee)}({', '.join(expr(a) for a in n.args)})"
    if isinstance(n, LambdaNode):
        return f"(fn({', '.join(n.params)}) => {expr(n.body)})"
    if isinstance(n, CseStoreNode):
        return f"({n.name} := {expr(n.expr)})"
    raise TypeError(f"not an expression: {type(n).__name__}")


def body(b: Node, ind: int) -> list[str]:
    """The statements *inside* a block (its braces are printed by the caller)."""
    assert isinstance(b, BlockNode)
    return [line for s in b.stmts for line in stmt(s, ind)]


def stmt(n: Node, ind: int = 0) -> list[str]:
    pad = "    " * ind
    if isinstance(n, BlockNode):  # a block used as a statement keeps its braces
        return [f"{pad}{{", *body(n, ind + 1), f"{pad}}}"]
    if isinstance(n, AssignNode):
        return [f"{pad}{expr(n.left)} = {expr(n.right)};"]
    if isinstance(n, PrintNode):
        return [f"{pad}print({expr(n.expr)});"]
    if isinstance(n, IfNode):
        out = [f"{pad}if ({expr(n.cond)}) {{", *body(n.tblock, ind + 1)]
        if n.eblock is not None:
            out += [f"{pad}}} else {{", *body(n.eblock, ind + 1)]
        return [*out, f"{pad}}}"]
    if isinstance(n, WhileNode):
        return [f"{pad}while ({expr(n.cond)}) {{", *body(n.body, ind + 1), f"{pad}}}"]
    if isinstance(n, FunctionDefNode):
        head = f"{pad}fun {n.name}({', '.join(n.params)}) = {{"
        return [head, *body(n.body, ind + 1), f"{pad}}} {expr(n.ret)};"]
    raise TypeError(f"not a statement: {type(n).__name__}")


def unparse(program: ProgramNode) -> str:
    lines = [
        f"import {_string(i.path)};"
        for i in program.imports
        if isinstance(i, ImportNode)
    ]
    for f in program.fdefs:
        lines += stmt(f)
    lines += ["{", *body(program.main_block, 1), f"}} {expr(program.main_expr)};"]
    return "\n".join(lines)
