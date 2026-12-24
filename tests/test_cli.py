"""CLI helpers: create-admin / create-user."""

import pytest

from app.auth import verify_password
from app.cli import _add_user
from app.models import User


@pytest.mark.parametrize("is_admin", [False, True])
def test_add_user(TestSession, is_admin):
    with TestSession() as db:
        user = _add_user(db, username="bob", password="longpassword1", is_admin=is_admin)
        assert user.is_admin is is_admin
        assert verify_password("longpassword1", user.password_hash)
        assert db.query(User).filter_by(username="bob").one().id == user.id
