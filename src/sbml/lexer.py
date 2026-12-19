"""PLY lexer with span-tracked tokens and context-sensitive ``-`` handling.

Compatibility notes (see README "Language reference"):

* The baseline lexer fused a leading ``-`` into every integer literal (``-?\\d+``), which made
  ``x-1`` a syntax error.  Here the :class:`TokenStream` wrapper fuses ``-`` into a literal
  only when it is adjacent to the digits *and* no operand precedes it.  That fixes ``x-1``
  while keeping ``-2^2`` == 4 and ``2--3`` == 5 exactly as in the baseline.
* ``fn``, ``import`` are new reserved words; ``#`` starts a line comment.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any

import ply.lex as lex

from .diagnostics import Diagnostic
from .spans import Source, Span

reserved = {
    "True": "BOOL_T",
    "False": "BOOL_F",
    "div": "DIV",
    "mod": "MOD",
    "andalso": "ANDALSO",
    "orelse": "ORELSE",
    "not": "NOT",
    "print": "PRINT",
    "if": "IF",
    "else": "ELSE",
    "while": "WHILE",
    "fun": "FUN",
    "fn": "FN",
    "import": "IMPORT",
}

# Synthetic first tokens select the grammar entry point (program / REPL statements / REPL expr).
ENTRY_TOKENS = ("ENTRY_PROGRAM", "ENTRY_STMTS", "ENTRY_EXPR")

tokens = (
    ("NUMBER", "STRING", "ID")
    + ("PLUS", "MINUS", "TIMES", "DIVIDE", "POW")
    + ("LT", "LE", "EQ", "NE", "GE", "GT")
    + ("LPAREN", "RPAREN", "LBRACKET", "RBRACKET", "COMMA", "LBRACE", "RBRACE")
    + ("SEMI", "ASSIGN", "ARROW", "COMMENT")
    + tuple(reserved.values())
    + ENTRY_TOKENS
)

t_PLUS = r"\+"
t_MINUS = r"-"
t_TIMES = r"\*"
t_DIVIDE = r"/"
t_POW = r"\^"
t_LE = r"<="
t_LT = r"<"
t_GE = r">="
t_GT = r">"
t_EQ = r"=="
t_NE = r"!="
t_ARROW = r"=>"
t_LPAREN = r"\("
t_RPAREN = r"\)"
t_LBRACKET = r"\["
t_RBRACKET = r"\]"
t_COMMA = r","
t_LBRACE = r"\{"
t_RBRACE = r"\}"
t_SEMI = r";"
t_ASSIGN = r"="

t_ignore = " \t\r"


def t_COMMENT(t: Any) -> Any:
    r"\#[^\n]*"
    return t  # filtered by TokenStream (an error in strict legacy mode)


def t_NUMBER(t: Any) -> Any:
    r"\d+"
    t.value = int(t.value)
    return t


def t_STRING(t: Any) -> Any:
    r"(\"([^\\\n]|(\\.))*?\")|(\'([^\\\n]|(\\.))*?\')"
    s = t.value
    # Same (order-dependent) unescaping chain as in the baseline, kept for bug-compatibility.
    t.value = (
        s[1:-1]
        .replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace('\\"', '"')
        .replace("\\'", "'")
        .replace("\\\\", "\\")
    )
    return t


def t_ID(t: Any) -> Any:
    r"[A-Za-z][A-Za-z0-9_]*"
    if t.value in reserved:
        t.type = reserved[t.value]
    return t


def t_newline(t: Any) -> None:
    r"\n+"
    t.lexer.lineno += len(t.value)


def t_error(t: Any) -> None:
    ch = t.value[0]
    span = Span(t.lexpos, t.lexpos + 1, t.lexer.sbml_source)
    if ch in "\"'":
        diag = Diagnostic(
            "error",
            "syntax",
            "unterminated string literal",
            span,
            ["strings must close on the same line"],
        )
    else:
        diag = Diagnostic("error", "syntax", f"unexpected character {ch!r}", span)
    t.lexer.sbml_diags.append(diag)
    t.lexer.skip(1)


_BASE = lex.lex(module=sys.modules[__name__])

# A ``-`` directly after one of these is a binary operator, never the sign of a literal.
OPERAND_END = frozenset({"NUMBER", "STRING", "ID", "BOOL_T", "BOOL_F", "RPAREN", "RBRACKET"})


@dataclass
class Token:
    type: str
    value: Any
    span: Span

    def __str__(self) -> str:
        return f"{self.span.line}:{self.span.col}\t{self.type}\t{self.value!r}"


class TokenStream:
    """Adapts the PLY lexer: attaches spans, fuses signed literals, injects the entry token."""

    def __init__(
        self,
        source: Source,
        diags: list[Diagnostic],
        entry: str | None = None,
        legacy: bool = False,
    ):
        self.source = source
        self.legacy = (
            legacy  # strict baseline lexing: always-fused minus, no comments, no new keywords
        )
        self._diags = diags
        self._lexer = _BASE.clone()
        self._lexer.input(source.text)
        self._lexer.sbml_source = source
        self._lexer.sbml_diags = diags
        self._buf: list[Any] = []
        self.prev_span: Span | None = None  # span of the token before the lookahead
        self.cur_span: Span | None = None
        self._prev: str | None = None
        self._entry = entry

    # PLY's parser calls ``input`` only when it is passed text; we feed the text ourselves.
    def input(self, text: str) -> None:  # pragma: no cover - interface requirement
        pass

    def _raw(self) -> Any:
        if self._buf:
            return self._buf.pop()
        while True:
            tok = self._lexer.token()
            if tok is None:
                return None
            tok.endlexpos = self._lexer.lexpos
            tok.span = Span(tok.lexpos, tok.endlexpos, self.source)
            if tok.type == "COMMENT":
                if self.legacy:
                    self._diags.append(
                        Diagnostic(
                            "error",
                            "syntax",
                            "unexpected character '#'",
                            Span(tok.lexpos, tok.lexpos + 1, self.source),
                        )
                    )
                continue
            if self.legacy and tok.type in ("FN", "IMPORT"):
                tok.type = "ID"
            return tok

    def token(self) -> Any:
        tok = self._next_token()
        if tok is not None:
            self.prev_span, self.cur_span = self.cur_span, tok.span
        return tok

    def _next_token(self) -> Any:
        if self._entry is not None:
            entry, self._entry = self._entry, None
            tok = lex.LexToken()
            tok.type, tok.value, tok.lineno, tok.lexpos = entry, entry, 1, 0
            tok.endlexpos = 0
            tok.span = Span(0, 0, self.source)
            return tok
        tok = self._raw()
        if tok is None:
            return None
        if tok.type == "MINUS" and (self.legacy or self._prev not in OPERAND_END):
            nxt = self._raw()
            if nxt is not None and nxt.type == "NUMBER" and nxt.lexpos == tok.endlexpos:
                nxt.value = -nxt.value
                nxt.lexpos = tok.lexpos
                nxt.span = Span(tok.lexpos, nxt.endlexpos, self.source)
                tok = nxt
            elif nxt is not None:
                self._buf.append(nxt)
        self._prev = tok.type
        return tok


def tokenize(
    text: str, name: str = "<input>", *, legacy: bool = False
) -> tuple[list[Token], list[Diagnostic]]:
    """Tokenize ``text``; returns the tokens and any lexical diagnostics."""
    source = Source(text, name)
    diags: list[Diagnostic] = []
    stream = TokenStream(source, diags, legacy=legacy)
    out: list[Token] = []
    while (tok := stream.token()) is not None:
        out.append(Token(tok.type, tok.value, tok.span))
    return out, diags
