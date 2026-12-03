"""Task 22: secrets scrubbing + safe env."""

from __future__ import annotations

from app.secrets import safe_subprocess_env, scrub


def test_scrub_removes_api_keys_tokens_passwords():
    s = (
        "OPENAI_API_KEY=sk-abc123def456\n"
        "my token: hunter2secret\n"
        "Authorization: Bearer abc.def.ghi\n"
        "password=hunter2\n"
    )
    out = scrub(s)
    assert "sk-abc123def456" not in out
    assert "hunter2" not in out
    assert "Bearer abc.def.ghi" not in out
    assert "abc.def.ghi" not in out


def test_scrub_env_style_keys_key_token_secret():
    s = "AWS_SECRET_ACCESS_KEY=topsecret\nGITHUB_TOKEN=ghp_x\nMY_APP_KEY=k3y\nFOO=bar"
    out = scrub(s)
    assert "topsecret" not in out
    assert "ghp_x" not in out
    assert "k3y" not in out
    assert "FOO=bar" in out  # non-secret untouched


def test_scrub_dotenv_file_contents():
    s = "# comment\nSECRET_KEY=django-insecure-xxx\nDEBUG=true\nDB_PASSWORD=p4ss\n"
    out = scrub(s)
    assert "django-insecure-xxx" not in out
    assert "p4ss" not in out
    assert "DEBUG=true" in out


def test_scrub_connection_strings():
    cases = [
        "postgres://user:secretpw@db.host:5432/dbname",
        "postgresql://user:secretpw@db.host/db",
        "mysql://root:rootpw@localhost/db",
        "mongodb+srv://user:secretpw@cluster.example/db",
        "redis://:redispw@redis.host:6379/0",
        "amqp://guest:guest@rabbit.host:5672//",
    ]
    for c in cases:
        out = scrub(c)
        assert "secretpw" not in out and "rootpw" not in out and "redispw" not in out, c
        assert "guest" not in out.split("@")[-1] or out.count("guest") < c.count(
            "guest"
        ), c


def test_scrub_preserves_non_secrets():
    s = "hello world FOO=bar version 1.2.3 https://example.com/path"
    assert scrub(s) == s


def test_scrub_known_env_values_redacted(monkeypatch):
    monkeypatch.setenv("MY_CUSTOM_TOKEN", "supersecretvalue123")
    out = scrub("the token is supersecretvalue123 ok")
    assert "supersecretvalue123" not in out


def test_safe_subprocess_env_strips_secrets(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-xxx")
    monkeypatch.setenv("MY_TOKEN", "tkn")
    monkeypatch.setenv("APP_SECRET", "shh")
    monkeypatch.setenv("DB_PASSWORD", "pw")
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("HOME", "/home/x")
    env = safe_subprocess_env()
    assert env.get("PATH") == "/usr/bin"
    assert env.get("HOME") == "/home/x"
    assert "OPENAI_API_KEY" not in env
    assert "MY_TOKEN" not in env
    assert "APP_SECRET" not in env
    assert "DB_PASSWORD" not in env
    assert not any("tkn" in v for v in env.values())


def test_safe_subprocess_env_extra_and_scope(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "x")
    env = safe_subprocess_env({"FOO": "bar", "PATH": "/bin"})
    assert env["FOO"] == "bar"
    assert env["PATH"] == "/bin"
    assert "SECRET_KEY" not in env


def test_scrub_preserves_valid_json(tmp_path):
    import json as _json

    doc = _json.dumps(
        {
            "breaking_change": "removed X",
            "before_after": "password=hunter2 -> Y",
            "citation": {"snippet": "api_key=abc123", "kind": "changelog"},
            "password": "hunter2",
            "nested": {"token": "t", "ok": 1},
        }
    )
    out = scrub(doc)
    parsed = _json.loads(out)  # must remain valid JSON
    assert parsed["before_after"] != "password=hunter2 -> Y"
    assert "hunter2" not in out
    assert "abc123" not in out
    assert parsed["password"] == "***REDACTED***"
    assert parsed["nested"]["token"] == "***REDACTED***"
    assert parsed["nested"]["ok"] == 1
    assert parsed["citation"]["kind"] == "changelog"


def test_safe_subprocess_env_extra_cannot_readd_secret(monkeypatch):
    monkeypatch.setenv("X", "1")
    env = safe_subprocess_env({"OPENAI_API_KEY": "sk-x", "MY_SECRET": "s", "FOO": "ok"})
    assert "OPENAI_API_KEY" not in env
    assert "MY_SECRET" not in env
    assert env["FOO"] == "ok"


def test_pwd_not_treated_as_secret(monkeypatch):
    monkeypatch.setenv("PWD", "/home/user")
    monkeypatch.setenv("OLDPWD", "/home/old")
    env = safe_subprocess_env()
    assert env.get("PWD") == "/home/user"
    assert env.get("OLDPWD") == "/home/old"
    # `pwd=...` form still scrubbed only when it names a password, not current-dir
    out = scrub("OLDPWD=/home/old PWD=/home/user")
    assert "/home/old" in out


def test_connection_string_valued_env_not_passed_to_children(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://u:secretpw@h/db")
    monkeypatch.setenv("REDIS_URL", "redis://:pw@h:6379/0")
    env = safe_subprocess_env()
    assert not any("secretpw" in v for v in env.values())
    assert not any("redis://:pw@" in v for v in env.values())
