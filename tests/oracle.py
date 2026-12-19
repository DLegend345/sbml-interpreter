"""Run the untouched baseline interpreter in-process, as the golden oracle.

The reference files are copied to a temp dir first: PLY writes ``parser.out``/``parsetab.py``
next to the module that builds the parser, and we never want that inside ``reference/``.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import shutil
import sys
import tempfile
from pathlib import Path

REFERENCE = Path(__file__).resolve().parent.parent / "reference"
_main = None


def _load():
    global _main
    if _main is None:
        if not (REFERENCE / "sbml_main.py").exists():
            import pytest

            pytest.skip("reference/ (the baseline oracle) is not present")
        tmp = Path(tempfile.mkdtemp(prefix="sbml_ref_"))
        for f in REFERENCE.glob("*.py"):
            shutil.copy(f, tmp)
        sys.path.insert(0, str(tmp))
        # The baseline parser prints "Generating LALR tables" on first build; swallow it.
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            _main = importlib.import_module("sbml_main")
    return _main


def run_reference(mode: str, program: str) -> str:
    """Return exactly what ``python sbml_main.py <mode> file`` prints for ``program``."""
    main = _load()
    with tempfile.NamedTemporaryFile(
        "w", suffix=".sbml", delete=False, encoding="utf-8"
    ) as fh:
        fh.write(program)
        path = fh.name
    buf = io.StringIO()
    old_argv = sys.argv
    sys.argv = ["sbml_main.py", mode, path]
    try:
        with contextlib.redirect_stdout(buf):
            main.main()
    finally:
        sys.argv = old_argv
        Path(path).unlink(missing_ok=True)
    return buf.getvalue()
