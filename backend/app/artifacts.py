"""Filesystem artifacts, isolated under ``<artifacts_root>/<run_id>/``."""

import json
from pathlib import Path
from typing import Any

from app.config import Settings


class Artifacts:
    """Pure-filesystem artifact writer; nothing here touches the database."""

    def __init__(
        self, root: str | Path | None = None, *, settings: Settings | None = None
    ) -> None:
        configured = (
            root
            if root is not None
            else (settings if settings else Settings()).artifacts_root
        )
        self.root = Path(configured).resolve()

    def _resolve(self, path: str | Path) -> Path:
        candidate = Path(path)
        resolved = (
            candidate.resolve()
            if candidate.is_absolute()
            else (self.root / candidate).resolve()
        )
        if not resolved.is_relative_to(self.root):
            raise ValueError(f"artifact path escapes artifacts root: {path!r}")
        return resolved

    def path_for(self, run_id: str, name: str) -> Path:
        """Return ``<root>/<run_id>/<name>``, creating parent directories."""
        if not run_id or Path(run_id).name != run_id:
            raise ValueError(f"invalid run_id for artifact path: {run_id!r}")
        name_path = Path(name)
        if not name or name_path.is_absolute() or ".." in name_path.parts:
            raise ValueError(f"invalid artifact name: {name!r}")
        target = self._resolve(self.root / run_id / name_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def write_json(self, path: str | Path, obj: Any) -> Path:
        """Write JSON-serialisable ``obj`` under the root and return the path."""
        target = self._resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Task 22: never write secrets to disk artifacts; keep JSON valid.
        from app.secrets import scrub as _scrub

        rendered = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False)
        target.write_text(_scrub(rendered) + "\n", encoding="utf-8")
        return target

    def write_text(self, path: str | Path, text: str) -> Path:
        """Write exact text under the root and return the path."""
        target = self._resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Task 22: never write secrets to disk artifacts
        from app.secrets import scrub as _scrub

        target.write_text(_scrub(text), encoding="utf-8")
        return target
