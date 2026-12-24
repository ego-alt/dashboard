"""HIBP k-anonymity password check + cli integration."""

import contextlib
import io
import urllib.error
from types import SimpleNamespace

import pytest

from app import cli, hibp

# ---------- direct module behavior ----------


def _mock_urlopen_returning(body: str):
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    return lambda *_args, **_kwargs: _Resp(body.encode("ascii"))


@pytest.mark.parametrize("body, count", [
    ("D66A63D4BF1747940578EC3D0103530E21D:42\n0000:1", 42),     # SHA-1 of "hunter2" without its first five
    ("FFFF:1\nEEEE:9", 0),
    ("garbage\nABC:not-a-number\n", 0),
])
def test_password_breach_count(monkeypatch, body, count):
    monkeypatch.setattr(hibp.urllib.request, "urlopen", _mock_urlopen_returning(body))
    assert hibp.password_breach_count("hunter2") == count


def test_password_breach_count_returns_zero_on_network_error(monkeypatch):
    def _boom(*_a, **_kw):
        raise urllib.error.URLError("no route to host")

    monkeypatch.setattr(hibp.urllib.request, "urlopen", _boom)
    # Fail-open: legitimate operators on a flaky network shouldn't be blocked.
    assert hibp.password_breach_count("hunter2") == 0


# ---------- cli integration ----------


def test_cli_create_admin_refuses_pwned_password(monkeypatch, capsys):
    monkeypatch.setattr("app.auth.password_breach_count", lambda *_a, **_kw: 100)
    monkeypatch.setattr(cli, "init_db", lambda: None)

    with pytest.raises(SystemExit) as exc:
        cli.main(["create-admin", "alice", "--password", "compromised-pw"])
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "100" in err
    assert "breach" in err.lower()


@pytest.mark.parametrize("breaches, flags", [(0, []), (100, ["--allow-pwned"])])
def test_cli_create_admin_accepts(monkeypatch, breaches, flags):
    monkeypatch.setattr("app.auth.password_breach_count", lambda *_a, **_kw: breaches)
    monkeypatch.setattr(cli, "init_db", lambda: None)
    monkeypatch.setattr(cli, "session_scope", contextlib.nullcontext)
    called = {}

    def add_user(_db, **kwargs):
        called.update(kwargs)
        return SimpleNamespace(id=1, is_admin=True)

    monkeypatch.setattr(cli, "_add_user", add_user)
    cli.main(["create-admin", "alice", "--password", "some-password", *flags])
    assert called["username"] == "alice" and called["password"] == "some-password"
