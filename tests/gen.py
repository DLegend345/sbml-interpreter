"""Seeded random SBML program generators shared by golden, differential and property tests.

Everything takes a ``random.Random``-compatible object, so the same generators drive both the
deterministic fuzz loops and Hypothesis (``st.randoms()``).
"""

from __future__ import annotations

from typing import Any

ARITH = ["+", "-", "*", "div", "mod", "/"]
CMP = ["<", "<=", "==", "!=", ">=", ">"]
BOOL = ["andalso", "orelse"]

PRELUDE = "x = 1; y = 2; z = 3; xs = [1, 2, 3]; s = 'ab'; "


class Gen:
    """Generates baseline-valid programs (and, with ``closures=True``, nested closures)."""

    def __init__(self, rng: Any, closures: bool = False, wild: float = 0.05):
        self.rng = rng
        self.closures = closures
        self.wild = (
            wild  # probability of deliberately ill-typed pieces (exercise error paths)
        )
        self.loop_id = 0
        self.nfuncs = 0
        self.funcs: list[tuple[str, int]] = []
        self.locals_: list[str] = []

    # ------------------------------------------------------------ expressions
    def ivar(self) -> str:
        return self.rng.choice(["x", "y", "z"] + self.locals_)

    def int_expr(self, d: int = 3) -> str:
        r = self.rng
        if d <= 0 or r.random() < 0.25:
            return r.choice(
                [str(r.randint(0, 9)), self.ivar(), f"({-r.randint(1, 9)})", "xs[1]"]
            )
        k = r.random()
        if k < 0.55:
            op = r.choice(ARITH)
            a, b = self.int_expr(d - 1), self.int_expr(d - 1)
            if op in ("div", "mod", "/") and r.random() >= self.wild:
                b = f"(({b}) * ({b}) + 1)"
            return f"{a} {op} {b}" if r.random() < 0.5 else f"({a} {op} {b})"
        if k < 0.65:
            return f"({self.int_expr(d - 1)}) ^ (({self.int_expr(d - 1)}) mod 4)"
        if k < 0.75:
            return (
                f"xs[({self.int_expr(d - 1)}) mod 3]"
                if r.random() >= self.wild
                else "xs[7]"
            )
        if k < 0.85 and self.funcs:
            name, n = r.choice(self.funcs)
            return f"{name}(" + ", ".join(self.int_expr(d - 1) for _ in range(n)) + ")"
        if k < 0.9 and self.wild:
            return r.choice(
                ["True", "'a'", "[1]", "(1 < 2)"]
            )  # type confusion on purpose
        return f"({self.int_expr(d - 1)})"

    def bool_expr(self, d: int = 3) -> str:
        r = self.rng
        if d <= 0 or r.random() < 0.2:
            return r.choice(
                [
                    "True",
                    "False",
                    f"({self.int_expr(1)} {r.choice(CMP)} {self.int_expr(1)})",
                ]
            )
        k = r.random()
        if k < 0.4:
            return f"({self.int_expr(d - 1)} {r.choice(CMP)} {self.int_expr(d - 1)})"
        if k < 0.7:
            return f"({self.bool_expr(d - 1)} {r.choice(BOOL)} {self.bool_expr(d - 1)})"
        if k < 0.9:
            return f"(not {self.bool_expr(d - 1)})"
        return f"({self.int_expr(d - 1)} {r.choice(CMP)} {self.int_expr(d - 1)})"

    def value_expr(self) -> str:
        r = self.rng
        return r.choice(
            [
                self.int_expr(),
                self.bool_expr(),
                "s + 'c'",
                "xs + [4]",
                "xs * 2",
                "[xs, s]",
                "s * 2",
            ]
        )

    # ------------------------------------------------------------ statements
    def stmt(self, d: int = 2) -> str:
        r = self.rng
        k = r.random()
        if k < 0.25:
            return f"{r.choice(['x', 'y', 'z'])} = {self.int_expr()};"
        if k < 0.5:
            return f"print({self.value_expr()});"
        if k < 0.6:
            return f"xs[{r.randint(0, 2)}] = {self.int_expr()};"
        if d > 0 and k < 0.72:
            els = f" else {{ {self.block(d - 1)} }}" if r.random() < 0.6 else ""
            return f"if ({self.bool_expr()}) {{ {self.block(d - 1)} }}{els}"
        if d > 0 and k < 0.82:
            self.loop_id += 1
            v = f"i{self.loop_id}"
            return f"{v} = 0; while ({v} < {r.randint(0, 3)}) {{ {self.block(d - 1)} {v} = {v} + 1; }}"
        if self.closures and d > 0 and k < 0.92:
            return self.closure_stmt(d)
        return f"print({self.int_expr()});"

    def closure_stmt(self, d: int) -> str:
        r = self.rng
        self.loop_id += 1
        n = self.loop_id
        form = r.randint(0, 2)
        if form == 0:  # counter generator: shared mutable captured variable
            return (
                f"fun mk{n}(c) = {{ }} fn() => c + {r.randint(1, 3)}; "
                f"g{n} = mk{n}({self.int_expr(1)}); print(g{n}()); print(g{n}());"
            )
        if form == 1:  # nested recursion + capture of an outer local
            return (
                f"k{n} = {r.randint(1, 4)}; fun rec{n}(m) = {{ }} if0{n}(m); print(k{n});"
            ).replace(f"if0{n}(m)", "m")
        return f"h{n} = fn(a, b) => a + b + {self.int_expr(1)}; print(h{n}({self.int_expr(1)}, {self.int_expr(1)}));"

    def block(self, d: int) -> str:
        return " ".join(self.stmt(d) for _ in range(self.rng.randint(0, 3)))

    def functions(self) -> str:
        out = []
        for i in range(self.rng.randint(0, 3)):
            n = self.rng.randint(1, 2)
            params = ["a", "b"][:n]
            saved = self.locals_
            self.locals_ = list(params) + ["t"]
            body = f"t = {self.int_expr(2)}; " + (
                self.stmt(0) if self.rng.random() < 0.3 else ""
            )
            ret = self.int_expr(2)
            self.locals_ = saved
            name = f"f{i}"
            # Top-level functions are isolated: only their own params/locals exist (baseline rule).
            out.append(f"fun {name}({', '.join(params)}) = {{ {body} }} {ret};")
            self.funcs.append((name, n))
        return "\n".join(out)

    def program(self) -> str:
        funcs = self.functions_isolated()
        body = PRELUDE + " ".join(self.stmt() for _ in range(self.rng.randint(1, 6)))
        return f"{funcs}\n{{ {body} }} {self.int_expr(2)};\n"

    def functions_isolated(self) -> str:
        # Function bodies must only reference params/locals (``x,y,z,xs`` are main-only).
        text = []
        for i in range(self.rng.randint(0, 3)):
            n = self.rng.randint(1, 2)
            params = ["a", "b"][:n]
            ops = self.rng.choice(["+", "-", "*"])
            callee = ""
            if self.funcs and self.rng.random() < 0.5:
                cn, cnum = self.rng.choice(self.funcs)
                callee = (
                    f" {ops} {cn}(" + ", ".join(params[0] for _ in range(cnum)) + ")"
                )
            body_stmt = "t = a + 1;" if self.rng.random() < 0.7 else "t = a * a;"
            ret = f"t {ops} {params[-1]}{callee}"
            text.append(f"fun f{i}({', '.join(params)}) = {{ {body_stmt} }} {ret};")
            self.funcs.append((f"f{i}", n))
        return "\n".join(text)


def gen_program(rng: Any, closures: bool = False) -> str:
    return Gen(rng, closures=closures).program()


# ---------------------------------------------------------------- token soup (mostly invalid)
SOUP = [
    "x",
    "y",
    "f",
    "1",
    "2",
    "'a'",
    "True",
    "False",
    "[",
    "]",
    "(",
    ")",
    "{",
    "}",
    ";",
    ",",
    "=",
    "+",
    "-",
    "*",
    "/",
    "^",
    "<",
    "<=",
    "==",
    "!=",
    ">=",
    ">",
    "div",
    "mod",
    "andalso",
    "orelse",
    "not",
    "print",
    "if",
    "else",
    "while",
    "fun",
]


def gen_soup(rng: Any) -> str:
    n = rng.randint(1, 14)
    return "{ " + " ".join(rng.choice(SOUP) for _ in range(n)) + " } 0;"
