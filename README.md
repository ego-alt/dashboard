# Dashboard

The front door and control room of the home stack: one sign-in for Library, Calendar, Music and any app added from GitHub, and one place to see whether everything is up, has stayed up, was backed up last night, and is running the latest code.

![Services](images/dashboard-services-2026-10.png)

![Monitor](images/dashboard-monitor-2026-10.png)

![Deploy](images/dashboard-deploy-2026-10.png)

![On a phone: services, monitor, logs and settings](images/dashboard-phone-2026-10.png)

## Features

- **Services**: a tile per app with its state (up, starting, degraded, down) and a 30-day uptime strip, plus one status line saying whether anything needs you. Tiles open the app in a new tab; admins can start a down service or read its logs from the tile.
- **Monitor** (admins), in three tabs:
  - **Devices**: a row per device with its CPU, memory and disk, opening to its services. The Pi's are its containers, with uptime, restarts, a 24-hour strip, Start, Stop, Restart and a logs pane. Other devices report themselves and are view only; see [Devices](#devices).
  - **Models**: the calls and tokens the home's own models took, by day and by app, and what Claude would have charged for them.
  - **Backups**: the last backup.
- **Deploy** (admins): each app's running commit beside the latest on GitHub with its CI result, and its deploy log; **Deploy now** and **Remove** on every row (the stack's own apps can't be removed). **Add an app** lists your GitHub repos, checks that one has what the stack needs, and deploys it at `/<repo>/` behind the sign-in, in any language or framework; see [`docs/APPS.md`](docs/APPS.md).
- **Phone apps**: Android apps from your repos under Services, with Install, Update or Up to date. Their CI publishes signed builds, the dashboard keeps the APKs, and the apps offer their own updates; see [`docs/APPS.md`](docs/APPS.md#phone-apps).
- **Uptime history**: a sampler records each container once a minute (Docker's state plus its healthcheck) into hourly rows kept for 90 days.
- **One sign-in**: passwords (breach-checked), TOTP 2FA with recovery codes, passkeys, and API tokens for native apps. nginx asks the dashboard who you are before serving any app.
- **Your account**: change your password, see where you're signed in and sign other devices out, review recent sign-ins.
- **Users** (admins): add people, set passwords (which signs them out everywhere), change roles with Undo, reset 2FA.
- **Web search**: [SearXNG](https://docs.searxng.org) for the assistants, at `/searxng/search` once signed in ([`searxng/settings.yml`](searxng/settings.yml)).
- **AI assistants**: an MCP server in [`mcp/`](mcp/) lets any MCP client use the apps as the signed-in user.

## Run it

The whole stack, with nginx in front:

```sh
scripts/dev-certs.sh                                   # one-time TLS for home.local + localhost
docker compose up -d --build
docker compose exec dashboard python -m app.cli create-admin <username>
open https://localhost
```

Just the dashboard, for development:

```sh
uv sync
uv run python -m app.cli create-admin <username>
cd frontend && npm install && npm run dev              # API on :8000, UI on :5173
```

Tests: `uv run pytest`. Lint: `uvx ruff check .` and `npm run lint` in `frontend/`.

## Home stack

- **New apps**: push a repo with a `Dockerfile`, a `homestack.toml` and CI, then add it in the **Deploy** tab; the Pi clones, builds and routes it. See [`docs/APPS.md`](docs/APPS.md).
- **Services are discovered, not registered.** A container with `homehub.enable=true` and `homehub.route` labels (plus optional `name`, `icon`, `description`) becomes a tile; see the `labels:` blocks in `docker-compose.yml`.
- **Data**: the dashboard's database is `./data/dashboard.db`. The container runs as uid 10001, so after using the CLI on the host run `sudo chown -R 10001:10001 data/`.
- **Users**: apps create a user's account on their first visit. To create them up front, run `uv run python scripts/sync_household_users.py` after adding someone.
- **Docker access**: set `DOCKER_GID` to the GID of `/var/run/docker.sock` (Pi/Debian: usually 999).
- **Deploys**: commits to `master` that pass CI deploy to the Pi on their own; see [`docs/APPS.md`](docs/APPS.md#how-deploys-work).
- **Away from home**: the Pi is on Tailscale, so any device on the tailnet reaches the stack at the Pi's Tailscale IP or MagicDNS name. Every address gets the self-signed `home.local` certificate, so browsers warn unless the device trusts it.
- **Backups**: a nightly restic backup of every app to Google Cloud Storage; the Monitor shows its last run. Setup and restores: [`docs/BACKUPS.md`](docs/BACKUPS.md).

## Devices

The dashboard never connects to another device. Each one runs [`app/device_reporter.py`](app/device_reporter.py) (one file, no dependencies, macOS or Linux), which posts a report every minute with a key that can do nothing else. A device that stops reporting shows as offline after three minutes.

- **Add one**: Monitor → Devices → **Add a device** gives its key and the command to run. `--service name=url` watches a service, `--splash <folder>` counts a Splash server's calls from its log, whichever app made them.
- **Update one**: run the same command again with the same key, or copy the new file over `~/.config/home-reporter/reporter.py` and restart it. Its log is beside it on macOS, and in the journal on Linux.
- **By app**: the totals come from the model server's log, which doesn't say who called. Apps report their own calls to `/models/calls`: those using `llm-caller` do it by themselves, others post it after each answer.
- **Prices** for the comparison with Claude are in [`app/routes/model_usage.py`](app/routes/model_usage.py), with the date they were read.

## Settings

Copy [`.env.example`](.env.example) to `.env`; it also holds the other apps' settings.

| Variable | Does |
|---|---|
| `DATABASE_URL` | SQLite path (default `./data/dashboard.db`) or a Postgres URL |
| `SESSION_COOKIE_SECURE` | `1` once TLS is in front |
| `PROTECTED_CONTAINERS` | Containers the dashboard won't stop (default `dashboard,home-nginx`) |
| `DOCKER_GID` | GID of the Docker socket |
| `LOGIN_RATE_LIMIT` | Sign-in attempts per IP (default `5/minute`) |
| `BACKUP_STATUS_FILE`, `BACKUP_STALE_AFTER_HOURS` | Where the backup script writes its status, and when a backup counts as stale (default 36 h) |
| `UPTIME_SAMPLER` | `0` turns uptime sampling off |
| `WEBAUTHN_RP_ID`, `WEBAUTHN_ORIGIN` | Passkey domain and origin |

## Commands

```sh
uv run python -m app.cli create-admin <user> [--display-name "Name"]
uv run python -m app.cli create-user <user> [--admin]
uv run python -m app.cli passwd <user>
uv run python -m app.cli list-users
uv run python -m app.cli purge-sessions
```

Inside compose: `docker compose exec dashboard python -m app.cli <command>`.

## More

- [`docs/APPS.md`](docs/APPS.md): how an app joins the stack, what the stack and the app owe each other, and how the Pi deploys it.
- [`docs/API.md`](docs/API.md): every endpoint, and how API tokens work.
- [`docs/BACKUPS.md`](docs/BACKUPS.md): backups and restores.
- [`docs/design.md`](docs/design.md): the design principles and stylesheet rules every app follows, and each app's theme.
- [`mcp/README.md`](mcp/README.md): the MCP server.
- [`docs/roadmap.md`](docs/roadmap.md): what's left to do, for the dashboard, the stack and the MCP server.
