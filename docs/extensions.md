# Extension points and design notes

This document covers (1) how to add a language feature end to end, and (2) design notes for
three features that are **designed but deliberately not implemented**: tuples, dicts and
slices, plus namespaced imports.  The notes pin down value-vs-reference semantics *before* any
code is written, because those decisions are the expensive ones to change later.

Everything below respects one constraint: **core SBML semantics must not change**.  Each
feature is additive, and `--legacy` mode rejects it.

---

## 1. Adding a feature: the checklist

A new construct touches the same six places, in this order:

| # | Where | What |
|---|-------|------|
| 1 | `lexer.py` | New token type(s); add to `tokens`, and to `reserved` for keywords. Legacy mode should map new keywords back to `ID` (see how `fn`/`import` do it in `TokenStream._raw`). |
| 2 | `nodes.py` | A frozen dataclass subclassing `Node`, with `children()` and `label()`. Give it a `span`. |
| 3 | `parser.py` | A grammar rule that sets `span=S(p, first, last)`. Run `build_parser` and read PLY's conflict report (the test suite builds both precedence modes). Reject it in `_reject_extensions` for legacy mode. |
| 4 | `interp.py` | An `eval_<NodeName>` method; the dispatch table is built from the class list at the top of `Interpreter.__init__`. |
| 5 | `compiler.py` | Compile to existing opcodes if possible. A new opcode needs an `Op` member, a case in `vm.py`'s loop (and a module-level int constant), and a line in `bytecode.py`'s docstring. |
| 6 | `check.py`, `unparse.py`, `opt.py` | Teach the checker its type rule, the unparser its syntax, and the optimizer whether it is pure (`_pure` in `opt.py`). Default is "not pure", which is always safe. |

Then add the construct to `tests/gen.py` so differential and property tests exercise it.
Operator semantics belong in `ops.py`, **not** in either backend; that is what keeps the AST
evaluator and the VM from drifting apart.

### Hooks that already exist

* `ops.register_index_protocol(type, get=..., set=...)`: makes `a[i]` / `a[i] = v` work for a
  new runtime type. Registering only `get` gives an immutable sequence (assignment fails with
  the existing "cannot assign through non-list index" error). Covered by `tests/test_ops.py`.
* `ops.BINARY`: add an entry to introduce a binary operator's semantics once for both
  backends (the VM resolves it ahead of time in `VM.prepare`).
* `opt.Optimizer(passes=...)`: passes are plain methods selected by name; add one to
  `ALL_PASSES` and `run`.
* `ModuleResolver(files=...)`: an in-memory file system, which is how tests and a future
  REPL `:load` can use imports without touching disk.

---

## 2. Value vs. reference semantics today

| Type | Mutable? | Assignment `b = a` | `==` | Notes |
|------|----------|--------------------|------|-------|
| int, bool | no | copies the value | by value | `bool` is an `int` (baseline quirk) |
| str | no | copies the value | by value | `s[i] = c` is an error |
| list | **yes** | **shares** the object | structural | `b = a; b[0] = 9` changes `a` |
| function | no | shares the object | identity | closures keep their scope alive |

Rules worth remembering: `a + b` and `a * n` on lists build a **new** list (shallow: nested
lists are shared); arguments are passed by value, but for lists that value is the reference,
so a callee can mutate its argument.

---

## 3. Tuples (design)

* **Semantics: immutable value.** Structural `==`, hashable iff all elements are hashable.
  Elements may themselves be references: `t = (xs, 1); xs[0] = 9` is visible through `t[0]`
  (shallow immutability, as in Python).
* **Syntax:** `(a, b)`, `(a,)` for one element, `()` for empty. `(e)` stays a parenthesised
  expression, so the only new grammar is "expression followed by a comma inside parens".
* **Runtime:** a Python `tuple`. `register_index_protocol(tuple, get=_seq_get)`: no setter
  means `t[0] = v` is already a runtime error. `+` and `*` get tuple cases in `ops.py`.
* **Compiler:** `BUILD_TUPLE n` (same shape as `BUILD_LIST`). Literal tuples of constants can
  be folded by the optimizer: unlike lists, sharing them is unobservable.
* **Checker:** add `tuple` to the type lattice in `check.py`; `binop_result` gets rows for
  `+`, `*`, `==`.

## 4. Dicts (design)

* **Semantics: mutable reference**, exactly like lists: `b = a` aliases.
* **Keys:** int, bool, str, tuple-of-hashables. A list key is a runtime error
  (`unhashable key`), which matches the "lists are references" story. `True` and `1` collide
  as keys (the same baseline bool-is-int quirk): flag it in `--check`.
* **Syntax: the one real conflict.** `{` already starts a block, and a statement can begin
  with an expression, so `{a: 1}[k] = 2;` is ambiguous for an LALR(1) parser. Use a distinct
  opener such as `#{ "a": 1, "b": 2 }` (`#` is currently only a comment marker, so the lexer
  needs a `#{` token tried before the comment rule) or a constructor `dict(...)`.
* **Runtime:** a Python `dict` with insertion order. Register `get`/`set` with the index
  protocol; a missing key is `key not found`, never a silent `None`.
* **Equality/printing:** structural `==`, printed `{k: v, ...}` in insertion order.

## 5. Slices (design)

* **Semantics: copy.** `xs[a:b]` builds a *new* list (shallow: elements shared) and
  `s[a:b]` a new string, so slicing never creates aliasing, which keeps lists the only
  aliasing source besides dicts.
* **Bounds:** missing bounds mean start/end. The baseline rejects negative indexes, so slices do too
  (`slice index out of bounds`) rather than silently adopting Python's wrap-around; bounds
  *beyond* the end clamp, as in Python.
* **Syntax:** a `COLON` token and `expression : expression LBRACKET opt_expr COLON opt_expr RBRACKET`.
  No conflict, since `:` is unused today. `IndexNode` stays untouched; add `SliceNode`.
* **Out of scope:** slice assignment (`xs[1:3] = ys`), and steps (`xs[::2]`).

---

## 6. Imports: what exists, what is next

Implemented (`modules.py`): `import "path.sbml";` before the top-level `fun`s; functions are
merged into one flat namespace; modules load once (diamond imports are fine); cycles raise
`import cycle: a.sbml -> b.sbml -> a.sbml` with the span of the offending `import`; a module's
main block is parsed but never run.

Design for namespacing (`import "m" as m;`):

1. Add `AS` and `DOT` tokens plus `import_stmt : IMPORT STRING AS ID SEMI` and a call form
   `ID DOT ID ( args )`.
2. At link time, mangle the module's functions to `m.f` (a name no identifier can have), and
   rewrite `m.f(...)` calls to `FunctionCallNode(VarNode("m.f"))`. No runtime change.
3. Inside the module, unqualified calls keep resolving to the module's own functions, so
   the resolver rewrites those too; this is the only subtle part, and is why it was left out.
