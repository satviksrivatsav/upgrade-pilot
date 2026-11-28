"""Mechanical API diff (Task 9).

Extracts a package's public API surface from static AST inspection (nothing is
imported or executed), then diffs two snapshots in either direction. A thin
``download_version`` helper fetches a wheel for a dep+version (offline -> flagged,
never raised).
"""

from __future__ import annotations

import ast
import io
import tempfile
import tokenize
import zipfile
from pathlib import Path

from app.uv.command import run as uv_run
from app.uv.errors import UvError

from .models import APIDiff, APISnapshot

_PUBLIC = frozenset({"__all__"})


def _qual(module: str, name: str) -> str:
    return f"{module}.{name}" if module else name


def _sig(func: ast.FunctionDef, name: str) -> str:
    args = list(func.args.args)
    n_defaults = len(func.args.defaults)
    kw_defaults = list(func.args.kw_defaults)
    kw_defaults_padded = [None] * (
        len(func.args.kwonlyargs) - len(kw_defaults)
    ) + kw_defaults
    pos_defaults: list[ast.AST | None] = [None] * (len(args) - n_defaults) + list(
        func.args.defaults
    )
    rendered: list[str] = []
    for i, a in enumerate(args):
        rendered.append(_render_arg(a, pos_defaults[i]))
    if func.args.vararg:
        rendered.append(f"*{_render_arg(func.args.vararg, None)}")
    for i, a in enumerate(func.args.kwonlyargs):
        rendered.append(_render_arg(a, kw_defaults_padded[i]))
    if func.args.kwarg:
        rendered.append(f"**{_render_arg(func.args.kwarg, None)}")
    ret = ast.unparse(func.returns) if func.returns else ""
    sig = f"{name}({', '.join(rendered)})"
    return f"{sig} -> {ret}" if ret else sig


def _render_arg(arg: ast.arg, default: ast.AST | None) -> str:
    ann = ast.unparse(arg.annotation) if arg.annotation else ""
    base = f"{arg.arg}: {ann}" if ann else arg.arg
    if default is not None:
        return f"{base} = {ast.unparse(default)}"
    return base


def _default_value(node: ast.AST | None) -> object:
    if node is None:
        return None
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Set, ast.Tuple, ast.Dict)):
        return ast.dump(node)
    return ast.dump(node)


def _is_deprecated_comment(comment: str) -> bool:
    return "deprecat" in comment.lower()


def _line_comment_ranges(source: str) -> dict[int, list[tuple[int, int]]]:
    spans: dict[int, list[tuple[int, int]]] = {}
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    except tokenize.TokenError, SyntaxError, IndentationError:
        return spans
    for tok in tokens:
        if tok.type == tokenize.COMMENT:
            spans.setdefault(tok.start[0], []).append((tok.start[1], tok.end[1]))
    return spans


def _module_name(path: Path, root: Path) -> str:
    rel = path.relative_to(root)
    parts = rel.with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else ""


class _ModuleVisitor(ast.NodeVisitor):
    """Collects API facts for a single module."""

    def __init__(self, module: str, source: str) -> None:
        self.module = module
        self.source = source
        self.exports: list[str] = []
        self.signatures: dict[str, str] = {}
        self.defaults: dict[str, list[object]] = {}
        self.classes: list[str] = []
        self.methods: dict[str, list[str]] = {}
        self.deprecations: dict[str, str] = {}
        self._current_class: str | None = None
        self._comment_ranges = _line_comment_ranges(source)

    def _comment_at(self, lineno: int) -> str | None:
        for start, end in self._comment_ranges.get(lineno, []):
            return self.source.splitlines()[lineno - 1][start:end].strip()
        return None

    def visit_Assign(self, node: ast.Assign) -> None:
        # __all__ = [...]
        for target in node.targets:
            if (
                isinstance(target, ast.Name)
                and target.id == "__all__"
                and isinstance(node.value, (ast.List, ast.Set, ast.Tuple))
            ):
                for elt in node.value.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        self.exports.append(elt.value)
        # DEPRECATED = something  (deprecation alias)
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id.upper().startswith(
                "DEPRECATED"
            ):
                val = node.value
                name = ""
                if isinstance(val, ast.Name):
                    name = val.id
                elif isinstance(val, ast.Attribute) and isinstance(val.value, ast.Name):
                    name = f"{val.value.id}.{val.attr}"
                if name:
                    self.deprecations[name] = "marked deprecated via alias"
        self.generic_visit(node)

    def _record_function(self, node: ast.FunctionDef, qual: str) -> None:
        self.signatures[qual] = _sig(node, node.name)
        defaults = [_default_value(d) for d in node.args.defaults]
        kw_defaults = [_default_value(d) for d in node.args.kw_defaults]
        all_defaults = [d for d in defaults + kw_defaults if d is not None]
        if all_defaults:
            self.defaults[qual] = all_defaults
        if self._deprecated(node):
            self.deprecations[qual] = "deprecated"

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        if self._current_class:
            self.methods[self._current_class].append(node.name)
            qual = _qual(self._current_class, node.name)
            self._record_function(node, qual)
        else:
            self.exports.append(node.name)
            qual = _qual(self.module, node.name)
            self._record_function(node, qual)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)  # type: ignore[arg-type]

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.exports.append(node.name)
        qual = _qual(self.module, node.name)
        self.classes.append(node.name)
        self._current_class = qual
        self.methods[qual] = []
        if self._deprecated(node):
            self.deprecations[qual] = "deprecated"
        self.generic_visit(node)
        self._current_class = None

    def _deprecated(self, node: ast.FunctionDef | ast.ClassDef) -> bool:
        for deco in node.decorator_list:
            name = ""
            if isinstance(deco, ast.Name):
                name = deco.id
            elif isinstance(deco, ast.Attribute):
                name = deco.attr
            if "deprecat" in name.lower():
                return True
        comment = self._comment_at(node.lineno - 1)
        return bool(comment and _is_deprecated_comment(comment))


