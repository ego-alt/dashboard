"""Settings, read once from the environment.

Two ways to run (see README):

- **stdio** (a desktop client launches the server): calls the apps through the
  public nginx with the user's personal access token. Needs ``HOMEHUB_URL`` and
  ``HOMEHUB_TOKEN``.
- **http** (the ``mcp`` container): calls the apps directly on the compose
  network as the authenticated user, and answers OAuth for remote clients.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


APPS = {
    "calendar": ("CALENDAR_URL", "http://calendar:5002"),
    "tapes": ("TAPES_URL", "http://music:5003"),
    "library": ("LIBRARY_URL", "http://library:5001"),
    "situation": ("SITUATION_URL", "http://situation:8000"),
    "web": ("SEARXNG_URL", "http://searxng:8080"),
}


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _url(name: str, default: str = "") -> str:
    return _env(name, default).rstrip("/")


@dataclass(frozen=True)
class Config:
    # --- stdio / external ---
    homehub_url: str = ""  # e.g. https://home.local
    homehub_token: str = ""  # a dashboard API token
    # Path to a CA bundle for a self-signed home cert; "0" disables checks (dev only).
    homehub_ca: str = ""
    # Where library_import_books and library_import_comics look for a bare file name (stdio mode only).
    downloads_dir: str = "~/Downloads"

    # --- http / internal ---
    public_url: str = ""  # how clients reach nginx, e.g. https://home.local
    dashboard_url: str = "http://dashboard:8000"
    app_urls: dict[str, str] = field(
        default_factory=lambda: {app: default for app, (_, default) in APPS.items()}
    )
    # Sent as X-Internal-Auth with X-Forwarded-User when set (apps may require it).
    internal_secret: str = ""
    db_path: str = "/data/mcp.db"
    host: str = "0.0.0.0"
    port: int = 8100

    # Calendar times are naive local times; tool descriptions name this zone.
    timezone: str = "Europe/London"

    @classmethod
    def from_env(cls) -> Config:
        return cls(
            homehub_url=_url("HOMEHUB_URL"),
            homehub_token=_env("HOMEHUB_TOKEN"),
            homehub_ca=_env("HOMEHUB_CA"),
            downloads_dir=_env("HOMEHUB_DOWNLOADS", cls.downloads_dir),
            public_url=_url("MCP_PUBLIC_URL"),
            dashboard_url=_url("DASHBOARD_URL", cls.dashboard_url),
            app_urls={app: _url(name, default) for app, (name, default) in APPS.items()},
            internal_secret=_env("INTERNAL_AUTH_SECRET"),
            db_path=_env("MCP_DB", cls.db_path),
            host=_env("MCP_HOST", cls.host),
            port=int(_env("MCP_PORT", str(cls.port))),
            timezone=_env("TZ") or cls.timezone,
        )
