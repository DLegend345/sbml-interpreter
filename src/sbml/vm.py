"""Stack-based virtual machine.

Operator semantics come from :mod:`sbml.ops` and environments/closures from :mod:`sbml.env`,
the same modules the tree-walk interpreter uses, so the backends differ only in *control
flow*: this VM executes the flat instruction stream with an explicit operand stack and
program counter.  (Calls recurse on the host stack, one :meth:`VM.exec` per SBML frame; the
call-depth limit keeps that bounded.)
"""

from __future__ import annotations

from typing import Any

from . import ops
from .bytecode import Code, CompiledProgram, Op
from .diagnostics import SBMLRuntimeError
from .env import MAX_CALL_DEPTH, Closure, Scope, assign, define, lookup, resolve_callee
from .interp import Tracer, describe_stmt


class VM:
    def __init__(
        self,
        out: Any = None,
        tracer: Tracer | None = None,
        max_depth: int = MAX_CALL_DEPTH,
    ):
        self.out = out
        self.tracer = tracer
        self.max_depth = max_depth
        self.depth = 0
        self.functions: dict[str, Closure] = {}
        self.globals = Scope()

    def run(self, prog: CompiledProgram) -> Any:
        self.functions.clear()
        for f in prog.functions:
            if f.name in self.functions:
                raise SBMLRuntimeError(f"duplicate function {f.name}", f.span)
            self.functions[f.name] = Closure(f.name, f.params, f.code, None)
        self.globals = Scope()
        self.depth = 0
        try:
            return self.exec(prog.main, self.globals)
        except RecursionError:
            raise SBMLRuntimeError(
                "stack overflow (expression nested too deeply)"
            ) from None

    # ------------------------------------------------------------ calls
    def call(self, fn: Any, args: list[Any], span: Any) -> Any:
        name = (fn.name or "<lambda>") if isinstance(fn, Closure) else "?"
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
            raise e.at(span) from None
        frame = Scope(fn.env)
        for pname, val in zip(fn.params, args, strict=True):
            frame.vars[pname] = val
        self.depth += 1
        try:
            return self.exec(fn.proto, frame)
        except SBMLRuntimeError as e:
            e.frames.append((name, span))
            raise
        finally:
            self.depth -= 1

    # ------------------------------------------------------------ the interpreter loop
    @staticmethod
    def prepare(code: Code) -> tuple[list[int], list[Any], list[Any]]:
        """Flatten ``code`` into parallel (opcode-int, argument, span) lists, once.

        Opcodes become plain ints and binary operators are resolved to their implementation
        here, so the hot loop does no attribute lookups and no dict lookups for operators.
        """
        codes: list[int] = []
        args: list[Any] = []
        spans: list[Any] = []
        for ins in code.instrs:
            arg = ins.arg
            if ins.op is Op.BINARY and arg in ops.BINARY:
                arg = ops.BINARY[arg]
            codes.append(int(ins.op))
            args.append(arg)
            spans.append(ins.span)
        code.prepared = (codes, args, spans)
        return code.prepared

    def exec(self, code: Code, scope: Scope) -> Any:
        codes, args_, spans = code.prepared or self.prepare(code)
        stack: list[Any] = []
        push, pop = stack.append, stack.pop
        ip = 0
        try:
            while True:
                op = codes[ip]
                arg = args_[ip]
                ip += 1
                # Ordered roughly by dynamic frequency; plain int compares, no lookups.
                if op == LOAD:
                    push(lookup(scope, arg))
                elif op == CONST:
                    push(arg)
                elif op == BINARY:
                    b = pop()
                    a = pop()
                    push(arg(a, b) if callable(arg) else ops.binary_op(arg, a, b))
                elif op == STORE:
                    assign(scope, arg, pop())
                elif op == JUMP_IF_FALSE:
                    if not pop():
                        ip = arg
                elif op == CHECK_BOOL:
                    ops.check_bool(stack[-1], arg)
                elif op == JUMP:
                    ip = arg
                elif op == INDEX:
                    i = pop()
                    b = pop()
                    push(ops.index_get(b, i))
                elif op == RESOLVE:
                    push(resolve_callee(scope, arg, self.functions))
                elif op == CALL:
                    n = arg
                    cargs = stack[len(stack) - n :] if n else []
                    del stack[len(stack) - n :]
                    fn = pop()
                    push(self.call(fn, cargs, spans[ip - 1]))
                elif op == RETURN:
                    return pop()
                elif op == PRINT:
                    ops.write_value(pop(), self.out)
                elif op == UNARY:
                    push(ops.unary_op(arg, pop()))
                elif op == JUMP_KEEP:
                    target, stop = arg
                    if stack[-1] is stop:
                        ip = target
                    else:
                        pop()
                elif op == STORE_INDEX:
                    i = pop()
                    b = pop()
                    ops.index_set(b, i, pop())
                elif op == BUILD_LIST:
                    n = arg
                    items = stack[len(stack) - n :] if n else []
                    del stack[len(stack) - n :]
                    push(items)
                elif op == MAKE_FUNC:
                    name, params, proto = arg
                    push(Closure(name, params, proto, scope))
                elif op == DEFINE:
                    define(scope, arg, pop())
                elif op == TRACE:
                    if self.tracer is not None:
                        self.tracer(describe_stmt(arg))
                elif op == POP:
                    pop()
                elif op == DUP:
                    push(stack[-1])
                elif op == ERROR:
                    raise SBMLRuntimeError(arg)
                else:  # pragma: no cover - compiler bug
                    raise AssertionError(f"bad opcode {op}")
        except SBMLRuntimeError as e:
            raise e.at(spans[ip - 1]) from None


# Opcodes as module-level ints: a global load plus an int compare is the cheapest dispatch
# CPython offers without a computed goto.
LOAD, CONST, BINARY, STORE = int(Op.LOAD), int(Op.CONST), int(Op.BINARY), int(Op.STORE)
JUMP_IF_FALSE, CHECK_BOOL, JUMP = (
    int(Op.JUMP_IF_FALSE),
    int(Op.CHECK_BOOL),
    int(Op.JUMP),
)
INDEX, RESOLVE, CALL, RETURN = (
    int(Op.INDEX),
    int(Op.RESOLVE),
    int(Op.CALL),
    int(Op.RETURN),
)
PRINT, UNARY, JUMP_KEEP, STORE_INDEX = (
    int(Op.PRINT),
    int(Op.UNARY),
    int(Op.JUMP_KEEP),
    int(Op.STORE_INDEX),
)
BUILD_LIST, MAKE_FUNC, DEFINE, TRACE = (
    int(Op.BUILD_LIST),
    int(Op.MAKE_FUNC),
    int(Op.DEFINE),
    int(Op.TRACE),
)
POP, DUP, ERROR = int(Op.POP), int(Op.DUP), int(Op.ERROR)
