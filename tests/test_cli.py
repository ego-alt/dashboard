"""CLI helpers: create-admin / create-user."""

import pytest

from app.auth import verify_password
from app import cli
from app.auth import _hash_api_token
from app.cli import _add_user
from app.models import Device, User


@pytest.mark.parametrize("is_admin", [False, True])
def test_add_user(TestSession, is_admin):
    with TestSession() as db:
        user = _add_user(db, username="bob", password="longpassword1", is_admin=is_admin)
        assert user.is_admin is is_admin
        assert verify_password("longpassword1", user.password_hash)
        assert db.query(User).filter_by(username="bob").one().id == user.id


def test_add_device_prints_only_its_key(TestSession, monkeypatch, capsys):
    monkeypatch.setattr(cli, "init_db", lambda: None)
    monkeypatch.setattr(cli, "session_scope", TestSession)
    cli.main(["add-device", "Mac mini"])
    key = capsys.readouterr().out.strip()
    assert TestSession().query(Device).one().key_hash == _hash_api_token(key)
    with pytest.raises(SystemExit):
        cli.main(["add-device", "Mac mini"])
