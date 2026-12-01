"""TDD tests for Task 8: Repository Analyst (AST + symbol resolution + sweep + unresolved)."""

from __future__ import annotations

from pathlib import Path

from app.analysis import analyze_repo
from app.contracts import (
    CheckKind,
    Confidence,
    RepoAnalystOutput,
    Usage,
    UsageKind,
)

MODULE_WITH_USAGES = """\
import dep
from dep import Foo, Bar as Baz
import dep as d

x = dep.Foo
y = dep.Foo()
z = Foo()
w = Baz()
q = d.Foo()

class Sub(dep.Base):
    pass

class Sub2(Foo):
    pass

from dep import *

def runtime():
    return getattr(dep, "something")
    return getattr(d, name)
    return __import__("dep")
    return importlib.import_module("dep")

dep.Foo = lambda: None
dep = "reassigned"

# just a comment mentioning dep
s = "dep is just a string"
"""

MODULE_WITHOUT_USAGES = """\
import os
import sys

x = 1 + 2

def hello():
    print("hello")
"""


def _write(tmp_path: Path, rel: str, content: str) -> Path:
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def _usage_by_symbol(output: RepoAnalystOutput, symbol: str) -> list[Usage]:
    return [u for u in output.usages if u.symbol == symbol]


# --- analyze_repo -----------------------------------------------------------


def test_analyze_repo_returns_repo_analyst_output(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", MODULE_WITHOUT_USAGES)
    output = analyze_repo(tmp_path, "dep")
    assert isinstance(output, RepoAnalystOutput)
    assert isinstance(output.usages, list)
    assert isinstance(output.reexports, list)
    assert isinstance(output.dynamic_usages, list)
    assert isinstance(output.project_layout, dict)
    assert isinstance(output.checks_present, list)


def test_analyze_repo_empty_repo(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = []\n',
        encoding="utf-8",
    )
    output = analyze_repo(tmp_path, "dep")
    assert output.usages == []
    assert output.reexports == []
    assert output.dynamic_usages == []
    assert output.project_layout["pyproject"] is True
    assert output.checks_present == []


def test_analyze_repo_finds_plain_import(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "import dep\n")
    output = analyze_repo(tmp_path, "dep")
    found = [u for u in output.usages if u.file == "a.py" and u.symbol == "dep"]
    assert len(found) == 1
    u = found[0]
    assert u.kind == UsageKind.IMPORT
    assert u.confidence == Confidence.HIGH
    assert u.unresolved is False
    assert u.line == 1


def test_analyze_repo_finds_from_import(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "from dep import Foo\n")
    output = analyze_repo(tmp_path, "dep")
    found = _usage_by_symbol(output, "Foo")
    assert len(found) == 1
    u = found[0]
    assert u.kind == UsageKind.IMPORT
    assert u.confidence == Confidence.HIGH
    assert u.unresolved is False


def test_analyze_repo_resolves_alias(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "import dep as d\nd.Foo()\n")
    output = analyze_repo(tmp_path, "dep")
    calls = [u for u in output.usages if u.kind == UsageKind.CALL]
    assert any("d.Foo" in u.symbol or u.symbol == "d.Foo" for u in calls), calls


def test_analyze_repo_finds_attribute_access(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "import dep\nx = dep.Foo.bar\n")
    output = analyze_repo(tmp_path, "dep")
    attrs = [u for u in output.usages if u.kind == UsageKind.ATTRIBUTE]
    assert len(attrs) >= 1


def test_analyze_repo_finds_call(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "from dep import Foo\nFoo()\n")
    output = analyze_repo(tmp_path, "dep")
    calls = [u for u in output.usages if u.kind == UsageKind.CALL]
    assert any(u.symbol == "Foo" for u in calls), calls


def test_analyze_repo_finds_subclass(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "from dep import Base\nclass Sub(Base):\n    pass\n")
    output = analyze_repo(tmp_path, "dep")
    subs = [u for u in output.usages if u.kind == UsageKind.SUBCLASS]
    assert any(u.symbol == "Base" for u in subs), subs


def test_analyze_repo_flags_star_import_as_reexport(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "from dep import *\n")
    output = analyze_repo(tmp_path, "dep")
    assert len(output.reexports) == 1
    r = output.reexports[0]
    assert r.kind == UsageKind.REEXPORT
    assert r.unresolved is True
    assert r.confidence in (Confidence.LOW, Confidence.MEDIUM)


def test_analyze_repo_flags_getattr_as_dynamic(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", 'import dep\ngetattr(dep, "something")\n')
    output = analyze_repo(tmp_path, "dep")
    assert len(output.dynamic_usages) >= 1
    dyn = output.dynamic_usages[0]
    assert dyn.unresolved is True
    assert dyn.confidence in (Confidence.HIGH, Confidence.MEDIUM, Confidence.LOW)
    assert "dep" in dyn.expression


def test_analyze_repo_flags_monkeypatch_as_dynamic(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "import dep\ndep.Foo = lambda: None\n")
    output = analyze_repo(tmp_path, "dep")
    assert len(output.dynamic_usages) >= 1
    assert output.dynamic_usages[0].unresolved is True


def test_analyze_repo_does_not_match_comment_or_plain_string(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(
        tmp_path, "a.py", '# dep mentioned in a comment\ns = "dep is just a string"\n'
    )
    output = analyze_repo(tmp_path, "dep")
    a_usages = [u for u in output.usages if u.file == "a.py"]
    assert a_usages == [], a_usages
    assert output.dynamic_usages == [], output.dynamic_usages


def test_analyze_repo_no_false_positives_for_unrelated_module(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["other"]\n',
    )
    _write(tmp_path, "a.py", MODULE_WITHOUT_USAGES)
    output = analyze_repo(tmp_path, "dep")
    assert output.usages == []
    assert output.reexports == []
    assert output.dynamic_usages == []


def test_analyze_repo_project_layout(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "import dep\n")
    (tmp_path / "tests").mkdir()
    _write(tmp_path, "tests/test_a.py", "def test_x(): pass\n")
    output = analyze_repo(tmp_path, "dep")
    layout = output.project_layout
    assert layout["root"] == str(tmp_path)
    assert "pyproject" in layout
    assert layout["pyproject"] is True
    assert "test_dirs" in layout


def test_analyze_repo_checks_present_uses_task7(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
    )
    _write(tmp_path, "a.py", "import dep\n")
    output = analyze_repo(tmp_path, "dep")
    assert CheckKind.PYTEST in output.checks_present


def test_analyze_repo_import_submodule(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "from dep.sub import Foo\n")
    output = analyze_repo(tmp_path, "dep")
    assert len(output.usages) >= 1
    assert output.usages[0].symbol == "Foo"


def test_analyze_repo_snippet_populated(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = ["dep"]\n',
    )
    _write(tmp_path, "a.py", "import dep\n")
    output = analyze_repo(tmp_path, "dep")
    assert output.usages[0].snippet == "import dep"
