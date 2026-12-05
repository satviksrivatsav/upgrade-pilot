"""Task 2: configure-once, scrubbing, logging handler, offline no-op."""

import logging
import socket

import logfire

from app.config import Settings
from app.observability import scrub, setup
from app.observability.settings import ObservabilitySettings


def test_observability_settings_from_settings_defaults(monkeypatch) -> None:
    # hermetic: ignore any ambient LOGFIRE_* / observability env
    for name in (
        "LOGFIRE_ENABLED",
        "UPGRADE_PILOT_OBSERVABILITY_ENABLED",
        "LOGFIRE_SEND_TO_LOGFIRE",
        "LOGFIRE_ENVIRONMENT",
        "LOGFIRE_SERVICE_NAME",
        "LOGFIRE_SERVICE_VERSION",
        "LOGFIRE_CONSOLE",
        "UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS",
    ):
        monkeypatch.delenv(name, raising=False)
    obs = ObservabilitySettings.from_settings(Settings())
    assert obs.enabled is True
    assert obs.send_to_logfire == "if-token-present"
    assert obs.service_name == "upgrade-pilot"
    assert obs.console is False
    assert obs.capture_payloads is False


def test_additive_settings_fields_exist() -> None:
    settings = Settings(
        logfire_enabled=False,
        logfire_environment="test",
        logfire_service_name="svc",
        logfire_service_version="1.2.3",
        logfire_send_to_logfire=False,
        logfire_console=True,
        llm_capture_payloads=True,
    )
    obs = ObservabilitySettings.from_settings(settings)
    assert obs.enabled is False
    assert obs.environment == "test"
    assert obs.service_name == "svc"
    assert obs.service_version == "1.2.3"
    assert obs.send_to_logfire is False
    assert obs.console is True
    assert obs.capture_payloads is True


def test_no_logfire_token_in_settings() -> None:
    assert not any("token" in f.lower() for f in Settings.__dataclass_fields__)
    assert "logfire_token" not in Settings.__dataclass_fields__


def test_disabled_observability_is_noop(monkeypatch) -> None:
    monkeypatch.setattr(setup, "_configured", False)
    calls: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(logfire, "configure", lambda *a, **k: calls.append((a, k)))
    setup.configure_observability(Settings(logfire_enabled=False))
    assert calls == []


def test_send_to_logfire_false(capfire, monkeypatch) -> None:
    monkeypatch.setattr(setup, "_configured", False)
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)
    settings = Settings(
        logfire_enabled=True, logfire_send_to_logfire=False, logfire_console=False
    )
    setup.configure_observability(settings, force=True)
    with logfire.span("probe"):
        pass
    logfire.force_flush()
    assert logfire.DEFAULT_LOGFIRE_INSTANCE.config.send_to_logfire is False
    # capfire fixture present; nothing sent to logfire
    assert capfire is not None


def test_no_token_is_offline_noop(monkeypatch) -> None:
    monkeypatch.setattr(setup, "_configured", False)
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)

    def _no_network(*args, **kwargs):
        raise AssertionError("network attempted without token")

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)
    settings = Settings(
        logfire_enabled=True, logfire_send_to_logfire="if-token-present"
    )
    assert ObservabilitySettings.from_settings(settings).send_to_logfire == (
        "if-token-present"
    )
    setup.configure_observability(settings, force=True)  # no token; no network


def test_configure_observability_idempotent(monkeypatch) -> None:
    monkeypatch.setattr(setup, "_configured", False)
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)
    settings = Settings(logfire_enabled=True, logfire_send_to_logfire=False)
    root = logging.getLogger()
    # start clean: remove any handler installed by other tests
    for h in list(root.handlers):
        if isinstance(h, logfire.LogfireLoggingHandler):
            root.removeHandler(h)
    setup.configure_observability(settings)
    once = sum(isinstance(h, logfire.LogfireLoggingHandler) for h in root.handlers)
    setup.configure_observability(settings)
    twice = sum(isinstance(h, logfire.LogfireLoggingHandler) for h in root.handlers)
    assert once == 1
    assert twice == 1  # no duplicate handlers on second call


def test_logfire_logging_handler_installed(monkeypatch) -> None:
    monkeypatch.setattr(setup, "_configured", False)
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)
    setup.configure_observability(
        Settings(logfire_enabled=True, logfire_send_to_logfire=False)
    )
    root = logging.getLogger()
    assert any(isinstance(h, logfire.LogfireLoggingHandler) for h in root.handlers)


def test_instrumentation_failure_is_logged_not_raised(monkeypatch, caplog) -> None:
    monkeypatch.setattr(setup, "_configured", False)

    def _boom(*args, **kwargs):
        raise RuntimeError("logfire exploded with secret sk-abcdef1234567890")

    monkeypatch.setattr(logfire, "configure", _boom)
    with caplog.at_level(logging.ERROR):
        setup.configure_observability(Settings(logfire_enabled=True))  # no raise
    assert any("observability" in r.getMessage().lower() for r in caplog.records)
    # scrubbed: no secret in logged message
    assert all("sk-abcdef1234567890" not in r.getMessage() for r in caplog.records)


def test_token_not_stored_in_settings_or_app_state(monkeypatch) -> None:
    secret = "lf-token-supersecret-12345"
    monkeypatch.setenv("LOGFIRE_TOKEN", secret)
    monkeypatch.setattr(setup, "_configured", False)
    from app.main import create_app

    app = create_app(
        settings=Settings(logfire_enabled=True, logfire_send_to_logfire=False)
    )
    assert secret not in repr(app.state.__dict__)
    settings_obj = app.state.settings
    assert secret not in repr(settings_obj)
    assert not any("token" in f.lower() for f in Settings.__dataclass_fields__)
    # token read from env inside observability, not persisted on app.state
    assert not hasattr(app.state, "logfire_token")


def test_force_flush_and_shutdown_guarded(monkeypatch) -> None:
    def _boom(*args, **kwargs):
        raise RuntimeError("flush exploded")

    monkeypatch.setattr(logfire, "force_flush", _boom)
    monkeypatch.setattr(logfire, "shutdown", _boom)
    setup.force_flush()  # no raise
    setup.shutdown()  # no raise


def test_scrub_helpers_reexported() -> None:
    assert callable(scrub.scrubbing_options)
    assert callable(scrub.scrub_attributes)
