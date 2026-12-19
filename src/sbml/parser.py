"""PLY grammar for SBML with span-tracked nodes, error recovery, and switchable precedence.

Grammar = the baseline grammar plus these backward-compatible extensions:

* ``expression ( args )`` call syntax on any expression (baseline: ``ID ( args )``); the dump of
  ``f(1)`` is unchanged.
* ``fn (params) => expr`` anonymous functions, and ``fun`` definitions as statements
  (nested closures); ``import "path";`` before the top-level functions.
* ``legacy=True`` selects the *strict baseline front end*: inverted precedence table, ``-`` always
  fused into literals, and none of the extensions above (they are rejected after parsing).
* Three entry points (selected by a synthetic first token) so the REPL can parse bare
  statements or a bare expression.

Precedence: by default the *conventional* order.  ``legacy=True`` reproduces the baseline's inverted
``precedence`` table (PLY lists lowest first; the baseline listed highest first) *and* its quirk that
``[``/``(`` carry no precedence, so ``1 + xs[0]`` is ``(1 + xs)[0]``.  The golden tests use it
to prove equivalence with ``reference/``.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

from ply import yacc
from ply.lex import LexToken

from .diagnostics import Diagnostic, SBMLSyntaxError
from .lexer import ENTRY_TOKENS, TokenStream, tokens  # noqa: F401 - ``tokens`` is read by PLY
from .nodes import (
    AssignNode,
    BinaryNode,
    BlockNode,
    BooleanNode,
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
from .spans import Source, Span, union

_POSTFIX = ("left", "LBRACKET", "LPAREN")

PRECEDENCE_STANDARD = (
    ("right", "LAMBDA"),
    ("left", "ORELSE"),
    ("left", "ANDALSO"),
    ("nonassoc", "LT", "LE", "EQ", "NE", "GE", "GT"),
    ("left", "PLUS", "MINUS"),
    ("left", "TIMES", "DIVIDE", "DIV", "MOD"),
    ("right", "POW"),
    ("right", "NOT"),
    _POSTFIX,
)

# the baseline's table, verbatim order (lowest -> highest as PLY reads it, i.e. inverted).  Note there
# is deliberately no entry for "[" / "(": that omission is part of the Baseline behaviour.
PRECEDENCE_LEGACY = (
    ("right", "LAMBDA"),
    ("right", "NOT"),
    ("right", "POW"),
    ("left", "TIMES", "DIVIDE", "DIV", "MOD"),
    ("left", "PLUS", "MINUS"),
    ("nonassoc", "LT", "LE", "EQ", "NE", "GE", "GT"),
    ("left", "ANDALSO"),
    ("left", "ORELSE"),
)

precedence: tuple[Any, ...] = (
    PRECEDENCE_STANDARD  # rebound by build_parser before yacc runs
)

# ---------------------------------------------------------------- helpers
_state = SimpleNamespace(source=None, parser=None, stream=None, pdiags=[])

TOKEN_TEXT = {
    "SEMI": "';'",
    "COMMA": "','",
    "LPAREN": "'('",
    "RPAREN": "')'",
    "LBRACE": "'{'",
    "RBRACE": "'}'",
    "LBRACKET": "'['",
    "RBRACKET": "']'",
    "ASSIGN": "'='",
    "ARROW": "'=>'",
    "ID": "an identifier",
    "NUMBER": "a number",
    "STRING": "a string",
    "FUN": "'fun'",
    "FN": "'fn'",
    "IF": "'if'",
    "ELSE": "'else'",
    "WHILE": "'while'",
    "PRINT": "'print'",
    "IMPORT": "'import'",
    "NOT": "'not'",
    "BOOL_T": "'True'",
    "BOOL_F": "'False'",
    "PLUS": "'+'",
    "MINUS": "'-'",
    "TIMES": "'*'",
    "DIVIDE": "'/'",
    "POW": "'^'",
    "DIV": "'div'",
    "MOD": "'mod'",
    "ANDALSO": "'andalso'",
    "ORELSE": "'orelse'",
    "LT": "'<'",
    "LE": "'<='",
    "EQ": "'=='",
    "NE": "'!='",
    "GE": "'>='",
    "GT": "'>'",
}


def _tok_span(sym: Any) -> Span | None:
    return getattr(sym, "span", None)


def _val_span(v: Any) -> Span | None:
    if isinstance(v, Node):
        return v.span
    if isinstance(v, (list, tuple)):
        return union(*[_val_span(x) for x in v])
    return None


def S(p: Any, *idx: int) -> Span | None:
    """Union span of the given right-hand-side symbols (tokens or nodes)."""
    spans = []
    for i in idx:
        sym = p.slice[i]
        spans.append(_tok_span(sym) if isinstance(sym, LexToken) else _val_span(p[i]))
    return union(*spans)


# ---------------------------------------------------------------- entry points
def p_start_program(p):
    "start : ENTRY_PROGRAM program"
    p[0] = p[2]


def p_start_stmts(p):
    "start : ENTRY_STMTS stmt_list"
    p[0] = tuple(p[2])


def p_start_expr(p):
    "start : ENTRY_EXPR expression"
    p[0] = p[2]


# ---------------------------------------------------------------- program structure
def p_program(p):
    "program : import_list function_def_list main_block"
    p[0] = ProgramNode(tuple(p[2]), p[3][0], p[3][1], tuple(p[1]), span=S(p, 1, 2, 3))


def p_import_list_many(p):
    "import_list : import_list import_stmt"
    p[1].append(p[2])
    p[0] = p[1]


def p_import_list_empty(p):
    "import_list :"
    p[0] = []


def p_import_stmt(p):
    "import_stmt : IMPORT STRING SEMI"
    p[0] = ImportNode(p[2], span=S(p, 1, 3))


def p_function_def_list_many(p):
    "function_def_list : function_def_list function_def"
    p[1].append(p[2])
    p[0] = p[1]


def p_function_def_list_empty(p):
    "function_def_list :"
    p[0] = []


def p_function_def(p):
    "function_def : FUN ID LPAREN opt_param_list RPAREN ASSIGN LBRACE stmt_list RBRACE expression SEMI"
    body = BlockNode(tuple(p[8]), span=S(p, 7, 9))
    p[0] = FunctionDefNode(p[2], tuple(p[4]), body, p[10], span=S(p, 1, 11))


def p_opt_param_list_empty(p):
    "opt_param_list :"
    p[0] = []


def p_opt_param_list_some(p):
    "opt_param_list : param_list"
    p[0] = p[1]


def p_param_list_one(p):
    "param_list : ID"
    p[0] = [p[1]]


def p_param_list_many(p):
    "param_list : param_list COMMA ID"
    p[1].append(p[3])
    p[0] = p[1]


def p_main_block(p):
    "main_block : LBRACE stmt_list RBRACE expression SEMI"
    p[0] = (BlockNode(tuple(p[2]), span=S(p, 1, 3)), p[4])


def p_block(p):
    "block : LBRACE stmt_list RBRACE"
    p[0] = BlockNode(tuple(p[2]), span=S(p, 1, 3))


# ---------------------------------------------------------------- statements
def p_stmt_list_many(p):
    "stmt_list : stmt_list statement"
    p[1].append(p[2])
    p[0] = p[1]


def p_stmt_list_empty(p):
    "stmt_list :"
    p[0] = []


def p_statement_assign(p):
    "statement : expression ASSIGN expression SEMI"
    p[0] = AssignNode(p[1], p[3], span=S(p, 1, 4))


def p_statement_print(p):
    "statement : PRINT LPAREN expression RPAREN SEMI"
    p[0] = PrintNode(p[3], span=S(p, 1, 5))


def p_statement_if(p):
    "statement : IF LPAREN expression RPAREN block"
    p[0] = IfNode(p[3], p[5], None, span=S(p, 1, 5))


def p_statement_if_else(p):
    "statement : IF LPAREN expression RPAREN block ELSE block"
    p[0] = IfNode(p[3], p[5], p[7], span=S(p, 1, 7))


def p_statement_while(p):
    "statement : WHILE LPAREN expression RPAREN block"
    p[0] = WhileNode(p[3], p[5], span=S(p, 1, 5))


def p_statement_block(p):
    "statement : block"
    p[0] = p[1]


def p_statement_fundef(p):
    "statement : function_def"
    p[0] = p[1]


def p_statement_error(p):
    "statement : error SEMI"
    # Error recovery: PLY already reported via p_error; resync after the next ';'.
    p[0] = BlockNode((), span=S(p, 2))


# ---------------------------------------------------------------- expressions
def p_expression_paren(p):
    "expression : LPAREN expression RPAREN"
    p[0] = p[2]


def p_expression_number(p):
    "expression : NUMBER"
    p[0] = NumberNode(p[1], span=S(p, 1))


def p_expression_string(p):
    "expression : STRING"
    p[0] = StringNode(p[1], span=S(p, 1))


def p_expression_true(p):
    "expression : BOOL_T"
    p[0] = BooleanNode(True, span=S(p, 1))


def p_expression_false(p):
    "expression : BOOL_F"
    p[0] = BooleanNode(False, span=S(p, 1))


def p_expression_list(p):
    "expression : LBRACKET elements_opt RBRACKET"
    p[0] = ListNode(tuple(p[2]), span=S(p, 1, 3))


def p_elements_opt_some(p):
    "elements_opt : elements"
    p[0] = p[1]


def p_elements_opt_empty(p):
    "elements_opt :"
    p[0] = []


def p_elements_many(p):
    "elements : elements COMMA expression"
    p[1].append(p[3])
    p[0] = p[1]


def p_elements_one(p):
    "elements : expression"
    p[0] = [p[1]]


def p_expression_named_call(p):
    "expression : ID LPAREN opt_arg_list RPAREN"
    # the baseline's only call form.  Both this rule and the general one below shift on "(" after an
    # ID in every precedence mode, so ``f(x)`` is always a named call.
    p[0] = FunctionCallNode(VarNode(p[1], span=S(p, 1)), tuple(p[3]), span=S(p, 1, 4))


def p_expression_call(p):
    "expression : expression LPAREN opt_arg_list RPAREN"
    p[0] = FunctionCallNode(p[1], tuple(p[3]), span=S(p, 1, 4))


def p_opt_arg_list_empty(p):
    "opt_arg_list :"
    p[0] = []


def p_opt_arg_list_some(p):
    "opt_arg_list : arg_list"
    p[0] = p[1]


def p_arg_list_one(p):
    "arg_list : expression"
    p[0] = [p[1]]


def p_arg_list_many(p):
    "arg_list : arg_list COMMA expression"
    p[1].append(p[3])
    p[0] = p[1]


def p_expression_lambda(p):
    "expression : FN LPAREN opt_param_list RPAREN ARROW expression %prec LAMBDA"
    p[0] = LambdaNode(tuple(p[3]), p[6], span=S(p, 1, 6))


def p_expression_id(p):
    "expression : ID"
    p[0] = VarNode(p[1], span=S(p, 1))


def p_expression_index(p):
    "expression : expression LBRACKET expression RBRACKET"
    p[0] = IndexNode(p[1], p[3], span=S(p, 1, 4))


def p_expression_not(p):
    "expression : NOT expression"
    p[0] = UnaryNode("not", p[2], span=S(p, 1, 2))


def p_expression_math(p):
    """expression : expression PLUS expression
    | expression MINUS expression
    | expression TIMES expression
    | expression DIVIDE expression
    | expression POW expression"""
    p[0] = BinaryNode(p[2], p[1], p[3], span=S(p, 1, 3))


def p_expression_divmod_kw(p):
    """expression : expression DIV expression
    | expression MOD expression"""
    op = "div" if p.slice[2].type == "DIV" else "mod"
    p[0] = BinaryNode(op, p[1], p[3], span=S(p, 1, 3))


def p_expression_cmp(p):
    """expression : expression LT expression
    | expression LE expression
    | expression EQ expression
    | expression NE expression
    | expression GE expression
    | expression GT expression"""
    p[0] = BinaryNode(p[2], p[1], p[3], span=S(p, 1, 3))


def p_expression_bool(p):
    """expression : expression ANDALSO expression
    | expression ORELSE expression"""
    op = "andalso" if p.slice[2].type == "ANDALSO" else "orelse"
    p[0] = BinaryNode(op, p[1], p[3], span=S(p, 1, 3))


# ---------------------------------------------------------------- errors
def _describe(tok: Any) -> str:
    if tok.type in ("STRING", "NUMBER", "ID"):
        return f"{TOKEN_TEXT[tok.type].split(' ', 1)[1]} {tok.span.text()}"
    return TOKEN_TEXT.get(tok.type, tok.type)


def _expected() -> list[str]:
    parser = _state.parser
    try:
        acts = parser.action[parser.statestack[-1]]
    except (AttributeError, IndexError, KeyError):  # pragma: no cover - defensive
        return []
    names = []
    for t in acts:
        if t in ("error", "$end") or t.startswith("ENTRY"):
            continue
        names.append(TOKEN_TEXT.get(t, t))
    return sorted(names)


def p_error(tok):
    source: Source = _state.source
    exp = _expected()
    notes: list[str] = []
    if len(exp) <= 8 and exp:
        notes.append("expected " + ", ".join(exp))
    if tok is None:
        end = len(source.text.rstrip())
        span = Span(end, end, source)
        msg = "unexpected end of input"
        notes = [
            "the program ends before it is complete (unclosed '{' or missing ';'?)"
        ]
    else:
        span = tok.span
        msg = f"unexpected {_describe(tok)}"
        prev = _state.stream.prev_span if _state.stream is not None else None
        if (
            "';'" in exp
            and prev is not None
            and (tok.type == "RBRACE" or tok.span.line != prev.line)
        ):
            # The statement most likely ended on the previous line: point just past it, which
            # is where the ';' belongs, instead of at whatever token comes next.
            span = Span(prev.end, prev.end, source)
            msg = "expected ';'"
            notes = [f"found {_describe(tok)} instead"]
        elif "';'" in exp:
            notes.append("did you forget a ';'?")
    _state.pdiags.append(Diagnostic("error", "syntax", msg, span, notes))


# ---------------------------------------------------------------- construction
_PARSERS: dict[bool, Any] = {}


def build_parser(legacy: bool = False, errorlog: Any = None) -> Any:
    global precedence
    precedence = PRECEDENCE_LEGACY if legacy else PRECEDENCE_STANDARD
    return yacc.yacc(
        module=sys.modules[__name__],
        start="start",
        write_tables=False,
        debug=False,
        errorlog=errorlog or yacc.NullLogger(),
    )


def get_parser(legacy: bool = False) -> Any:
    if legacy not in _PARSERS:
        _PARSERS[legacy] = build_parser(legacy)
    return _PARSERS[legacy]


_ENTRY = {"program": ENTRY_TOKENS[0], "stmts": ENTRY_TOKENS[1], "expr": ENTRY_TOKENS[2]}
MAX_DIAGNOSTICS = 10


def parse(
    text: str,
    name: str = "<input>",
    *,
    entry: str = "program",
    legacy: bool = False,
) -> Any:
    """Parse ``text``.  ``entry`` is ``program`` (default), ``stmts`` or ``expr``.

    Raises :class:`SBMLSyntaxError` carrying *all* recovered diagnostics on failure.
    """
    source = Source(text, name)
    lex_diags: list[Diagnostic] = []
    parser = get_parser(legacy)
    stream = TokenStream(source, lex_diags, _ENTRY[entry], legacy=legacy)
    _state.source, _state.parser, _state.stream, _state.pdiags = (
        source,
        parser,
        stream,
        [],
    )
    result = parser.parse(lexer=stream)
    parse_diags = list(_state.pdiags)
    # Cascading parse errors after an illegal character are noise: report lexical ones first.
    diags = lex_diags or parse_diags
    if diags:
        diags.sort(key=lambda d: d.span.start if d.span else 0)
        raise SBMLSyntaxError(diags[:MAX_DIAGNOSTICS])
    if result is None:  # pragma: no cover - parser gave up without reporting
        end = len(text.rstrip())
        raise SBMLSyntaxError(
            [Diagnostic("error", "syntax", "invalid program", Span(end, end, source))]
        )
    if legacy:
        _reject_extensions(result)
    return result


def _reject_extensions(root: Node) -> None:
    """Strict legacy mode: refuse syntax that only the extended grammar accepts."""

    def bad(n: Node, why: str) -> None:
        raise SBMLSyntaxError(
            [
                Diagnostic(
                    "error", "syntax", f"{why} is not available in legacy mode", n.span
                )
            ]
        )

    def walk(n: Node, top: bool = False) -> None:
        if isinstance(n, ImportNode):
            bad(n, "import")
        elif isinstance(n, LambdaNode):
            bad(n, "anonymous function")
        elif isinstance(n, FunctionDefNode) and not top:
            bad(n, "nested function definition")
        elif isinstance(n, FunctionCallNode) and not isinstance(n.callee, VarNode):
            bad(n, "call of a non-name")
        for ch in n.children():
            walk(ch, top=isinstance(n, ProgramNode) and isinstance(ch, FunctionDefNode))

    walk(root)
