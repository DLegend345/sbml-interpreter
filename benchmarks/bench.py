"""Micro-benchmark: tree-walk evaluator vs bytecode VM (vs optimized variants).

    python benchmarks/bench.py [repeat]

Each workload is parsed and linked once; only execution (plus, for the VM, compilation) is
timed, and the best of ``repeat`` runs is reported.
"""

from __future__ import annotations

import io
import sys
import time

from sbml import link, parse_program, run_program
from sbml.compiler import compile_program
from sbml.vm import VM

WORKLOADS = {
    "fib(20) recursive": """
fun fib(n) = { r = n; if (n > 1) { r = fib(n - 1) + fib(n - 2); } } r;
{ } fib(20);
""",
    "loop 200k iterations": """
{ i = 0; s = 0; while (i < 200000) { s = s + i * 2 - 1; i = i + 1; } } s;
""",
    "list fill + sum (20k)": """
{ xs = [0] * 20000; i = 0;
  while (i < 20000) { xs[i] = i; i = i + 1; }
  s = 0; i = 0;
  while (i < 20000) { s = s + xs[i]; i = i + 1; } } s;
""",
    "closure calls (50k)": """
fun mk() = { c = 0; fun inc() = { c = c + 1; } c; } inc;
{ f = mk(); i = 0; while (i < 50000) { t = f(); i = i + 1; } } f();
""",
}


def best(fn, repeat: int) -> float:  # type: ignore[no-untyped-def]
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t0)
    return min(times)


def main() -> None:
    sys.setrecursionlimit(30000)
    repeat = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    print(f"{'workload':<26}{'ast':>9}{'vm':>9}{'ast+opt':>9}{'vm+opt':>9}   vm speedup")
    for name, src in WORKLOADS.items():
        program = link(parse_program(src))
        cells = []
        for opt in (False, True):
            for backend in ("ast", "vm"):
                cells.append(
                    best(
                        lambda b=backend, o=opt, prog=program: run_program(
                            prog, b, io.StringIO(), optimize=o
                        ),
                        repeat,
                    )
                )
        ast, vm, ast_o, vm_o = cells
        print(f"{name:<26}{ast:>8.3f}s{vm:>8.3f}s{ast_o:>8.3f}s{vm_o:>8.3f}s   {ast / vm:>5.2f}x")
    _ = (VM, compile_program)  # imported so a broken backend fails loudly at import time


if __name__ == "__main__":
    main()
