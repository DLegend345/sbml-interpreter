"""Diagnostics: structured errors and the caret-snippet renderer."""

from __future__ import annotations

from dataclasses import dataclass, field

from .spans import Span


@dataclass
class Diagnostic:
    """One message about the program, optionally anchored at a source span."""

    severity: str  # "error" | "warning"
    kind: str  # "syntax" | "runtime" | "type" | "import"
    message: str
    span: Span | None = None
    notes: list[str] = field(default_factory=list)
    # Call stack for runtime errors, innermost first: (function name, call-site span).
    frames: list[tuple[str, Span | None]] = field(default_factory=list)


class SBMLError(Exception):
    """Base class for all language-level errors."""

    kind = "error"

    def __init__(
        self, message: str, span: Span | None = None, notes: list[str] | None = None
    ):
        super().__init__(message)
        self.message = message
        self.span = span
        self.notes = list(notes or [])
        self.frames: list[tuple[str, Span | None]] = []

    def at(self, span: Span | None) -> SBMLError:
        """Attach a span if the error does not have one yet (innermost wins)."""
        if self.span is None:
            self.span = span
        return self

    def diagnostic(self) -> Diagnostic:
        return Diagnostic(
            "error",
            self.kind,
            self.message,
            self.span,
            list(self.notes),
            list(self.frames),
        )


class SBMLSyntaxError(SBMLError):
    """Lexing or parsing failed; carries every recovered diagnostic."""

    kind = "syntax"

    def __init__(self, diagnostics: list[Diagnostic]):
        first = diagnostics[0]
        super().__init__(first.message, first.span, first.notes)
        self.diagnostics = diagnostics


class SBMLRuntimeError(SBMLError):
    """A dynamic semantic error (called ``SemanticError`` in the original baseline)."""

    kind = "runtime"


# Name used by the original baseline.
SemanticError = SBMLRuntimeError


class SBMLImportError(SBMLError):
    kind = "import"


def render(d: Diagnostic) -> str:
    """Render a diagnostic as a rustc-style snippet with ``^`` carets."""
    lines = [f"{d.severity}[{d.kind}]: {d.message}"]
    gutter = 1
    if d.span is not None and d.span.source is not None:
        src = d.span.source
        line, col = src.locate(d.span.start)
        end_line, end_col = src.locate(d.span.end)
        text = src.line_text(line)
        gutter = len(str(line))
        pad = " " * gutter
        width = (end_col - col) if end_line == line else (len(text) - col + 1)
        width = max(1, width)
        # Keep tabs in the prefix so the caret lines up with the echoed source line.
        prefix = "".join("\t" if ch == "\t" else " " for ch in text[: col - 1])
        prefix = prefix.ljust(col - 1)
        lines.append(f"{pad}--> {src.name}:{line}:{col}")
        lines.append(f"{pad} |")
        lines.append(f"{line} | {text}")
        lines.append(f"{pad} | {prefix}{'^' * width}")
    pad = " " * gutter
    for note in d.notes:
        lines.append(f"{pad} = note: {note}")
    for name, site in d.frames:
        where = (
            f" (called at {site.source.name if site.source else '?'}:{site.line}:{site.col})"
            if site
            else ""
        )
        lines.append(f"{pad} = in function `{name}`{where}")
    return "\n".join(lines)


def render_all(diags: list[Diagnostic]) -> str:
    out = "\n\n".join(render(d) for d in diags)
    errors = sum(1 for d in diags if d.severity == "error")
    warnings = len(diags) - errors
    summary = []
    if errors:
        summary.append(f"{errors} error{'s' if errors != 1 else ''}")
    if warnings:
        summary.append(f"{warnings} warning{'s' if warnings != 1 else ''}")
    return out + ("\n\n" + ", ".join(summary) if summary else "")
