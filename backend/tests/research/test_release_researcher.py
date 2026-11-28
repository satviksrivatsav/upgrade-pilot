"""TDD tests for Task 10: Release Researcher (sources + citations + offline)."""

from __future__ import annotations

import json

import httpx

from app.contracts import Confidence, Direction, ReleaseResearchOutput
from app.research import research

PYPI_JSON = {
    "info": {
        "name": "example",
        "version": "2.0.0",
        "home_page": "https://example.com",
        "package_url": "https://pypi.org/project/example/",
        "project_urls": {
            "Changelog": "https://example.com/CHANGELOG",
            "Documentation": "https://example.com/docs",
            "Source": "https://example.com/repo",
        },
    },
    "releases": {"1.0.0": [], "2.0.0": []},
}

MIGRATION_GUIDE = """\
# Upgrading example 1.x -> 2.0

## Breaking changes

- `foo` parameter was removed from `compute`.
- `legacy_fn` was removed.
- `Config` was renamed to `Settings`.
- `bar()` now requires a `strict` argument.

## New features

- Added `new_fn`.
"""

CHANGELOG = """\
# Changelog

## [2.0.0] - 2024-01-01

### Breaking Changes

- `legacy_fn` removed.
- `compute` default changed from `y=10` to `y=20`.

### Added

- `new_fn` added.

## [1.0.0] - 2023-01-01

### Added

- Initial release.
"""

RELEASE_NOTES = """\
# 2.0.0 Release Notes

Breaking: `OldClass` removed. Migration guide available.

Highlights: performance improvements.
"""


def _mock_client(routes: dict[str, str], *, fail_all: bool = False) -> httpx.Client:
    """Build an httpx.Client backed by a MockTransport routing table."""

    def handler(request: httpx.Request) -> httpx.Response:
        if fail_all:
            raise httpx.ConnectError("offline", request=request)
        url = str(request.url)
        for key, body in routes.items():
            if key in url:
                if key == "pypi.org" and url.endswith("/json"):
                    return httpx.Response(200, text=body, request=request)
                return httpx.Response(200, text=body, request=request)
        return httpx.Response(404, text="not found", request=request)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _pypi_route() -> str:
    return json.dumps(PYPI_JSON)


# --- guide + changelog -> breaking_changes + citations ---------------------


def test_research_guide_and_changelog_extracts_breaking_changes_and_citations(
    tmp_path,
) -> None:
    client = _mock_client(
        {
            "pypi.org": _pypi_route(),
            "example.com/CHANGELOG": CHANGELOG,
            "example.com/docs": MIGRATION_GUIDE,
            "example.com/repo": "# repo readme",
        }
    )
    out = research(
        "example",
        "1.0.0",
        "2.0.0",
        Direction.UPGRADE,
        client=client,
        cache_dir=tmp_path,
        skip_mechanical=True,
    )
    assert isinstance(out, ReleaseResearchOutput)
    assert out.dep == "example"
    assert out.from_version == "1.0.0"
    assert out.to_version == "2.0.0"
    assert out.direction == Direction.UPGRADE
    # breaking changes extracted from guide + changelog
    assert len(out.breaking_changes) >= 1
    # every breaking change has a citation
    for bc in out.breaking_changes:
        assert bc.citation.url_or_path
        assert bc.citation.snippet
        assert bc.citation.accessed_at
        assert bc.citation.kind
        assert bc.id
        assert bc.summary
        assert bc.affected_versions
        assert bc.kind
    # citations collected
    assert len(out.citations) >= 1
    # known breaking changes present
    summaries = " ".join(bc.summary.lower() for bc in out.breaking_changes)
    assert "legacy_fn" in summaries or "removed" in summaries


def test_research_citations_structure(tmp_path) -> None:
    client = _mock_client(
        {"pypi.org": _pypi_route(), "example.com/CHANGELOG": CHANGELOG}
    )
    out = research(
        "example",
        "1.0.0",
        "2.0.0",
        Direction.UPGRADE,
        client=client,
        cache_dir=tmp_path,
        skip_mechanical=True,
    )
    c = out.citations[0]
    assert c.url_or_path
    assert c.kind
    assert c.version
    assert c.accessed_at
    assert c.snippet


# --- no-official-guide fallback --------------------------------------------


def test_research_no_official_guide_fallback(tmp_path) -> None:
    # PyPI has no docs/changelog URLs; only mechanical + changelog fallback
    pypi = {"info": {"name": "example", "project_urls": {}, "home_page": None}}
    client = _mock_client({"pypi.org": json.dumps(pypi)})
    out = research(
        "example",
        "1.0.0",
        "2.0.0",
        Direction.UPGRADE,
        client=client,
        cache_dir=tmp_path,
        skip_mechanical=True,
    )
    # no official guide -> flagged in gaps/warnings, still returns
    assert isinstance(out, ReleaseResearchOutput)
    text = " ".join(out.gaps + [w.message for w in out.warnings]).lower()
    assert "guide" in text or "no official" in text or "no citation" in text


def test_research_no_guide_still_returns_with_gaps(tmp_path) -> None:
    client = _mock_client({"pypi.org": json.dumps({"info": {"name": "example"}})})
    out = research(
        "example",
        "1.0.0",
        "2.0.0",
        Direction.UPGRADE,
        client=client,
        cache_dir=tmp_path,
        skip_mechanical=True,
    )
    assert out.gaps, "expected gaps when no sources found"
    assert out.breaking_changes == [] or len(out.breaking_changes) >= 0


