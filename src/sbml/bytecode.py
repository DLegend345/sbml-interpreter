"""Bytecode format for the stack VM.

A :class:`Code` object is a flat list of :class:`Instr` (opcode, argument, source span).  The
span of each instruction is exactly the span the tree-walk interpreter would attach to the
same runtime error, so both backends report identical diagnostics.

Stack effects (``->`` is before/after, top of stack on the right)::

    CONST v        -> v                 LOAD name      -> value
    STORE name     v ->                 DUP            v -> v v
    POP            v ->                 BUILD_LIST n   e1..en -> list
    INDEX          b i -> b[i]          STORE_INDEX    v b i ->        (b[i] = v)
    UNARY op       v -> r               BINARY op      a b -> r
    CHECK_BOOL msg v -> v   (peek; errors if v is not a bool)
    JUMP t                              JUMP_IF_FALSE t  c ->          (pops)
    JUMP_KEEP (t, k)  v -> v | -        if v is k jump to t keeping v, else pop it
    RESOLVE name   -> closure           (variable holding a function, else top-level fun)
    CALL argc      f a1..an -> result
    MAKE_FUNC (name, params, code) -> closure over the current scope
    DEFINE name    closure ->           PRINT  v ->
    TRACE node                          ERROR msg      (raise a runtime error)
    RETURN         v -> (leaves the frame)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, auto
from typing import Any

from .spans import Span


class Op(IntEnum):
    CONST = auto()
    LOAD = auto()
    STORE = auto()
    DUP = auto()
    POP = auto()
    BUILD_LIST = auto()
    INDEX = auto()
    STORE_INDEX = auto()
    UNARY = auto()
    BINARY = auto()
    CHECK_BOOL = auto()
    JUMP = auto()
    JUMP_IF_FALSE = auto()
    JUMP_KEEP = auto()
    RESOLVE = auto()
    CALL = auto()
    MAKE_FUNC = auto()
    DEFINE = auto()
    PRINT = auto()
    TRACE = auto()
    ERROR = auto()
    RETURN = auto()


JUMPS = (Op.JUMP, Op.JUMP_IF_FALSE, Op.JUMP_KEEP)


@dataclass(slots=True)
class Instr:
    op: Op
    arg: Any = None
    span: Span | None = None


@dataclass
class Code:
    name: str
    params: tuple[str, ...]
    instrs: list[Instr] = field(default_factory=list)
    # Flat parallel arrays built lazily by the VM (opcodes as ints, pre-resolved arguments,
    # spans); never part of equality or repr.
    prepared: Any = field(default=None, repr=False, compare=False)


@dataclass
class FuncDef:
    name: str
    params: tuple[str, ...]
    code: Code
    span: Span | None


@dataclass
class CompiledProgram:
    main: Code
    functions: list[FuncDef]


def _fmt_arg(ins: Instr) -> str:
    a = ins.arg
    if ins.op is Op.JUMP_KEEP:
        return f"-> {a[0]}  keep-if {a[1]}"
    if ins.op in JUMPS:
        return f"-> {a}"
    if ins.op is Op.MAKE_FUNC:
        name, params, code = a
        return f"{name or '<lambda>'}/{len(params)}  ({len(code.instrs)} instrs)"
    if ins.op is Op.TRACE:
        return type(a).__name__
    return "" if a is None else repr(a)


def disassemble(prog: CompiledProgram) -> str:
    """Human-readable listing of every code object in the program."""
    out: list[str] = []
    seen: list[tuple[str, Code]] = []

    def listing(title: str, code: Code) -> None:
        out.append(f"== {title} ==")
        for i, ins in enumerate(code.instrs):
            if ins.op is Op.TRACE:
                continue  # trace hooks are noise in a listing
            loc = (
                f"{ins.span.line}:{ins.span.col}"
                if ins.span and ins.span.source
                else ""
            )
            out.append(f"{i:4}  {loc:>7}  {ins.op.name:<14}{_fmt_arg(ins)}")
            if ins.op is Op.MAKE_FUNC:
                seen.append((f"{title}.{ins.arg[0] or '<lambda>'}", ins.arg[2]))
        out.append("")

    for f in prog.functions:
        listing(f"fun {f.name}({', '.join(f.params)})", f.code)
    listing("main", prog.main)
    while seen:
        title, code = seen.pop(0)
        listing(title, code)
    return "\n".join(out).rstrip()
