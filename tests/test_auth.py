"""Auth surface: login lifecycle, session expiry, authorization gates."""

from datetime import datetime, timedelta, timezone

import pytest

from app.auth import SESSION_COOKIE, SESSION_TTL, purge_expired_sessions
from app.main import limiter
from app.models import LoginEvent, UserSession

# ---------- public endpoints ----------


def test_ping_is_public(client):
    r = client.get("/ping")
    assert r.status_code == 200
    assert r.json() == {"message": "pong"}


# ---------- unauthenticated rejection ----------


@pytest.mark.parametrize("path", ["/me", "/auth/verify", "/containers", "/stats/system"])
def test_signed_out_requests_are_refused(client, path):
    assert client.get(path).status_code == 401


# ---------- authenticated state ----------


def test_signed_in_until_you_sign_out(client, alice):
    me = client.get("/me").json()
    assert me["username"] == "alice" and me["is_admin"] is False
    verified = client.get("/auth/verify")
    assert verified.status_code == 200 and verified.headers.get("x-user") == "alice"
    assert client.post("/logout").status_code == 200
    assert client.get("/me").status_code == 401


def test_expired_session_is_rejected(client, alice, TestSession):
    db = TestSession()
    try:
        sess = db.query(UserSession).one()
        sess.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()
    assert client.get("/me").status_code == 401
    assert client.get("/auth/verify").status_code == 401


# ---------- authorization ----------


def test_non_admin_cannot_start_container(client, alice):
    assert client.post("/containers/abc/start").status_code == 403


def test_non_admins_see_no_containers_logs_or_stats(client, alice):
    """They get the app tiles (/services, /uptime); the machinery is for admins."""
    for path in ("/containers", "/containers/abc/logs", "/stats/system", "/stats/containers/abc"):
        assert client.get(path).status_code == 403, path


# ---------- cookie attributes ----------


def test_login_cookie_has_secure_attributes(client, make_user):
    make_user(username="alice", password="hunter2-pass")
    r = client.post("/login", data={"username": "alice", "password": "hunter2-pass"})
    set_cookie = r.headers.get("set-cookie", "")
    assert "HttpOnly" in set_cookie
    assert "SameSite=strict" in set_cookie
    assert "Path=/" in set_cookie
    assert SESSION_COOKIE in set_cookie


def test_logout_clears_cookie_with_path(client, alice):
    r = client.post("/logout")
    set_cookie = r.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE}=" in set_cookie
    assert "Max-Age=0" in set_cookie or 'expires=Thu, 01 Jan 1970' in set_cookie.lower()


@pytest.mark.parametrize("env, proto, secure", [
    ("1", None, True),
    (None, "https", True),      # nginx passes on that the page came over HTTPS
    (None, None, False),        # over plain http the browser would never send it back
])
def test_when_the_session_cookie_is_secure(client, make_user, monkeypatch, env, proto, secure):
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)
    if env:
        monkeypatch.setenv("SESSION_COOKIE_SECURE", env)
    make_user(username="alice", password="hunter2-pass")
    r = client.post("/login", data={"username": "alice", "password": "hunter2-pass"},
                    headers={"X-Forwarded-Proto": proto} if proto else {})
    assert ("Secure" in r.headers["set-cookie"]) is secure


# ---------- session sweeping ----------


def test_purge_expired_sessions_deletes_and_returns_count(client, make_user, TestSession):
    make_user(username="alice", password="hunter2-pass")
    make_user(username="bob", password="hunter2-pass")
    client.post("/login", data={"username": "alice", "password": "hunter2-pass"})
    client.post("/login", data={"username": "bob", "password": "hunter2-pass"})
    db = TestSession()
    try:
        sessions = db.query(UserSession).all()
        assert len(sessions) == 2
        # Expire one of them.
        sessions[0].expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
        n = purge_expired_sessions(db)
        assert n == 1
        assert db.query(UserSession).count() == 1
        n_again = purge_expired_sessions(db)
        assert n_again == 0
    finally:
        db.close()


# ---------- audit log ----------


@pytest.mark.parametrize("username, password, status, reason", [
    ("alice", "hunter2-pass", 200, None),
    ("alice", "wrong", 401, "bad-password"),
    ("ghost", "x", 401, "unknown-user"),
])
def test_every_login_is_recorded(client, make_user, TestSession, username, password, status, reason):
    user = make_user(username="alice", password="hunter2-pass")
    r = client.post("/login", data={"username": username, "password": password})
    assert r.status_code == status and (SESSION_COOKIE in r.cookies) is (status == 200)
    if status == 200:
        assert r.json() == {"ok": True, "username": "alice"}
    with TestSession() as db:
        event = db.query(LoginEvent).one()
        assert (event.username, event.success, event.reason) == (username, status == 200, reason)
        assert event.user_id == (user.id if username == "alice" else None)


# ---------- sliding session expiry ----------


def test_session_slides_when_past_half_life(client, alice, TestSession):
    """A session more than half-expired gets extended on the next authenticated
    request — active users don't get logged out mid-use."""

    db = TestSession()
    try:
        sess = db.query(UserSession).one()
        # Move expiry to ~1/4 of TTL away — well past the half-life threshold.
        sess.expires_at = datetime.now(timezone.utc) + (SESSION_TTL / 4)
        old_expiry = sess.expires_at
        db.commit()
    finally:
        db.close()

    r = client.get("/me")
    assert r.status_code == 200

    db = TestSession()
    try:
        sess = db.query(UserSession).one()
        new_expiry = sess.expires_at
        assert new_expiry > old_expiry
    finally:
        db.close()


def test_session_does_not_slide_when_fresh(client, alice, TestSession):
    """A brand-new session isn't re-extended on every request — bounded writes."""

    db = TestSession()
    try:
        original_expiry = db.query(UserSession).one().expires_at
    finally:
        db.close()

    client.get("/me")

    db = TestSession()
    try:
        assert db.query(UserSession).one().expires_at == original_expiry
    finally:
        db.close()


# ---------- origin check (CSRF surface) ----------


def test_post_with_mismatched_origin_is_rejected(client, alice):
    r = client.post("/logout", headers={"Origin": "https://attacker.example"})
    assert r.status_code == 403


def test_post_with_matching_origin_is_accepted(client, alice):
    r = client.post("/logout", headers={"Origin": "http://testserver"})
    assert r.status_code == 200


def test_get_with_mismatched_origin_is_not_rejected(client, alice):
    """The origin check only applies to state-changing methods."""
    r = client.get("/me", headers={"Origin": "https://anywhere.example"})
    assert r.status_code == 200


# ---------- rate limiting ----------


def test_login_rate_limit_triggers_after_burst(client, make_user, monkeypatch):
    """Sixth /login from the same IP within the window should be 429."""
    # The default is "5/minute"; tighten to make the test fast.
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()
    make_user(username="alice", password="hunter2-pass")
    statuses = []
    for _ in range(6):
        r = client.post("/login", data={"username": "alice", "password": "wrong"})
        statuses.append(r.status_code)
    assert statuses[:5] == [401] * 5
    assert statuses[5] == 429
