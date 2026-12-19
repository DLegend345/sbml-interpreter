"""AST -> bytecode compiler.

Every expression leaves exactly one value on the stack; every statement leaves none.
Evaluation order matches the tree-walk interpreter exactly (e.g. the right-hand side of an
assignment before the target's base/index; the callee is resolved before the arguments).
"""

from __future__ import annotations

from .bytecode import Code, CompiledProgram, FuncDef, Instr, Op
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
from .ops import SHORT_CIRCUIT
from .spans import Span


class _Emitter:
    def __init__(self, code: Code) -> None:
        self.code = code

    def emit(self, op: Op, arg: object = None, span: Span | None = None) -> int:
        self.code.instrs.append(Instr(op, arg, span))
        return len(self.code.instrs) - 1

    def here(self) -> int:
        return len(self.code.instrs)

    def patch(self, at: int, target: int | None = None) -> None:
        target = self.here() if target is None else target
        ins = self.code.instrs[at]
        ins.arg = (target, ins.arg[1]) if ins.op is Op.JUMP_KEEP else target


class Compiler:
    def __init__(self, trace: bool = False) -> None:
        self.trace = trace  # emit TRACE hooks (they cost a dispatch per statement)

    def compile_program(self, program: ProgramNode) -> CompiledProgram:
        functions = [
            FuncDef(f.name, f.params, self.function_code(f), f.span)
            for f in program.fdefs
        ]
        main = Code("<main>", ())
        e = _Emitter(main)
        self.stmt(program.main_block, e)
        self.expr(program.main_expr, e)
        e.emit(Op.RETURN, None, program.main_expr.span)
        return CompiledProgram(main, functions)

    def function_code(self, f: FunctionDefNode) -> Code:
        code = Code(f.name, f.params)
        e = _Emitter(code)
        self.stmt(f.body, e)
        self.expr(f.ret, e)
        e.emit(Op.RETURN, None, f.ret.span)
        return code

    # ------------------------------------------------------------ expressions
    def expr(self, n: Node, e: _Emitter) -> None:
        if isinstance(n, (NumberNode, StringNode, BooleanNode)):
            value = (
                n.x
                if isinstance(n, NumberNode)
                else n.s
                if isinstance(n, StringNode)
                else n.b
            )
            e.emit(Op.CONST, value, n.span)
        elif isinstance(n, VarNode):
            e.emit(Op.LOAD, n.name, n.span)
        elif isinstance(n, ListNode):
            for item in n.items:
                self.expr(item, e)
            e.emit(Op.BUILD_LIST, len(n.items), n.span)
        elif isinstance(n, IndexNode):
            self.expr(n.base, e)
            self.expr(n.idx, e)
            e.emit(Op.INDEX, None, n.span)
        elif isinstance(n, UnaryNode):
            self.expr(n.val, e)
            e.emit(Op.UNARY, n.op, n.val.span)
        elif isinstance(n, BinaryNode):
            if n.op in SHORT_CIRCUIT:
                self.short_circuit(n, e)
            else:
                self.expr(n.l, e)
                self.expr(n.r, e)
                e.emit(Op.BINARY, n.op, n.span)
        elif isinstance(n, FunctionCallNode):
            if isinstance(n.callee, VarNode):
                e.emit(Op.RESOLVE, n.callee.name, n.callee.span)
            else:
                self.expr(n.callee, e)
            for a in n.args:
                self.expr(a, e)
            e.emit(Op.CALL, len(n.args), n.span)
        elif isinstance(n, LambdaNode):
            code = Code("<lambda>", n.params)
            le = _Emitter(code)
            self.expr(n.body, le)
            le.emit(Op.RETURN, None, n.body.span)
            e.emit(Op.MAKE_FUNC, (None, n.params, code), n.span)
        elif isinstance(n, CseStoreNode):
            self.expr(n.expr, e)
            e.emit(Op.DUP, None, n.span)
            e.emit(Op.STORE, n.name, n.span)
        else:
            raise TypeError(f"cannot compile expression {type(n).__name__}")

    def short_circuit(self, n: BinaryNode, e: _Emitter) -> None:
        what = f"{n.op} on non-bool"
        stop = n.op == "orelse"
        self.expr(n.l, e)
        e.emit(Op.CHECK_BOOL, what, n.l.span)
        jump = e.emit(Op.JUMP_KEEP, (0, stop), n.span)
        self.expr(n.r, e)
        e.emit(Op.CHECK_BOOL, what, n.r.span)
        e.patch(jump)

    # ------------------------------------------------------------ statements
    def stmt(self, n: Node, e: _Emitter) -> None:
        if self.trace and isinstance(n, STATEMENTS):
            e.emit(Op.TRACE, n, n.span)
        if isinstance(n, BlockNode):
            for s in n.stmts:
                self.stmt(s, e)
        elif isinstance(n, AssignNode):
            self.expr(n.right, e)
            left = n.left
            if isinstance(left, VarNode):
                e.emit(Op.STORE, left.name, left.span)
            elif isinstance(left, IndexNode):
                self.expr(left.base, e)
                self.expr(left.idx, e)
                e.emit(Op.STORE_INDEX, None, left.span)
            else:
                e.emit(Op.ERROR, "invalid assignment", left.span)
        elif isinstance(n, PrintNode):
            self.expr(n.expr, e)
            e.emit(Op.PRINT, None, n.span)
        elif isinstance(n, IfNode):
            self.expr(n.cond, e)
            e.emit(Op.CHECK_BOOL, "non-boolean condition in if", n.cond.span)
            to_else = e.emit(Op.JUMP_IF_FALSE, 0, n.cond.span)
            self.stmt(n.tblock, e)
            if n.eblock is not None:
                to_end = e.emit(Op.JUMP, 0, n.span)
                e.patch(to_else)
                self.stmt(n.eblock, e)
                e.patch(to_end)
            else:
                e.patch(to_else)
        elif isinstance(n, WhileNode):
            start = e.here()
            self.expr(n.cond, e)
            e.emit(Op.CHECK_BOOL, "non-boolean condition in while", n.cond.span)
            to_end = e.emit(Op.JUMP_IF_FALSE, 0, n.cond.span)
            self.stmt(n.body, e)
            e.emit(Op.JUMP, start, n.span)
            e.patch(to_end)
        elif isinstance(n, FunctionDefNode):
            code = self.function_code(n)
            e.emit(Op.MAKE_FUNC, (n.name, n.params, code), n.span)
            e.emit(Op.DEFINE, n.name, n.span)
        else:
            raise TypeError(f"cannot compile statement {type(n).__name__}")


def compile_program(program: ProgramNode, trace: bool = False) -> CompiledProgram:
    """Compile ``program``.  Pass ``trace=True`` to include per-statement ``TRACE`` hooks."""
    return Compiler(trace).compile_program(program)
