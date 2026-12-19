"""Shared operator layer: the extension hook documented in docs/extensions.md."""

from __future__ import annotations

import pytest

from sbml import ops
from sbml.diagnostics import SBMLRuntimeError


@pytest.fixture
def restore_protocols():  # type: ignore[no-untyped-def]
    saved_get, saved_set = dict(ops._INDEX_GET), dict(ops._INDEX_SET)
    yield
    ops._INDEX_GET.clear()
    ops._INDEX_GET.update(saved_get)
    ops._INDEX_SET.clear()
    ops._INDEX_SET.update(saved_set)


def test_unregistered_types_are_not_indexable() -> None:
    with pytest.raises(SBMLRuntimeError, match="indexed non-list/non-string"):
        ops.index_get((1, 2), 0)


def test_registering_a_type_makes_it_indexable_read_only(restore_protocols) -> None:  # type: ignore[no-untyped-def]
    ops.register_index_protocol(
        tuple, get=ops._seq_get
    )  # an immutable sequence: no setter
    assert ops.index_get((10, 20), 1) == 20
    with pytest.raises(SBMLRuntimeError, match="index out of bounds"):
        ops.index_get((10, 20), 2)
    with pytest.raises(SBMLRuntimeError, match="cannot assign through non-list index"):
        ops.index_set(
            (10, 20), 0, 99
        )  # immutability falls out of "no setter registered"


def test_pow_and_repeat_guards_turn_hangs_into_errors() -> None:
    with pytest.raises(SBMLRuntimeError, match="exponent too large"):
        ops.binary_op("^", 10**10, 10**8)
    with pytest.raises(SBMLRuntimeError, match="repetition result too large"):
        ops.binary_op("*", "ab", 10**9)
    assert ops.binary_op("^", 2, 10) == 1024
