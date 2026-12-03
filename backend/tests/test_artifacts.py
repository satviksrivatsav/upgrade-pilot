"""Artifacts: deterministic per-run paths, JSON/text writes, no escapes."""

import json
from pathlib import Path

import pytest

from app.artifacts import Artifacts
from app.config import Settings


@pytest.fixture
def artifacts(tmp_path: Path) -> Artifacts:
    return Artifacts(root=tmp_path / "artifacts")


def test_root_and_path_for(artifacts: Artifacts, tmp_path: Path) -> None:
    assert artifacts.root == tmp_path / "artifacts"
    path = artifacts.path_for("run-1", "evidence.json")
    assert path == artifacts.root / "run-1" / "evidence.json"
    assert path.parent.is_dir()


def test_write_json_creates_dirs(artifacts: Artifacts) -> None:
    path = artifacts.write_json("run-1/nested/evidence.json", {"a": [1, {"b": None}]})
    assert path.parent.is_dir()
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": [1, {"b": None}]}


def test_write_json_accepts_path_for(artifacts: Artifacts) -> None:
    path = artifacts.write_json(
        artifacts.path_for("run-2", "evidence.json"), {"ok": True}
    )
    assert json.loads(path.read_text(encoding="utf-8")) == {"ok": True}


def test_write_json_scrubs_secrets_without_invalidating_json(
    artifacts: Artifacts,
) -> None:
    path = artifacts.write_json(
        "run-2/secrets.json",
        {
            "token": "leak123",
            "nested": {"password": "hunter2"},
            "note": "password=hunter3",
            "ok": 1,
        },
    )

    raw = path.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    assert parsed["token"] == "***REDACTED***"
    assert parsed["nested"]["password"] == "***REDACTED***"
    assert "password=hunter3" not in parsed["note"]
    assert parsed["ok"] == 1
    assert "leak123" not in raw
    assert "hunter2" not in raw
    assert "hunter3" not in raw


def test_write_text(artifacts: Artifacts) -> None:
    path = artifacts.write_text(artifacts.path_for("run-3", "report.md"), "# Report\n")
    assert path.read_text(encoding="utf-8") == "# Report\n"


def test_rejects_path_escapes(artifacts: Artifacts) -> None:
    with pytest.raises(ValueError):
        artifacts.path_for("run-1", "../escape.txt")
    with pytest.raises(ValueError):
        artifacts.path_for("../outside", "escape.txt")
    with pytest.raises(ValueError):
        artifacts.write_text(artifacts.root.parent / "outside.txt", "x")


def test_uses_settings_root(tmp_path: Path) -> None:
    artifacts = Artifacts(settings=Settings(artifacts_root=tmp_path / "custom"))
    assert artifacts.root == tmp_path / "custom"
    path = artifacts.write_text("run-1/note.txt", "hi")
    assert path == tmp_path / "custom" / "run-1" / "note.txt"
