"""TOTP 2FA: setup / enable / verify / disable, plus the two-step login flow."""

import json

import pyotp

from app.auth import SESSION_COOKIE
from app.models import LoginEvent, User, UserSession


def _login_first_factor(client, username="alice", password="hunter2-pass"):
    return client.post("/login", data={"username": username, "password": password})


def _current_code(secret: str) -> str:
    return pyotp.TOTP(secret).now()


def _user_row(TestSession, username: str = "alice") -> User:
    db = TestSession()
    try:
        return db.query(User).filter(User.username == username).one()
    finally:
        db.close()


# ---------- setup ----------


def test_totp_setup_requires_auth(client):
    assert client.post("/auth/totp/setup").status_code == 401


def test_totp_setup_returns_secret_and_qr(client, alice, TestSession):

    r = client.post("/auth/totp/setup")
    assert r.status_code == 200
    body = r.json()
    assert body["secret"]
    assert body["uri"].startswith("otpauth://totp/")
    assert body["qr_svg"].startswith("<?xml") or body["qr_svg"].startswith("<svg")
    # Renders inside the page: plain (not svg:-prefixed) elements, scalable.
    assert "<path" in body["qr_svg"] and "viewBox" in body["qr_svg"]
    assert "svg:rect" not in body["qr_svg"]

    # Secret is persisted; enabled flag is NOT — abandoned setup is harmless.
    user = _user_row(TestSession)
    assert user.totp_secret == body["secret"]
    assert user.totp_enabled is False


def test_totp_setup_rejected_when_already_enabled(client, alice, TestSession):
    client.post("/auth/totp/setup")
    secret = _user_row(TestSession).totp_secret
    client.post("/auth/totp/enable", data={"code": _current_code(secret)})

    r = client.post("/auth/totp/setup")
    assert r.status_code == 409


# ---------- enable ----------


def test_totp_enable_with_correct_code_returns_recovery_codes(
    client, alice, TestSession
):
    client.post("/auth/totp/setup")
    secret = _user_row(TestSession).totp_secret

    r = client.post("/auth/totp/enable", data={"code": _current_code(secret)})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert len(body["recovery_codes"]) == 10
    # Codes look like ``abcde-fghij`` (hex, 5+5).
    assert all("-" in c and len(c) == 11 for c in body["recovery_codes"])

    user = _user_row(TestSession)
    assert user.totp_enabled is True
    # Recovery codes are stored as a JSON list of argon2 hashes, not plaintext.
    stored = json.loads(user.totp_recovery_codes)
    assert len(stored) == 10
    assert all(h.startswith("$argon2id$") for h in stored)
    assert not any(c in user.totp_recovery_codes for c in body["recovery_codes"])


def test_totp_enable_with_wrong_code_fails(client, alice):
    client.post("/auth/totp/setup")

    r = client.post("/auth/totp/enable", data={"code": "000000"})
    assert r.status_code == 400


# ---------- login flow with 2FA ----------


def _enrolled_user(client, make_user, TestSession):
    return _enrol(client, make_user, TestSession)[0]


def _enrol(client, make_user, TestSession):
    """A signed-out user with 2FA on: their secret and recovery codes."""
    make_user(username="alice", password="hunter2-pass")
    _login_first_factor(client)
    client.post("/auth/totp/setup")
    secret = _user_row(TestSession).totp_secret
    codes = client.post("/auth/totp/enable", data={"code": _current_code(secret)}).json()["recovery_codes"]
    client.post("/logout")
    return secret, codes


def test_login_with_2fa_user_returns_needs_2fa(client, make_user, TestSession):
    _enrolled_user(client, make_user, TestSession)
    r = _login_first_factor(client)
    assert r.status_code == 200
    body = r.json()
    assert body == {"ok": True, "needs_2fa": True}
    # Cookie is set, but it's a pending session.
    assert SESSION_COOKIE in r.cookies


def test_pending_session_cannot_access_protected_routes(client, make_user, TestSession):
    _enrolled_user(client, make_user, TestSession)
    _login_first_factor(client)
    assert client.get("/me").status_code == 401
    assert client.get("/auth/verify").status_code == 401
    assert client.get("/containers").status_code == 401


def test_totp_verify_with_correct_code_promotes_session(
    client, make_user, TestSession
):
    secret = _enrolled_user(client, make_user, TestSession)
    _login_first_factor(client)

    r = client.post("/auth/totp/verify", data={"code": _current_code(secret)})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "username": "alice"}

    # Now /me works again.
    assert client.get("/me").status_code == 200

    # Session row was promoted, not replaced.
    db = TestSession()
    try:
        sess = db.query(UserSession).filter(UserSession.user_id != None).one()  # noqa: E711
        assert sess.mfa_pending is False
    finally:
        db.close()


