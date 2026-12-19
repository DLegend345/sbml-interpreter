"""Source text and spans.

A :class:`Span` is a half-open ``[start, end)`` range of character offsets into a
:class:`Source`.  Line/column numbers (1-based) are derived lazily, so tokens and AST
nodes stay cheap and every diagnostic can be rendered from a span alone.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field


class Source:
    """A named piece of program text with a line-start index."""

    def __init__(self, text: str, name: str = "<input>") -> None:
        self.text = text
        self.name = name
        starts = [0]
        for i, ch in enumerate(text):
            if ch == "\n":
                starts.append(i + 1)
        self.line_starts = starts

    def locate(self, offset: int) -> tuple[int, int]:
        """Return the 1-based ``(line, column)`` of a character offset."""
        offset = max(0, min(offset, len(self.text)))
        i = bisect_right(self.line_starts, offset) - 1
        return i + 1, offset - self.line_starts[i] + 1

    def line_text(self, line: int) -> str:
        """Return the text of a 1-based line, without its newline."""
        start = self.line_starts[line - 1]
        end = (
            self.line_starts[line] - 1
            if line < len(self.line_starts)
            else len(self.text)
        )
        return self.text[start:end].rstrip("\r")

    def __repr__(self) -> str:
        return f"Source({self.name!r}, {len(self.text)} chars)"


@dataclass(frozen=True)
class Span:
    """Half-open character range ``[start, end)`` in a :class:`Source`."""

    start: int
    end: int
    source: Source | None = field(default=None, compare=False, repr=False)

    def to(self, other: Span | None) -> Span:
        """Smallest span covering both ``self`` and ``other``."""
        if other is None:
            return self
        return Span(
            min(self.start, other.start),
            max(self.end, other.end),
            self.source or other.source,
        )

    @property
    def line(self) -> int:
        return self.source.locate(self.start)[0] if self.source else 0

    @property
    def col(self) -> int:
        return self.source.locate(self.start)[1] if self.source else 0

    def __str__(self) -> str:
        if self.source is None:
            return f"{self.start}-{self.end}"
        sl, sc = self.source.locate(self.start)
        el, ec = self.source.locate(self.end)
        return f"{sl}:{sc}" if (sl, sc) == (el, ec) else f"{sl}:{sc}-{el}:{ec}"

    def text(self) -> str:
        return self.source.text[self.start : self.end] if self.source else ""


def union(*spans: Span | None) -> Span | None:
    """Union of any number of optional spans (``None`` if all are ``None``)."""
    out: Span | None = None
    for s in spans:
        if s is not None:
            out = s if out is None else out.to(s)
    return out
