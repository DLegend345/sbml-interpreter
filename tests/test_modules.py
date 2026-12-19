"""Module imports and cycle detection."""

from __future__ import annotations

import io

import pytest

from sbml import SBMLError, run_program
from sbml.diagnostics import SBMLImportError, SBMLSyntaxError, render
from sbml.modules import ModuleResolver
from sbml.parser import parse

from .helpers import BACKENDS


def run(files: dict[str, str], entry: str, backend: str = "ast") -> str:
    resolver = ModuleResolver(files=files)
    program = resolver.link(parse(files[entry], entry), entry)
    buf = io.StringIO()
    run_program(program, backend, out=buf)
    return buf.getvalue()


MAIN_ONLY = "{ } 0;"


@pytest.mark.parametrize("backend", BACKENDS)
def test_import_brings_in_functions_and_ignores_the_module_main(backend: str) -> None:
    files = {
        "lib.sbml": "fun double(n) = { } n * 2;\n{ print('module main must not run'); } 0;",
        "main.sbml": "import 'lib.sbml';\n{ print(double(21)); } 0;",
    }
    assert run(files, "main.sbml", backend) == "42\n"


@pytest.mark.parametrize("backend", BACKENDS)
def test_transitive_imports_and_relative_paths(backend: str) -> None:
    files = {
        "app/util/base.sbml": "fun one() = { } 1;" + MAIN_ONLY,
        "app/util/more.sbml": "import 'base.sbml'; fun two() = { } one() + 1;"
        + MAIN_ONLY,
        "app/main.sbml": "import 'util/more.sbml'; { print(two()); print(one()); } 0;",
    }
    assert run(files, "app/main.sbml", backend) == "2\n1\n"


def test_diamond_import_loads_each_module_once() -> None:
    files = {
        "d.sbml": "fun d() = { } 4;" + MAIN_ONLY,
        "b.sbml": "import 'd.sbml';" + MAIN_ONLY,
        "c.sbml": "import 'd.sbml';" + MAIN_ONLY,
        "a.sbml": "import 'b.sbml'; import 'c.sbml'; { print(d()); } 0;",
    }
    assert run(files, "a.sbml") == "4\n"  # no 'duplicate function d'


@pytest.mark.parametrize(
    ("files", "entry", "chain"),
    [
        ({"a.sbml": "import 'a.sbml';" + MAIN_ONLY}, "a.sbml", "a.sbml -> a.sbml"),
        (
            {
                "a.sbml": "import 'b.sbml';" + MAIN_ONLY,
                "b.sbml": "import 'a.sbml';" + MAIN_ONLY,
            },
            "a.sbml",
            "a.sbml -> b.sbml -> a.sbml",
        ),
        (
            {
                "a.sbml": "import 'b.sbml';" + MAIN_ONLY,
                "b.sbml": "import 'c.sbml';" + MAIN_ONLY,
                "c.sbml": "import 'b.sbml';" + MAIN_ONLY,
            },
            "a.sbml",
            "b.sbml -> c.sbml -> b.sbml",
        ),
    ],
)
def test_import_cycles_are_detected_with_the_chain(
    files: dict[str, str], entry: str, chain: str
) -> None:
    with pytest.raises(SBMLImportError) as ei:
        run(files, entry)
    assert chain in ei.value.message
    assert ei.value.span is not None and "import" in ei.value.span.text()
    assert "^" in render(ei.value.diagnostic())


def test_missing_module() -> None:
    with pytest.raises(SBMLImportError, match="file not found"):
        run({"a.sbml": "import 'nope.sbml'; { } 0;"}, "a.sbml")


def test_syntax_error_inside_module_names_the_module() -> None:
    files = {
        "lib.sbml": "fun f( = { } 1;" + MAIN_ONLY,
        "a.sbml": "import 'lib.sbml'; { } 0;",
    }
    with pytest.raises(SBMLSyntaxError) as ei:
        run(files, "a.sbml")
    assert ei.value.span.source.name == "lib.sbml"


def test_clashing_function_names_across_modules_are_a_runtime_error() -> None:
    files = {
        "lib.sbml": "fun f() = { } 1;" + MAIN_ONLY,
        "a.sbml": "import 'lib.sbml'; fun f() = { } 2; { } 0;",
    }
    with pytest.raises(SBMLError, match="duplicate function f"):
        run(files, "a.sbml")


def test_imports_from_the_real_file_system(tmp_path) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "lib.sbml").write_text("fun inc(n) = { } n + 1;\n{ } 0;\n")
    (tmp_path / "main.sbml").write_text("import 'lib.sbml';\n{ print(inc(1)); } 0;\n")
    from sbml.cli import main

    assert main([str(tmp_path / "main.sbml")]) == 0
