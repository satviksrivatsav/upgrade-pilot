"""Task 1: `app.observability` package skeleton + pinned `logfire` dependency."""

import importlib
import socket

import logfire


def test_import_observability_package() -> None:
    module = importlib.import_module("app.observability")
    assert module is not None


def test_import_logfire() -> None:
    assert hasattr(logfire, "configure")


def test_disabled_is_noop(monkeypatch) -> None:
    """Importing the package emits no telemetry and opens no network connection."""
    configure_calls: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(
        logfire,
        "configure",
        lambda *args, **kwargs: configure_calls.append((args, kwargs)),
    )

    def _no_network(*args, **kwargs):
        raise AssertionError("network connection attempted during import")

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)

    import app.observability

    importlib.reload(app.observability)

    assert configure_calls == []