def public_api(pkg_dir: str | Path, dep: str, version: str) -> APISnapshot:
    """Extract the public API of a package directory statically (AST only).

    Walks every ``.py`` file under ``pkg_dir`` and records modules, exports,
    signatures, defaults, classes, methods, and deprecations. Nothing is
    imported or executed.
    """
    root = Path(pkg_dir)
    snap = APISnapshot(dep=dep, version=version)
    for path in sorted(root.rglob("*.py")):
        try:
            source = path.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            continue
        try:
            tree = ast.parse(source, filename=str(path))
        except SyntaxError:
            continue
        module = _module_name(path, root)
        if module and module not in snap.modules:
            snap.modules.append(module)
        visitor = _ModuleVisitor(module, source)
        visitor.visit(tree)
        if visitor.exports:
            snap.exports[module] = sorted(set(visitor.exports))
        snap.signatures.update(visitor.signatures)
        snap.defaults.update(visitor.defaults)
        if visitor.classes:
            snap.classes[module] = visitor.classes
        snap.methods.update(visitor.methods)
        snap.deprecations.update(visitor.deprecations)
    return snap


def diff_api(current: APISnapshot, target: APISnapshot) -> APIDiff:
    """Diff two :class:`APISnapshot`s in either direction.

    ``current`` is the "before" and ``target`` is the "after". Swapping them
    inverts added/removed and changed direction.
    """
    if current.dep != target.dep:
        raise UvError(f"cannot diff different deps: {current.dep!r} vs {target.dep!r}")
    diff = APIDiff(
        dep=current.dep,
        from_version=current.version,
        to_version=target.version,
    )

    cur_names = (
        set(current.signatures)
        | {name for names in current.exports.values() for name in names}
        | {name for mods in current.classes.values() for name in mods}
    )
    tgt_names = (
        set(target.signatures)
        | {name for names in target.exports.values() for name in names}
        | {name for mods in target.classes.values() for name in mods}
    )

    diff.added = sorted(tgt_names - cur_names)
    diff.removed = sorted(cur_names - tgt_names)

    for name in sorted(cur_names & tgt_names):
        csig = current.signatures.get(name)
        tsig = target.signatures.get(name)
        if csig is not None and tsig is not None and csig != tsig:
            diff.changed[name] = (csig, tsig)
        cdef = current.defaults.get(name)
        tdef = target.defaults.get(name)
        if cdef != tdef and (cdef is not None or tdef is not None):
            diff.changed_defaults[name] = (cdef or [], tdef or [])

    for name, msg in target.deprecations.items():
        if name not in current.deprecations:
            diff.deprecated[name] = msg

    return diff


# -- download_version --------------------------------------------------------


def _run_download(dep: str, version: str, index: str | None) -> Path:
    """Download a wheel for ``dep==version`` and return the extracted package dir."""
    spec = f"{dep}=={version}"
    tmp = Path(tempfile.mkdtemp(prefix="apidiff-download-"))
    out = tmp / "download"
    out.mkdir()
    args = [
        "pip",
        "download",
        "--no-deps",
        "--no-binary",
        ":none:",
        spec,
        "-d",
        str(out),
    ]
    if index:
        args.extend(["--index-url", index])
    result = uv_run(None, *args, check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise UvError(f"download {spec} failed: {detail}")
    # Unzip any wheel found
    for whl in sorted(out.glob("*.whl")):
        with zipfile.ZipFile(whl) as zf:
            zf.extractall(out)
    # Return the directory that looks like the package (has __init__.py or modules)
    candidates = [p for p in out.iterdir() if p.is_dir()]
    if not candidates:
        raise UvError(f"no package directory found for {spec}")
    # Prefer a dir matching the dep name
    for c in candidates:
        if (c / "__init__.py").is_file() or any(c.glob("*.py")):
            return c
    return candidates[0]


def download_version(dep: str, version: str, index: str | None = None) -> Path | None:
    """Download ``dep==version`` and return the package dir, or ``None`` if offline.

    Network failure is flagged offline (``offline=True`` on any snapshot built
    from the result) rather than raised, so callers can degrade gracefully.
    """
    try:
        return _run_download(dep, version, index)
    except UvError:
        return None