def test_totp_verify_with_wrong_code_rejects_and_audits(
    client, make_user, TestSession
):
    _enrolled_user(client, make_user, TestSession)
    _login_first_factor(client)

    r = client.post("/auth/totp/verify", data={"code": "000000"})
    assert r.status_code == 401

    db = TestSession()
    try:
        bad = (
            db.query(LoginEvent)
            .filter(LoginEvent.reason == "bad-totp")
            .all()
        )
        assert len(bad) == 1
        assert bad[0].success is False
    finally:
        db.close()


def test_totp_verify_without_pending_session_is_401(client):
    """No pending cookie → can't even attempt /verify."""
    r = client.post("/auth/totp/verify", data={"code": "000000"})
    assert r.status_code == 401


def test_expired_pending_session_says_so(client, make_user, TestSession):
    """After 5 minutes the right code still fails, and the sign-in page needs
    to tell that apart from a wrong code to send you back to the password."""
    from datetime import datetime, timedelta, timezone

    secret = _enrolled_user(client, make_user, TestSession)
    _login_first_factor(client)
    db = TestSession()
    try:
        db.query(UserSession).one().expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()
    r = client.post("/auth/totp/verify", data={"code": _current_code(secret)})
    assert r.status_code == 401 and r.json()["detail"] == "no pending session"
    r = client.post("/auth/totp/verify", data={"code": "000000"})
    assert r.json()["detail"] == "no pending session"


def test_full_session_cannot_be_used_for_totp_verify(client, alice):
    """A user without 2FA enrolled still has a full session — /verify rejects it."""
    r = client.post("/auth/totp/verify", data={"code": "000000"})
    assert r.status_code == 401


# ---------- recovery codes ----------


def test_recovery_code_works_once(client, make_user, TestSession):
    _, codes = _enrol(client, make_user, TestSession)
    for status in (200, 401):
        _login_first_factor(client)
        assert client.post("/auth/totp/verify", data={"code": codes[0]}).status_code == status
        client.post("/logout")


# ---------- disable ----------


def test_totp_disable_with_correct_code_clears_state(client, make_user, TestSession):
    secret = _enrolled_user(client, make_user, TestSession)
    _login_first_factor(client)
    client.post("/auth/totp/verify", data={"code": _current_code(secret)})

    r = client.post("/auth/totp/disable", data={"code": _current_code(secret)})
    assert r.status_code == 200

    user = _user_row(TestSession)
    assert user.totp_enabled is False
    assert user.totp_secret is None
    assert user.totp_recovery_codes is None


def test_totp_disable_with_wrong_code_fails(client, make_user, TestSession):
    secret = _enrolled_user(client, make_user, TestSession)
    _login_first_factor(client)
    client.post("/auth/totp/verify", data={"code": _current_code(secret)})

    r = client.post("/auth/totp/disable", data={"code": "000000"})
    assert r.status_code == 400

    user = _user_row(TestSession)
    assert user.totp_enabled is True


# ---------- /me exposure ----------


def test_me_includes_totp_enabled_flag(client, alice, TestSession):
    r = client.get("/me")
    assert r.json()["totp_enabled"] is False

    client.post("/auth/totp/setup")
    secret = _user_row(TestSession).totp_secret
    client.post("/auth/totp/enable", data={"code": _current_code(secret)})

    # After enabling, must re-verify with 2FA next login — but /me still works
    # on the existing pre-2FA session (sessions issued before enrollment stay
    # valid; the gate is at /login).
    r = client.get("/me")
    assert r.json()["totp_enabled"] is True


# ---------- one state, one owner ----------


def test_only_app_totp_writes_the_columns():
    import pathlib
    import re

    writes = re.compile(r"\.(totp_secret|totp_enabled|totp_recovery_codes)\s*=[^=]")
    app_dir = pathlib.Path(__file__).resolve().parent.parent / "app"
    offenders = [
        f"{p.relative_to(app_dir)}:{n}"
        for p in app_dir.rglob("*.py")
        if p.name != "totp.py" or p.parent != app_dir
        for n, line in enumerate(p.read_text().splitlines(), 1)
        if writes.search(line)
    ]
    assert offenders == []


def test_enabled_without_a_secret_counts_as_off(client, make_user, TestSession):
    """It can't verify a code, so it mustn't ask for one and lock the account."""
    make_user(username="alice", password="hunter2-pass")
    db = TestSession()
    try:
        db.query(User).one().totp_enabled = True
        db.commit()
    finally:
        db.close()
    r = _login_first_factor(client)
    assert r.json() == {"ok": True, "username": "alice"}
    assert client.get("/me").json()["totp_enabled"] is False
