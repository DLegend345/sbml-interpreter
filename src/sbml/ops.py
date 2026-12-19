"""Operator semantics shared by the AST evaluator, the VM, and the constant folder.

There is exactly one implementation of "what does ``a + b`` do", so the two execution
backends cannot drift apart on operator behaviour (differential tests then really exercise
the compiler and control flow).

Bug-compatible with the baseline on purpose (documented in the README): ``bool`` is an ``int`` here
(``1+True`` is 2), and ``2^-1`` yields a Python float.  Two guards turn the baseline *hangs* into
errors: absurdly large ``^`` results and absurdly large sequence repetitions.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .diagnostics import SBMLRuntimeError

MAX_POW_BITS = 1_000_000
MAX_REPEAT = 10_000_000


def err(msg: str) -> SBMLRuntimeError:
    return SBMLRuntimeError(msg)


def check_bool(v: Any, what: str) -> bool:
    if not isinstance(v, bool):
        raise err(what)
    return v


def unary_op(op: str, v: Any) -> Any:
    if op == "not":
        check_bool(v, "not on non-bool")
        return not v
    raise err(f"unknown unary op {op}")


def _guard_repeat(seq: Any, n: int) -> None:
    if n > 0 and len(seq) * n > MAX_REPEAT:
        raise err("repetition result too large")


def _add(a: Any, b: Any) -> Any:
    if isinstance(a, int) and isinstance(b, int):
        return a + b
    if isinstance(a, str) and isinstance(b, str):
        return a + b
    if isinstance(a, list) and isinstance(b, list):
        return a + b
    raise err("type error for +")


def _sub(a: Any, b: Any) -> Any:
    if isinstance(a, int) and isinstance(b, int):
        return a - b
    raise err("type error for -")


def _mul(a: Any, b: Any) -> Any:
    if isinstance(a, int) and isinstance(b, int):
        return a * b
    if isinstance(a, (str, list)) and isinstance(b, int):
        _guard_repeat(a, b)
        return a * b
    raise err("type error for *")


def _div(a: Any, b: Any) -> Any:
    if not (isinstance(a, int) and isinstance(b, int)):
        raise err("type error for div")
    if b == 0:
        raise err("divide by zero")
    return a // b


def _mod(a: Any, b: Any) -> Any:
    if not (isinstance(a, int) and isinstance(b, int)):
        raise err("type error for mod")
    if b == 0:
        raise err("divide by zero")
    return a % b


def _pow(a: Any, b: Any) -> Any:
    if not (isinstance(a, int) and isinstance(b, int)):
        raise err("type error for ^")
    if b > 0 and abs(a) > 1 and a.bit_length() * b > MAX_POW_BITS:
        raise err("exponent too large")
    try:
        return a**b
    except (ZeroDivisionError, OverflowError):
        raise err("divide by zero" if a == 0 else "numeric overflow") from None


def _cmp(fn: Callable[[Any, Any], Any], op: str) -> Callable[[Any, Any], Any]:
    def run(a: Any, b: Any) -> Any:
        try:
            return fn(a, b)
        except TypeError:
            raise err(f"type error for {op}") from None

    return run


BINARY: dict[str, Callable[[Any, Any], Any]] = {
    "+": _add,
    "-": _sub,
    "*": _mul,
    "/": _div,
    "div": _div,
    "mod": _mod,
    "^": _pow,
    "<": _cmp(lambda a, b: a < b, "<"),
    "<=": _cmp(lambda a, b: a <= b, "<="),
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">=": _cmp(lambda a, b: a >= b, ">="),
    ">": _cmp(lambda a, b: b < a, ">"),
}

SHORT_CIRCUIT = ("andalso", "orelse")


def binary_op(op: str, a: Any, b: Any) -> Any:
    fn = BINARY.get(op)
    if fn is None:
        raise err(f"unknown op {op}")
    return fn(a, b)


# ---------------------------------------------------------------- indexing
# Extension hook: new indexable value types register here (see docs/extensions.md).
_INDEX_GET: dict[type, Callable[[Any, int], Any]] = {}
_INDEX_SET: dict[type, Callable[[Any, int, Any], None]] = {}


def register_index_protocol(
    typ: type,
    get: Callable[[Any, int], Any] | None = None,
    set: Callable[[Any, int, Any], None] | None = None,  # noqa: A002
) -> None:
    """Teach ``a[i]`` / ``a[i] = v`` about a new value type (e.g. tuple, dict)."""
    if get is not None:
        _INDEX_GET[typ] = get
    if set is not None:
        _INDEX_SET[typ] = set


def _seq_get(b: Any, i: int) -> Any:
    if i < 0 or i >= len(b):
        raise err("index out of bounds")
    return b[i]


def _list_set(b: list[Any], i: int, v: Any) -> None:
    if i < 0 or i >= len(b):
        raise err("index out of bounds")
    b[i] = v


register_index_protocol(list, _seq_get, _list_set)
register_index_protocol(str, _seq_get)


def index_get(b: Any, i: Any) -> Any:
    if not isinstance(i, int):
        raise err("non-integer index")
    getter = _INDEX_GET.get(type(b))
    if getter is None:
        raise err("indexed non-list/non-string")
    return getter(b, i)


def index_set(base: Any, idx: Any, v: Any) -> None:
    setter = _INDEX_SET.get(type(base))
    if setter is None:
        raise err("cannot assign through non-list index")
    if not isinstance(idx, int):
        raise err("bad assignment index")
    setter(base, idx, v)


def write_value(v: Any, out: Any = None) -> None:
    """``print`` with the baseline formatting; huge ints become runtime errors (digit limit)."""
    try:
        print(v, file=out)
    except ValueError:
        raise err("value too large to print") from None
