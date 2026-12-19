# SBML interpreter

A small imperative language with **closures**, two interchangeable execution backends (a
tree-walking evaluator and a **stack-based bytecode VM**), compiler-style **diagnostics with
source carets**, an **optimizer**, and a **gradual type checker**. Pure Python, one runtime
dependency ([PLY](https://www.dabeaz.com/ply/)).

It grew out of a much simpler baseline interpreter. That original is kept, untouched, in
[`reference/`](reference/) and is used as a **test oracle**: the new implementation is run
against it, output for output (see [legacy compatibility](#legacy-compatibility)).

```text
$ sbml examples/closures.sbml          # tree-walk evaluator (default)
1
2
101
3
15
$ sbml --backend vm --opt examples/closures.sbml   # bytecode VM + optimizer: same output
```

## Highlights

- **Span-tracked diagnostics.** Every token and AST node carries a source span; syntax errors
  are recovered from (several reported per run) and runtime errors show the failing
  expression, a `^` caret, and the SBML call stack.
- **Functions, recursion, lexical closures.** Closures capture their defining scope *by
  reference*, so counters and shared state work. Anonymous `fn(x) => ...`, nested `fun`,
  mutual recursion and higher-order functions are supported.
- **Two backends, one semantics.** The AST evaluator and the VM share a single
  implementation of every operator (`ops.py`), and are differentially tested against each
  other on stdout, error message, error span, and call stack.
- **Optimizer** (`--opt`): constant folding, dead-branch elimination, and common-subexpression
  elimination, each designed not to change observable behaviour (including *which* error is
  raised first). `--show-opt` prints before/after.
- **Gradual type checker** (`--check`): reports definite errors, possible errors as
  warnings, and stays silent about what it cannot know.
- **CLI + REPL**: `--dump-tokens`, `--dump-ast`, `--dump-bytecode`, `--trace`, and a
  multi-line REPL with history.
- **Module imports** with cycle detection, and design notes for tuples / dicts / slices
  ([`docs/extensions.md`](docs/extensions.md)).

## Install

Requires Python 3.10+ (tested on 3.10, 3.11, 3.12 and 3.13).

```bash
git clone <this repo> && cd sbml-interpreter
pip install -e ".[dev]"      # runtime needs only `ply`; [dev] adds pytest, hypothesis, ruff, mypy
sbml --version
```

## CLI

```text
sbml [options] [FILE]        FILE is a program, or '-' for stdin; no FILE starts the REPL
```

| Option | Effect |
|---|---|
| *(none)* | run the program; runtime errors go to stderr with a caret snippet |
| `--backend {ast,vm}` | choose the execution backend (default `ast`) |
| `--opt` / `--show-opt` | optimize before running / print the AST before and after, and the optimized source |
| `--check` | gradual type check only; does not run the program |
| `--dump-tokens` | tokens with `line:col` |
| `--dump-ast` [`--spans`] | the AST in the baseline `-P` format, optionally annotated with spans |
| `--dump-bytecode` | disassembly of the compiled program |
| `--trace` | one line per executed statement, to stderr |
| `-i` | enter the REPL after running FILE |
| `-E` / `-P` [`--legacy`] | legacy-compatible modes: plain `SYNTAX ERROR` / `SEMANTIC ERROR` output |

Exit codes: `0` success, `1` syntax / import / type-check errors, `2` runtime error,
`66` file not readable.

### Diagnostics

```text
$ sbml broken.sbml
error[syntax]: unexpected ';'
 --> broken.sbml:2:7
  |
2 |   x = ;
  |       ^

error[syntax]: expected ';'
 --> broken.sbml:3:11
  |
3 |   print(1)
  |           ^
  = note: found '}' instead

2 errors
```

```text
$ sbml examples/runtime_error.sbml
about to fail
error[runtime]: divide by zero
 --> examples/runtime_error.sbml:2:20
  |
2 | fun inner(n) = { } 100 div n;
  |                    ^^^^^^^^^
  = in function `inner` (called at examples/runtime_error.sbml:3:20)
  = in function `outer` (called at examples/runtime_error.sbml:6:11)

1 error
```

```text
$ sbml a.sbml          # a.sbml imports b.sbml, which imports a.sbml
error[import]: import cycle: a.sbml -> b.sbml -> a.sbml
 --> b.sbml:1:1
  |
1 | import "a.sbml";
  | ^^^^^^^^^^^^^^^^
```

### Type check

`--check` reports an **error** when an operation fails for *every* type the operands could
have, and a **warning** when it fails for only some (or relies on a baseline quirk). Anything
involving an unknown type (a parameter, a variable assigned in several places) is silent.

```text
$ sbml --check demo.sbml
error[type]: type error for +
 --> demo.sbml:5:9
  |
5 |   print(n + s);
  |         ^^^^^
  = note: left is int, right is str

error[type]: wrong number of arguments to add (expected 2, got 1)
 --> demo.sbml:6:9
  |
6 |   print(add(1));
  |         ^^^^^^
  = note: `fun add(a, b)` is defined at line 1

warning[type]: bool used as int
  --> demo.sbml:12:9
   |
12 |   print(flag + 1);
   |         ^^^^^^^^
   = note: the baseline treats True/False as 1/0; `--check` flags it as a likely mistake
```

### REPL

Statements may span lines (the prompt becomes `...>` until braces balance), bare expressions
are echoed, state persists, and a trailing `;` is optional on single-line statements.
`:help`, `:ast <code>`, `:tokens <code>`, `:env`, `:reset`, `:quit`. History is saved to
`~/.sbml_history` when Python's `readline` is available.

```text
sbml> x = 20
sbml> x + 22
42
sbml> fun sq(n) = {
...>    r = n * n;
...> } r;
sbml> sq(7)
49
```

## The language

```text
import "mathlib.sbml";                 # optional; before the functions

fun fact(n) = {                        # fun name(params) = { statements } result-expression;
    r = 1;
    if (n > 1) { r = n * fact(n - 1); }
} r;

{                                      # main block, then the program's final expression
    xs = [1, 2, 3];
    xs[0] = fact(5);                   # lists are mutable
    print(xs);                         # => [120, 2, 3]
    add = fn(a) => fn(b) => a + b;     # closures
    print(add(1)(2));                  # => 3
} xs[1];
```

**Values:** `int` (arbitrary precision), `bool`, `str` (`'..'` or `".."`), `list`, functions.

**Operators**, tightest first:

| Level | Operators | Assoc. |
|---|---|---|
| 1 | `e[i]`, `f(args)` | left |
| 2 | `not` | prefix |
| 3 | `^` | right |
| 4 | `*` `/` `div` `mod` | left |
| 5 | `+` `-` | left |
| 6 | `<` `<=` `==` `!=` `>=` `>` | non-associative |
| 7 | `andalso` | left, short-circuit |
| 8 | `orelse` | left, short-circuit |
| 9 | `fn(..) => e` | extends as far right as possible |

`/` and `div` are both floor division. `+` joins strings and lists; `*` repeats a string or
list by an int. `andalso`, `orelse`, `not`, and `if`/`while` conditions require real
booleans. `-` is context-sensitive: `x-1` is subtraction, while `-2 ^ 2` and `2 - -3` keep
their baseline meaning.

**Statements:** `target = expr;`, `print(expr);`, `if (c) { } [else { }]`, `while (c) { }`,
`{ nested block }`, nested `fun` definitions. There are no expression statements: bind a call's
result (`t = f(x);`). Blocks do **not** introduce a scope. `#` starts a comment.

**Scoping and closures.** A scope is a dictionary with a parent link.

- A call creates a scope whose parent is the function's *captured* scope, so lookups follow
  the lexical chain.
- `x = v` updates the nearest enclosing scope that already binds `x`; otherwise it creates
  `x` locally. Parameters and nested `fun` names are always local.
- **Top-level `fun`s are isolated** (empty parent), exactly as in the baseline: they cannot see
  `main`'s variables. Only nested `fun` / `fn` capture their surroundings.
- A variable holding a function wins over a top-level function of the same name.

**Limits** (turn would-be hangs into ordinary runtime errors): call depth 500; `a ^ b`
results above 1,000,000 bits; sequence repetition above 10,000,000 elements.

## Architecture

```mermaid
flowchart LR
    SRC[source text] --> LEX["lexer.py<br/>tokens + spans"]
    LEX --> PAR["parser.py<br/>PLY LALR, error recovery"]
    PAR --> AST[("nodes.py<br/>immutable, span-carrying AST")]
    IMP["modules.py<br/>imports + cycle detection"] --> AST
    AST --> CHK["check.py<br/>gradual types (--check)"]
    AST --> OPT["opt.py<br/>fold / dead-branch / CSE (--opt)"]
    OPT --> AST2[(optimized AST)]
    AST --> INT["interp.py<br/>tree-walk evaluator"]
    AST2 --> INT
    AST --> COMP["compiler.py"]
    AST2 --> COMP
    COMP --> BC[("bytecode.py<br/>Code objects")]
    BC --> VM["vm.py<br/>stack VM"]
    OPS["ops.py<br/>ONE implementation of operator semantics"] --> INT
    OPS --> VM
    OPS --> OPT
    ENV["env.py<br/>scopes + closures"] --> INT
    ENV --> VM
    INT --> OUT[stdout / errors]
    VM --> OUT
    DIAG["diagnostics.py<br/>caret renderer"] -.-> OUT
```

| Module | Responsibility |
|---|---|
| `spans.py`, `diagnostics.py` | `Source`/`Span`, structured errors, caret-snippet renderer |
| `lexer.py` | PLY lexer; context-sensitive `-`; attaches spans to tokens |
| `parser.py` | grammar, error recovery, switchable precedence table, three entry points (program / statements / expression, the last two for the REPL) |
| `nodes.py` | frozen dataclass AST; `dump_ast` reproduces the baseline `-P` format |
| `ops.py` | arithmetic, comparison, indexing, printing: shared by every backend and the folder |
| `env.py` | `Scope` chain, `Closure` |
| `interp.py` / `compiler.py` + `bytecode.py` + `vm.py` | the two backends |
| `opt.py`, `check.py`, `unparse.py` | optimizer, type checker, AST to source |
| `modules.py`, `repl.py`, `cli.py`, `compat.py`, `api.py` | imports, REPL, CLI, legacy-compatible runner, public API |

## Execution model

*(Short form, suitable for a CV or a project blurb.)*

> Programs are lexed and LALR-parsed (PLY) into an immutable, span-annotated AST, optionally
> rewritten by semantics-preserving passes (constant folding, dead-branch elimination,
> common-subexpression elimination), and executed by either a tree-walking evaluator or a
> stack-based bytecode VM. Both backends share one operator-semantics layer and one
> environment model: a chain of dictionary scopes with by-reference closure capture, so
> they differ only in control flow. Runtime errors carry source spans and a call stack, and
> the two backends are differentially tested to produce identical output, error messages,
> error spans and call stacks.

Details:

- **Frames.** A call allocates a scope whose parent is the callee's captured scope; the
  evaluator and the VM both recurse on the host stack once per SBML call (bounded by the
  call-depth limit), with an explicit operand stack and program counter *within* a frame
  in the VM.
- **Bytecode.** A flat list of `(opcode, argument, span)`; every instruction's span is the one the
  tree-walker would report, which is what makes error locations comparable. Short-circuit
  operators compile to `JUMP_KEEP`; conditions to `CHECK_BOOL` + `JUMP_IF_FALSE`.
  `VM.prepare` flattens each code object once into parallel arrays with opcodes as ints and
  operators pre-resolved.

```text
$ sbml --dump-bytecode prog.sbml          # { x = 1 + 2 * 3; print(x); } x;
== main ==
   0      1:7  CONST         1
   1     1:11  CONST         2
   2     1:15  CONST         3
   3     1:11  BINARY        '*'
   4      1:7  BINARY        '+'
   5      1:3  STORE         'x'
   6     1:24  LOAD          'x'
   7     1:18  PRINT
   8     1:30  LOAD          'x'
   9     1:30  RETURN
```

### Optimizer safety rules

- **Folding** uses the real operator implementations; if folding would raise (`1 div 0`,
  `'a' + 1`) the expression is left alone, so the error still happens at run time at the
  same span. Floats, lists and oversized results are never folded.
- **Dead branches:** `if`/`while` on a literal boolean; nested blocks are flattened (blocks
  have no scope, so this is always safe).
- **CSE** shares only *pure* expressions (literals, variables, operators, indexing) inside a
  single expression. It skips any expression containing a call (a call could mutate a
  captured variable between two occurrences), ignores occurrences under the right operand
  of `andalso`/`orelse` (they may not run), and rewrites the *first* occurrence in
  evaluation order, so the first error raised is unchanged.

```text
$ sbml --show-opt prog.sbml     # { a = 3; b = 4; if (1 < 2) { print((a*b+1) * (a*b+1)); } else { print(0); } } 2 * 3 + a;
== optimized source ==
{
    a = 3;
    b = 4;
    print(((%cse1 := ((a * b) + 1)) * %cse1));
} (6 + a);
```

## Testing

`pytest` runs **1,294 tests** (more under the no-Hypothesis fallback, which runs 150 seeds
per property):

| Suite | What it establishes |
|---|---|
| `test_golden.py` | In `--legacy` mode the new front end and evaluator match the **untouched baseline reference**, byte for byte on `-P` and `-E`, for 68 hand-written programs pinned from the baseline audit, 150 random valid programs, and 250 random token-soup programs (mostly invalid: both parsers must agree on accept/reject *and* tree shape). The documented differences (below) are asserted separately. |
| `test_differential.py` | AST evaluator vs VM, each with and without `--opt`, on the corpus, the example programs, and 300 random programs (half with closures), comparing stdout, success/failure, error message, exact error span and call-frame names. Trace streams are compared too. A guard test checks the generator really produces both passing and failing programs. |
| `test_properties.py` | Hypothesis (or a seeded fallback): minimally-parenthesised expression trees parse back to the same tree under the precedence table; `parse(unparse(p)) == p`; associativity laws; garbage and mutated programs only ever raise `SBMLSyntaxError`, with in-range spans, and always render; checker reports no *errors* on well-typed programs; the optimizer preserves behaviour. |
| `test_language.py`, `test_diagnostics.py`, `test_opt.py`, `test_check.py`, `test_modules.py`, `test_cli.py`, `test_ops.py` | semantics on both backends, caret rendering, optimizer safety rules, checker severities, import cycles, CLI flags and the REPL |

```bash
pytest                                              # everything
SBML_NO_HYPOTHESIS=1 pytest tests/test_properties.py   # deterministic fallback
ruff check . && ruff format --check . && mypy       # what CI runs, plus the tests above
python benchmarks/bench.py                          # backend micro-benchmark
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs ruff, `ruff format --check`
and mypy, the full suite on Python 3.10-3.13, the no-Hypothesis fallback, and a smoke test
that installs the package and compares both backends on every example.

## Legacy compatibility

The audit of the original interpreter found several behaviours that look unintended. Each
was a decision point; the defaults below were chosen deliberately, and `--legacy` restores the
original front end exactly.

| Baseline behaviour | Default now | With `--legacy` |
|---|---|---|
| Precedence table is **inverted** (PLY lists lowest first; the baseline listed highest first): `1 + 2 * 3` is **9**, `orelse` binds tightest, `1 < 2 andalso 2 < 3` is a syntax error | conventional (`7`, `True`) | original |
| `[` and `(` carry no precedence, so `1 + xs[0]` parses as `(1 + xs)[0]` | postfix binds tightest | original |
| `-` fused into every integer literal: `x-1` / `n-1` is a **syntax error** | context-sensitive: `x-1` works, `-2^2` and `2--3` unchanged | original |
| `True + 1` is `2`, `True < False` is allowed (`bool` is an `int`) | **kept**; `--check` warns | same |
| `2 ^ -1` returns the float `0.5` | **kept**; `--check` warns | same |
| `/` is floor division; `-7 div 2` is `-4` | kept | same |
| `a ^ b` with a huge result hangs forever | runtime error (`exponent too large`) | same |
| every runtime failure prints `SEMANTIC ERROR` | structured diagnostics | `SEMANTIC ERROR` |
| top-level functions cannot see `main`'s variables | **kept**; nested functions/`fn` are true closures | same |
| `fn`, `import` are ordinary identifiers | reserved words | identifiers again |

## Performance

`python benchmarks/bench.py` (best of 5, CPython 3.13, one machine; treat as indicative):

| Workload | AST | VM | VM speedup |
|---|---|---|---|
| `fib(20)`, recursive | 0.085 s | 0.083 s | 1.02x |
| 200k-iteration loop | 0.683 s | 0.557 s | 1.23x |
| list fill + sum (20k) | 0.116 s | 0.105 s | 1.11x |
| 50k closure calls | 0.218 s | 0.239 s | 0.91x |

Honest summary: in CPython the VM is **on par with** the tree-walker (faster on tight loops,
slightly slower on call-heavy code), not dramatically faster. An early version was about 2x
*slower*; the fixes were int opcodes in module-level constants, slotted `Instr`, pre-resolved
operators, and emitting `TRACE` hooks only when tracing. The optimizer passes make little
difference on these workloads because the benchmarks contain few foldable or repeated
expressions. The value of the VM here is the architecture (a second backend that
differential testing can hold to the first), not speed.

## Known limitations

- No expression statements and no `return`: results flow through the function's trailing
  expression, as in the baseline.
- Calls recurse on the host stack in *both* backends; depth is capped at 500 SBML frames
  (the host recursion limit is raised to 30,000 to allow that).
- The checker is flow-insensitive: it tracks one type per variable only when the name is
  assigned in a single scope, does not infer function return types, and can report errors in
  code that is never reached.
- CSE is intentionally conservative: any expression containing a call is skipped.
- `unparse` round-trips ordinary strings, but inherits the baseline's lossy backslash handling for
  exotic escapes. Imports share one flat function namespace.
- REPL history needs `readline` (absent on a stock Windows Python). CI runs on Linux only.
- Tuples, dicts, slices and namespaced imports are designed
  ([`docs/extensions.md`](docs/extensions.md)) but not implemented.

## Repository layout

```text
src/sbml/       the package (see Architecture)
tests/          pytest suites, generators (gen.py), baseline oracle (oracle.py)
examples/       sample programs; examples/modules/ shows imports
reference/      the original baseline files, unmodified: the golden-test oracle
benchmarks/     backend micro-benchmark
docs/           extension points and design notes
sbml_main.py    thin shim: `python sbml_main.py -E --legacy file` behaves like the original
```

## Provenance

The baseline in `reference/` is the original interpreter this project grew from. It is kept
unchanged as the golden-test oracle: the new implementation is compared against it output for
output. If `reference/` is absent, the golden tests skip themselves instead of failing.
