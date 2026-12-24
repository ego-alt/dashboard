from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, UtcDateTime


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    display_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(
        UtcDateTime, nullable=True
    )

    # TOTP 2FA. ``totp_secret`` may be set (from /auth/totp/setup) before
    # ``totp_enabled`` flips true; only the enabled flag gates the login flow.
    totp_secret: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    # JSON list of argon2id-hashed unused recovery codes; one-time use.
    totp_recovery_codes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserSession(Base):
    __tablename__ = "user_sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, index=True
    )
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # When True, the session has passed first-factor only and is restricted to
    # /auth/totp/verify until the second factor lands. See current_user_optional.
    mfa_pending: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    # Refreshed at most every few minutes (see lookup_session), for the
    # sessions list in Settings.
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(
        UtcDateTime, nullable=True
    )

    user: Mapped["User"] = relationship(back_populates="sessions")

    def is_expired(self) -> bool:
        return self.expires_at <= datetime.now(timezone.utc)


class ApiToken(Base):
    """A long-lived API token for programmatic auth (e.g. Capture, the phone app).

    Unlike sessions these don't expire; revoke by deleting the row. The raw
    token is shown once at creation and only its SHA-256 hash is stored, so a
    DB leak can't be replayed. ``prefix`` keeps the leading chars of the raw
    token for display, so the owner can tell tokens apart.
    """

    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    last_used_at: Mapped[Optional[datetime]] = mapped_column(
        UtcDateTime, nullable=True
    )

    user: Mapped["User"] = relationship()


class WebauthnCredential(Base):
    """A registered passkey / FIDO2 credential. One row per device per user.

    ``credential_id`` is the raw credential identifier (binary, unique across
    all users). ``public_key`` is the COSE-encoded public key. ``sign_count``
    increments per use and is verified on each assertion to detect cloning.
    """

    __tablename__ = "webauthn_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    credential_id: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True, index=True
    )
    public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    transports: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    last_used_at: Mapped[Optional[datetime]] = mapped_column(
        UtcDateTime, nullable=True
    )

    user: Mapped["User"] = relationship()


class LoginEvent(Base):
    """One row per attempted login. Successes and failures both recorded.

    Failures may have ``user_id=None`` (unknown username) and a non-null
    ``reason`` like ``bad-password`` or ``rate-limit``. Use for ad-hoc
    auditing and incident response — there is no automatic alerting on top.
    """

    __tablename__ = "login_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )


class UptimeHour(Base):
    """Minutes each container spent up / degraded / down in one UTC hour,
    counted by the sampler in ``app/uptime.py`` (one sample a minute). Minutes
    with no sample (the dashboard itself was down) count as nothing."""

    __tablename__ = "uptime_hours"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    hour: Mapped[datetime] = mapped_column(UtcDateTime, primary_key=True, index=True)
    up: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    degraded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    down: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Device(Base):
    """A device that reports itself (app/device_reporter.py): its key's hash
    and its latest report. The Pi isn't one: the dashboard reads it directly."""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )
    last_seen: Mapped[Optional[datetime]] = mapped_column(UtcDateTime, nullable=True)
    #: JSON: {"metrics": {...}, "services": [...], "models": [...]}
    report: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class ModelHour(Base):
    """What one model on one device was asked in one UTC hour."""

    __tablename__ = "model_hours"

    device_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(String(120), primary_key=True)
    hour: Mapped[datetime] = mapped_column(UtcDateTime, primary_key=True, index=True)
    calls: Mapped[int] = mapped_column(Integer, nullable=False)
    input: Mapped[int] = mapped_column(Integer, nullable=False)
    cached: Mapped[int] = mapped_column(Integer, nullable=False)
    output: Mapped[int] = mapped_column(Integer, nullable=False)


class AppHour(Base):
    """What one app asked of the home's models in one UTC hour, as it reported itself."""

    __tablename__ = "app_hours"

    app: Mapped[str] = mapped_column(String(60), primary_key=True)
    hour: Mapped[datetime] = mapped_column(UtcDateTime, primary_key=True, index=True)
    calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cached: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


#: Services are discovered from Docker container labels (``homehub.*``), not
#: persisted here — see ``app/services.py``. No Service ORM model by design.


class InstalledApp(Base):
    """The version of a phone app someone has installed, as the app last
    reported it when checking for updates (app/routes/phone_apps.py). A web page
    can't see what a phone has installed, so this is how Services knows to
    say Install, Update or Up to date."""

    __tablename__ = "installed_apps"
    __table_args__ = (UniqueConstraint("user_id", "app"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    app: Mapped[str] = mapped_column(String(40), nullable=False)
    version_code: Mapped[int] = mapped_column(Integer, nullable=False)
    version_name: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    seen_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )
