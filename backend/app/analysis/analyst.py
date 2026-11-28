"""Repository Analyst: AST + symbol resolution + text sweep + unresolved (Task 8).

Scans every ``.py`` file in a worktree for usages of the dependency under
migration. Static imports, attribute access, calls, subclasses and re-exports
are resolved through the import namespace. Dynamically resolved usages
(``getattr``, ``__import__``, ``importlib.import_module``, monkeypatch,
reassignment, star imports) are flagged ``unresolved=True`` with a confidence
label and are never silently skipped.

A text-search sweep surfaces any remaining mentions of the dependency (in
config files or Python code the AST misses) as low-confidence findings.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

from app.checks.discovery import discover_checks
from app.contracts import (
    Confidence,
    DynamicUsage,
    RepoAnalystOutput,
    Usage,
    UsageKind,
)

_PATTERN = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


def _python_files(root: Path) -> list[Path]:
    """Return all ``.py`` files under ``root``, sorted."""
    return sorted(p for p in root.rglob("*.py") if p.is_file())


def _snippet(lines: list[str], lineno: int) -> str:
    """Return the stripped source line for ``lineno`` (1-based)."""
    if 1 <= lineno <= len(lines):
        return lines[lineno - 1].strip()
    return ""


def _is_dep_module(name: str, dep: str) -> bool:
    """True if ``name`` is ``dep`` or a submodule ``dep.x``."""
    return name == dep or name.startswith(dep + ".")


class _SymbolInfo:
    """A name resolved to the dependency, collected from import statements."""

    __slots__ = ("kind", "local", "module", "symbol")

    def __init__(self, local: str, module: str, symbol: str | None, kind: str) -> None:
        self.local = local  # name used in code
        self.module = module  # the dep module (e.g. "dep" or "dep.sub")
        self.symbol = symbol  # symbol from dep (None for module refs)
        self.kind = kind  # "module" or "symbol"


class _FileAnalyzer:
    """AST-based analysis of a single Python file."""

    def __init__(self, rel_path: str, source: str, dep: str) -> None:
        self.rel_path = rel_path
        self.lines = source.splitlines()
        self.dep = dep
        self.ns: dict[str, _SymbolInfo] = {}
        self.usages: list[Usage] = []
        self.reexports: list[Usage] = []
        self.dynamic_usages: list[DynamicUsage] = []
        self._consumed: set[int] = (
            set()
        )  # id() of Names handled as Attribute/Call parts

    # -- import collection ---------------------------------------------------

    def _collect_imports(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _is_dep_module(alias.name, self.dep):
                        local = alias.asname or alias.name.split(".")[0]
                        self.ns[local] = _SymbolInfo(local, alias.name, None, "module")
                        self.usages.append(
                            Usage(
                                file=self.rel_path,
                                line=node.lineno,
                                symbol=alias.name,
                                kind=UsageKind.IMPORT,
                                confidence=Confidence.HIGH,
                                unresolved=False,
                                snippet=_snippet(self.lines, node.lineno),
                            )
                        )
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and _is_dep_module(node.module, self.dep)
            ):
                for alias in node.names:
                    if alias.name == "*":
                        self.reexports.append(
                            Usage(
                                file=self.rel_path,
                                line=node.lineno,
                                symbol="*",
                                kind=UsageKind.REEXPORT,
                                confidence=Confidence.LOW,
                                unresolved=True,
                                snippet=_snippet(self.lines, node.lineno),
                            )
                        )
                    else:
                        local = alias.asname or alias.name
                        self.ns[local] = _SymbolInfo(
                            local, node.module, alias.name, "symbol"
                        )
                        self.usages.append(
                            Usage(
                                file=self.rel_path,
                                line=node.lineno,
                                symbol=alias.name,
                                kind=UsageKind.IMPORT,
                                confidence=Confidence.HIGH,
                                unresolved=False,
                                snippet=_snippet(self.lines, node.lineno),
                            )
                        )

    # -- usage discovery -----------------------------------------------------

    def _add_usage(
        self,
        node: ast.AST,
        symbol: str,
        kind: UsageKind,
        confidence: Confidence = Confidence.HIGH,
        unresolved: bool = False,
    ) -> None:
        self.usages.append(
            Usage(
                file=self.rel_path,
                line=node.lineno,
                symbol=symbol,
                kind=kind,
                confidence=confidence,
                unresolved=unresolved,
                snippet=_snippet(self.lines, node.lineno),
            )
        )

    def _add_dynamic(
        self,
        node: ast.AST,
        expression: str,
        reason: str,
        confidence: Confidence = Confidence.MEDIUM,
    ) -> None:
        self.dynamic_usages.append(
            DynamicUsage(
                file=self.rel_path,
                line=node.lineno,
                expression=expression,
                reason=reason,
                confidence=confidence,
                unresolved=True,
                snippet=_snippet(self.lines, node.lineno),
            )
        )

    def _resolve_base(self, base: ast.AST) -> str | None:
        """Resolve a class base expression to a dep symbol, if any."""
        if isinstance(base, ast.Name) and base.id in self.ns:
            info = self.ns[base.id]
            return info.symbol or base.id
        if isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
            info = self.ns.get(base.value.id)
            if info:
                return (
                    f"{base.value.id}.{base.attr}"
                    if info.kind == "module"
                    else f"{info.symbol}.{base.attr}"
                )
        return None

    def _resolve_call_func(self, func: ast.AST) -> str | None:
        """Resolve a call's function expression to a dep symbol, if any."""
        if isinstance(func, ast.Name) and func.id in self.ns:
            info = self.ns[func.id]
            return info.symbol or func.id
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            info = self.ns.get(func.value.id)
            if info:
                return (
                    f"{func.value.id}.{func.attr}"
                    if info.kind == "module"
                    else f"{info.symbol}.{func.attr}"
                )
        return None

    def _is_getattr_dep(self, node: ast.Call) -> str | None:
        """Return the dep-qualified expression if ``node`` is ``getattr(dep, ...)``."""
        if not isinstance(node.func, ast.Name) or node.func.id != "getattr":
            return None
        if not node.args:
            return None
        arg0 = node.args[0]
        if isinstance(arg0, ast.Name) and arg0.id in self.ns:
            return arg0.id
        if (
            isinstance(arg0, ast.Attribute)
            and isinstance(arg0.value, ast.Name)
            and arg0.value.id in self.ns
        ):
            return f"{arg0.value.id}.{arg0.attr}"
        return None

    def _is_importlib_call(self, node: ast.Call) -> bool:
        """True if ``node`` is ``importlib.import_module(dep)`` or ``import_module(dep)``."""
        func = node.func
        # importlib.import_module("dep")
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "import_module"
            and isinstance(func.value, ast.Name)
            and func.value.id == "importlib"
        ):
            return self._arg_is_literal_dep(node)
        # import_module("dep") via from importlib import import_module
        if (
            isinstance(func, ast.Name)
            and func.id == "import_module"
            and func.id in self.ns
        ):
            return False  # imported symbol, not dep itself - handled elsewhere
        # __import__("dep")
        if isinstance(func, ast.Name) and func.id == "__import__":
            return self._arg_is_literal_dep(node)
        return False

    def _arg_is_literal_dep(self, node: ast.Call) -> bool:
        if not node.args:
            return False
        arg0 = node.args[0]
        return (
            isinstance(arg0, ast.Constant)
            and isinstance(arg0.value, str)
            and arg0.value == self.dep
        )

    def _is_setattr_dep(self, node: ast.Call) -> str | None:
        """Return expression if ``node`` is ``setattr(dep, ...)``."""
        if not isinstance(node.func, ast.Name) or node.func.id != "setattr":
            return None
        if not node.args:
            return None
        arg0 = node.args[0]
        if isinstance(arg0, ast.Name) and arg0.id in self.ns:
            return arg0.id
        if (
            isinstance(arg0, ast.Attribute)
            and isinstance(arg0.value, ast.Name)
            and arg0.value.id in self.ns
        ):
            return f"{arg0.value.id}.{arg0.attr}"
        return None

    def visit(self, tree: ast.AST) -> None:
        """Run import collection then usage discovery over ``tree``."""
        self._collect_imports(tree)
        self._discover(tree)

    def _discover(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                self._consumed.add(id(node.value))
                if isinstance(node.value, ast.Name) and node.value.id in self.ns:
                    info = self.ns[node.value.id]
                    symbol = (
                        f"{node.value.id}.{node.attr}"
                        if info.kind == "module"
                        else f"{info.symbol}.{node.attr}"
                    )
                    self._add_usage(node, symbol, UsageKind.ATTRIBUTE)
            elif isinstance(node, ast.Call):
                self._consumed.add(id(node.func))
                # Dynamic: getattr(dep, ...)
                g = self._is_getattr_dep(node)
                if g is not None:
                    self._add_dynamic(
                        node,
                        f"getattr({g}, ...)",
                        "dynamic attribute resolution via getattr",
                    )
                    continue
                # Dynamic: setattr(dep, ...)
                s = self._is_setattr_dep(node)
                if s is not None:
                    self._add_dynamic(
                        node,
                        f"setattr({s}, ...)",
                        "monkeypatch / attribute assignment via setattr",
                    )
                    continue
                # Dynamic: __import__("dep") / importlib.import_module("dep")
                if self._is_importlib_call(node):
                    self._add_dynamic(
                        node,
                        f"{ast.dump(node.func)[:40]}",
                        "dynamic import via __import__ or importlib",
                    )
                    continue
                # Regular call: dep.Foo() or Foo()
                symbol = self._resolve_call_func(node.func)
                if symbol:
                    self._add_usage(node, symbol, UsageKind.CALL)
            elif isinstance(node, ast.ClassDef):
                for base in node.bases:
                    symbol = self._resolve_base(base)
                    if symbol:
                        self._add_usage(node, symbol, UsageKind.SUBCLASS)
                        break
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                if id(node) in self._consumed:
                    continue
                if node.id in self.ns:
                    info = self.ns[node.id]
                    symbol = info.symbol or node.id
                    self._add_usage(node, symbol, UsageKind.OTHER)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Attribute) and isinstance(
                        target.value, ast.Name
                    ):
                        if target.value.id in self.ns:
                            self._add_dynamic(
                                node,
                                f"{target.value.id}.{target.attr} = ...",
                                "monkeypatch / attribute assignment on dependency module",
                                Confidence.MEDIUM,
                            )
                    elif isinstance(target, ast.Name) and target.id in self.ns:
                        self._add_dynamic(
                            node,
                            f"{target.id} = ...",
                            "reassignment of dependency import",
                            Confidence.MEDIUM,
                        )

    # -- results -------------------------------------------------------------

    def results(self) -> tuple[list[Usage], list[Usage], list[DynamicUsage]]:
        return self.usages, self.reexports, self.dynamic_usages


# -- project layout ----------------------------------------------------------


def _project_layout(root: Path) -> dict[str, object]:
    """Describe the project layout of ``root``."""
    layout: dict[str, object] = {
        "root": str(root),
        "pyproject": (root / "pyproject.toml").is_file(),
        "uv_lock": (root / "uv.lock").is_file(),
        "src_layout": (root / "src").is_dir(),
        "packages": [],
        "test_dirs": [],
        "test_patterns": ["test_*.py", "*_test.py"],
    }
    # Package directories (contain __init__.py)
    for candidate in sorted(root.iterdir()):
        if candidate.is_dir() and not candidate.name.startswith("."):
            if (candidate / "__init__.py").is_file():
                layout["packages"].append(candidate.name)
            if candidate.name in ("tests", "test") or candidate.name.startswith("test"):
                layout["test_dirs"].append(candidate.name)
    # Also look under src/ for src layout
    src = root / "src"
    if src.is_dir():
        for candidate in sorted(src.iterdir()):
            if candidate.is_dir() and (candidate / "__init__.py").is_file():
                layout["packages"].append(f"src/{candidate.name}")
    return layout


# -- text sweep --------------------------------------------------------------


def _line_spans(
    source: str,
) -> dict[int, tuple[list[tuple[int, int]], list[tuple[int, int]]]]:
    """Return per-line ``(string_ranges, comment_ranges)`` char spans for ``source``.

    Tokenizes the whole source once so ``tokenize`` sees a proper EOF instead of
    looping forever on a single repeated line.
    """
    spans: dict[int, tuple[list[tuple[int, int]], list[tuple[int, int]]]] = {}
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    except tokenize.TokenError, SyntaxError, IndentationError:
        return spans
    for tok in tokens:
        line_no = tok.start[0]
        if line_no not in spans:
            spans[line_no] = ([], [])
        str_ranges, comment_ranges = spans[line_no]
        if tok.type == tokenize.STRING:
            str_ranges.append((tok.start[1], tok.end[1]))
        elif tok.type == tokenize.COMMENT:
            comment_ranges.append((tok.start[1], tok.end[1]))
    return spans


def _inside_any(pos: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= pos < end for start, end in ranges)


def _text_sweep_python(
    root: Path,
    dep: str,
    covered: set[tuple[str, int]],
) -> list[Usage]:
    """Regex sweep over .py files for dep mentions not already covered by AST."""
    findings: list[Usage] = []
    pattern = re.compile(rf"\b{re.escape(dep)}\b")
    for path in _python_files(root):
        try:
            source = path.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            continue
        rel = str(path.relative_to(root))
        spans = _line_spans(source)
        lines = source.splitlines()
        for lineno, line in enumerate(lines, start=1):
            if (rel, lineno) in covered:
                continue
            str_ranges, comment_ranges = spans.get(lineno, ([], []))
            for m in pattern.finditer(line):
                pos = m.start()
                if _inside_any(pos, str_ranges) or _inside_any(pos, comment_ranges):
                    continue
                findings.append(
                    Usage(
                        file=rel,
                        line=lineno,
                        symbol=dep,
                        kind=UsageKind.OTHER,
                        confidence=Confidence.LOW,
                        unresolved=True,
                        snippet=line.strip(),
                    )
                )
    return findings


def _text_sweep_config(root: Path, dep: str) -> list[Usage]:
    """Regex sweep over config files for dep mentions."""
    findings: list[Usage] = []
    config_files = ("pyproject.toml", "setup.cfg", "setup.py", "tox.ini")
    pattern = re.compile(rf"\b{re.escape(dep)}\b")
    for name in config_files:
        path = root / name
        if not path.is_file():
            continue
        try:
            source = path.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            continue
        lines = source.splitlines()
        for lineno, line in enumerate(lines, start=1):
            if pattern.search(line):
                findings.append(
                    Usage(
                        file=name,
                        line=lineno,
                        symbol=dep,
                        kind=UsageKind.CONFIG,
                        confidence=Confidence.HIGH,
                        unresolved=False,
                        snippet=line.strip(),
                    )
                )
    return findings


# -- public API --------------------------------------------------------------


def analyze_repo(worktree: str | Path, dep: str) -> RepoAnalystOutput:
    """Analyze ``worktree`` for usages of dependency ``dep``.

    Combines AST-based symbol resolution with a text-search sweep. Static
    imports, attribute access, calls, subclasses and re-exports are resolved
    through the import namespace. Dynamically resolved usages
    (``getattr``, ``__import__``, ``importlib.import_module``, monkeypatch,
    reassignment, star imports) are flagged ``unresolved=True`` with a
    confidence label and are never silently skipped.

    Returns a :class:`RepoAnalystOutput` with usages, reexports,
    dynamic_usages, project layout, and the checks detected in the worktree
    (via Task 7 ``discover_checks``).
    """
    root = Path(worktree)
    files = _python_files(root)

    all_usages: list[Usage] = []
    all_reexports: list[Usage] = []
    all_dynamic: list[DynamicUsage] = []
    covered: set[tuple[str, int]] = set()

    for path in files:
        try:
            source = path.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            continue
        try:
            tree = ast.parse(source, filename=str(path))
        except SyntaxError:
            continue
        rel = str(path.relative_to(root))
        analyzer = _FileAnalyzer(rel, source, dep)
        analyzer.visit(tree)
        usages, reexports, dynamic = analyzer.results()
        all_usages.extend(usages)
        all_reexports.extend(reexports)
        all_dynamic.extend(dynamic)
        for u in usages + reexports:
            covered.add((u.file, u.line))
        for d in dynamic:
            covered.add((d.file, d.line))

    # Text sweep for anything the AST missed
    all_usages.extend(_text_sweep_python(root, dep, covered))
    all_usages.extend(_text_sweep_config(root, dep))

    project_layout = _project_layout(root)
    checks_present = discover_checks(root)

    return RepoAnalystOutput(
        usages=all_usages,
        reexports=all_reexports,
        dynamic_usages=all_dynamic,
        project_layout=project_layout,
        checks_present=checks_present,
    )
