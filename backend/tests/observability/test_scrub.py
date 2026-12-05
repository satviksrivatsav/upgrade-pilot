"""Task 2: `app.observability.scrub` + Logfire `ScrubbingOptions`."""

import re

import logfire

from app.observability.scrub import (
    SECRET_PATTERNS,
    scrub_attributes,
    scrub_text,
    scrubbing_options,
)

REQUIRED_NAME_PATTERNS = [
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "LOGFIRE_TOKEN",
    "MY_TOKEN",
    "AWS_SECRET",
    "FOO_SECRET",
    "SOME_KEY",
    "api_key",
    "x-api-key",
    "x-llm-api-key",
    "authorization",
    "password",
]
REQUIRED_VALUE_PATTERNS = [
    ".env",
    "postgres://user:password@localhost/db",
    "postgresql+asyncpg://u:p@h:5432/db",
    "mysql://u:p@h/db",
    "mongodb+srv://u:p@h/db",
    "redis://:pass@h:6379",
    "sqlite+aiosqlite:///./upgrade-pilot.db",
    "amqp://u:p@h/vhost",
]


def test_scrubbing_options_returns_logfire_type() -> None:
    options = scrubbing_options()
    assert isinstance(options, logfire.ScrubbingOptions)
    assert options.extra_patterns
    assert len(SECRET_PATTERNS) > 0


def test_scrubbing_options_redact_secret_shapes() -> None:
    options = scrubbing_options()
    patterns = list(options.extra_patterns or [])
    combined = re.compile("|".join(patterns), re.IGNORECASE)
    for probe in REQUIRED_NAME_PATTERNS + REQUIRED_VALUE_PATTERNS:
        assert combined.search(probe), f"pattern not covered: {probe}"


def test_scrub_text_removes_secret_shapes() -> None:
    secrets = [
        "sk-abcdef1234567890SECRET",
        "password=hunter2",
        "postgres://u:p@h/db",
    ]
    for s in secrets:
        assert s not in scrub_text(f"value {s} end")


def test_scrub_attributes_redacts_sensitive_keys_and_values() -> None:
    attrs = {
        "authorization": "Bearer abcdef123456",
        "x-api-key": "sk-secretkey123456789",
        "x-llm-api-key": "sk-llmkey123456789",
        "api_key": "sk-key123456789",
        "password": "hunter2",
        "MY_TOKEN": "tok123456",
        "OPENAI_API_KEY": "sk-openai123456789",
        "ok": "hello",
        "nested": {"api_key": "sk-nested123456789", "safe": "fine"},
        "list": ["sk-listkey123456789", "plain"],
        "n": 3,
    }
    out = scrub_attributes(attrs)
    assert out["authorization"] != attrs["authorization"]
    assert out["x-api-key"] != attrs["x-api-key"]
    assert out["x-llm-api-key"] != attrs["x-llm-api-key"]
    assert out["api_key"] != attrs["api_key"]
    assert out["password"] != attrs["password"]
    assert out["MY_TOKEN"] != attrs["MY_TOKEN"]
    assert out["OPENAI_API_KEY"] != attrs["OPENAI_API_KEY"]
    assert out["ok"] == "hello"
    assert out["n"] == 3
    assert out["nested"]["api_key"] != attrs["nested"]["api_key"]  # type: ignore[index]
    assert out["nested"]["safe"] == "fine"  # type: ignore[index]
    assert "sk-listkey123456789" not in repr(out["list"])
    # input not mutated
    assert attrs["api_key"] == "sk-key123456789"