# --- offline ---------------------------------------------------------------


def test_research_offline_flagged_not_raised(tmp_path) -> None:
    client = _mock_client({}, fail_all=True)
    out = research(
        "example",
        "1.0.0",
        "2.0.0",
        Direction.UPGRADE,
        client=client,
        cache_dir=tmp_path,
        skip_mechanical=True,
    )
    assert isinstance(out, ReleaseResearchOutput)
    text = " ".join(
        out.gaps + [w.message for w in out.warnings] + [w.kind for w in out.warnings]
    ).lower()
    assert (
        "offline" in text or "network" in text or "cached" in text or len(out.gaps) >= 1
    )
    assert out.gaps


def test_research_offline_direction_passthrough(tmp_path) -> None:
    client = _mock_client({}, fail_all=True)
    out = research(
        "example",
        "2.0.0",
        "1.0.0",
        Direction.DOWNGRADE,
        client=client,
        cache_dir=tmp_path,
        skip_mechanical=True,
    )
    assert out.direction == Direction.DOWNGRADE
    assert out.from_version == "2.0.0"
    assert out.to_version == "1.0.0"


# --- conflict w/ mechanical flagged ----------------------------------------


def test_research_conflict_with_mechanical_flagged(tmp_path, monkeypatch) -> None:
    """Docs claim X removed but mechanical diff shows X still present -> conflict."""
    client = _mock_client(
        {"pypi.org": _pypi_route(), "example.com/CHANGELOG": CHANGELOG}
    )
    # mechanical diff says NOTHING was removed (contradicts docs)
    from app.apidiff import APIDiff

    empty_mechanical = APIDiff(
        dep="example",
        from_version="1.0.0",
        to_version="2.0.0",
        added=[],
        removed=[],
        changed={},
        changed_defaults={},
        deprecated={},
    )
    monkeypatch.setattr(
        "app.research.researcher._mechanical_diff", lambda *a, **k: empty_mechanical
    )
    out = research(
        "example",
        "1.0.0",
        "2.0.0",
        Direction.UPGRADE,
        client=client,
        cache_dir=tmp_path,
    )
    text = " ".join(
        [w.kind for w in out.warnings] + [w.message for w in out.warnings] + out.gaps
    ).lower()
    assert "conflict" in text, (
        f"expected conflict flag, got warnings={out.warnings} gaps={out.gaps}"
    )


def test_research_mechanical_diff_merged(tmp_path, monkeypatch) -> None:
    """api_diff is populated from Task 9 mechanical diff (source=mechanical)."""
    client = _mock_client(
        {"pypi.org": _pypi_route(), "example.com/CHANGELOG": CHANGELOG}
    )
    from app.apidiff import APIDiff

    mechanical = APIDiff(
        dep="example",
        from_version="1.0.0",
        to_version="2.0.0",
        added=["new_fn"],
        removed=["legacy_fn"],
        changed={},
        changed_defaults={},
        deprecated={},
    )
    monkeypatch.setattr(
        "app.research.researcher._mechanical_diff", lambda *a, **k: mechanical
    )
    out = research(
        "example",
        "1.0.0",
        "2.0.0",
        Direction.UPGRADE,
        client=client,
        cache_dir=tmp_path,
    )
    assert out.api_diff.get("source") == "mechanical"
    assert "mechanical" in out.api_diff
    assert out.api_diff["mechanical"]["removed"] == ["legacy_fn"]


def test_research_offline_mechanical_flagged(tmp_path, monkeypatch) -> None:
    client = _mock_client(
        {"pypi.org": _pypi_route(), "example.com/CHANGELOG": CHANGELOG}
    )
    monkeypatch.setattr(
        "app.research.researcher._mechanical_diff", lambda *a, **k: None
    )
    out = research(
        "example",
        "1.0.0",
        "2.0.0",
        Direction.UPGRADE,
        client=client,
        cache_dir=tmp_path,
    )
    # mechanical unavailable -> flagged gap, not silent
    text = " ".join(
        out.gaps + [w.message for w in out.warnings] + [w.kind for w in out.warnings]
    ).lower()
    assert "mechanical" in text or "offline" in text or len(out.gaps) >= 1


# --- no LLM memory as evidence ---------------------------------------------


def test_research_every_breaking_change_has_citation(tmp_path, monkeypatch) -> None:
    client = _mock_client(
        {"pypi.org": _pypi_route(), "example.com/CHANGELOG": CHANGELOG}
    )
    from app.apidiff import APIDiff

    mechanical = APIDiff(
        dep="example",
        from_version="1.0.0",
        to_version="2.0.0",
        added=["new_fn"],
        removed=["legacy_fn"],
        changed={"compute": ("a", "b")},
        changed_defaults={},
        deprecated={},
    )
    monkeypatch.setattr(
        "app.research.researcher._mechanical_diff", lambda *a, **k: mechanical
    )
    out = research(
        "example",
        "1.0.0",
        "2.0.0",
        Direction.UPGRADE,
        client=client,
        cache_dir=tmp_path,
    )
    for bc in out.breaking_changes:
        assert bc.citation is not None
        assert bc.citation.url_or_path, f"breaking change without citation: {bc}"


def test_research_confidence_available() -> None:
    # Confidence enum importable from contracts (used to label findings)
    assert Confidence.HIGH
    assert Confidence.UNVERIFIED
