# Dashboard

The front door and control room of the home stack: one sign-in for Library, Calendar, Music and any app added from GitHub, and one place to see whether everything is up, has stayed up, was backed up last night, and is running the latest code.

![Services](images/dashboard-services-2026-10.png)

![Monitor](images/dashboard-monitor-2026-10.png)

![Deploy](images/dashboard-deploy-2026-10.png)

![On a phone: services, monitor, logs and settings](images/dashboard-phone-2026-10.png)

## Features

- **Services**: a tile per app with its state (up, starting, degraded, down) and a 30-day uptime strip, plus one status line saying whether anything needs you. Tiles open the app in a new tab; admins can start a down service or read its logs from the tile.
- **Monitor** (admins), in three tabs:
  - **Devices**: a row per device with its CPU, memory and disk, opening to its services. The Pi's are its containers, with uptime, restarts, a 24-hour strip, Restart and a logs pane; apps also stop and start. Your apps come first, then the stack's own parts, a shade lighter. Other devices report themselves, with Logs and Restart for their apps; see [Devices](#devices).
  - **Models**: the calls and tokens the home's own models took, by day and by app, and what Claude would have charged for them.
  - **Backups**: the last backup.
- **Deploy** (admins): each app's running commit beside the latest on GitHub with its CI result, and its deploy log; apps first, then the stack itself, a shade lighter. **Deploy now** ships the latest commit, and **Remove** takes any app off, keeping its data. **Add an app** lists your GitHub repos, checks that one has what the stack needs (and the Pi the shared folders it needs), and deploys it at `/<repo>/` behind the sign-in, in any language or framework; see [`docs/APPS.md`](docs/APPS.md).
- **Phone apps**: Android apps from your repos under Services, with Install, Update or Up to date. Their CI publishes signed builds, the dashboard keeps the APKs, and the apps offer their own updates. Added under Deploy, removed (by an admin) from the app's own panel; see [`docs/APPS.md`](docs/APPS.md#phone-apps).
- **Uptime history**: a sampler records each container once a minute (Docker's state plus its healthcheck) into hourly rows kept for 90 days.
- **One sign-in**: passwords (breach-checked), TOTP 2FA with recovery codes, and API tokens for native apps. nginx asks the dashboard who you are before serving any app.
- **Your account**: change your password, see where you're signed in and sign other devices out, review recent sign-ins.
- **Users** (admins): add people, set passwords (which signs them out everywhere), change roles with Undo, reset 2FA.
- **Web search**: [SearXNG](https://docs.searxng.org) for the assistants, at `/searxng/search` once signed in ([`searxng/settings.yml`](searxng/settings.yml)).
- **AI assistants**: an MCP server in [`mcp/`](mcp/) lets any MCP client use the apps as the signed-in user.

## Run it

The whole stack, with nginx in front:

```sh
scripts/dev-certs.sh                                   # one-time TLS for home.local + localhost
docker compose up -d --build
docker compose exec dashboard dashboard create-admin <username>
open https://localhost
```

Just the dashboard, for development:

```sh
cargo run -- create-admin <username>
cd frontend && npm install && npm run dev              # the server on :8000, the pages on :5173
```

If something else has port 8000, set `PORT` and `DASHBOARD_API_TARGET=http://localhost:<port>`.

| | Tests | Lint |
|---|---|---|
| The server (`src/`) | `cargo test` | `cargo clippy --all-targets` |
| The pages (`frontend/`) | | `npm run lint` |
| What runs on the Pi and the devices (`scripts/`, `device/`) | `uvx pytest tests` | `uvx ruff check device scripts tests` |

## How it's built

One Rust program with SQLite inside it serves the endpoints and the built pages (Preact), in a container that holds nothing else.

- `src/server.rs` puts it together, `src/routes/` has a module for each area, and `src/auth.rs` decides who's asking: a handler says who it's for by what it takes (`SignedIn`, `Admin`, `Device`…).
- It asks Docker over its socket: one call a minute covers every container's uptime.
- `src/tests.rs` meets the server as a browser does, with stand-ins for Docker and GitHub.
- The Pi's deploy script reads some of the same files in Python. Where both decide something (whether CI passed, what a manifest may say), `tests/*.json` holds them to one answer.

## Home stack

- **New apps**: push a repo with a `Dockerfile`, a `homestack.toml` and CI, then add it in the **Deploy** tab; the Pi clones, builds and routes it. See [`docs/APPS.md`](docs/APPS.md).
- **Services are discovered, not registered.** A container with `homehub.enable=true` and `homehub.route` labels (plus optional `name`, `icon`, `description`) becomes a tile; see the `labels:` blocks in `docker-compose.yml`.
- **Data**: the dashboard's database is `./data/dashboard.db`. The container runs as uid 10001, so after using the CLI on the host run `sudo chown -R 10001:10001 data/`.
- **Users**: apps create a user's account on their first visit.
- **Docker access**: set `DOCKER_GID` to the GID of `/var/run/docker.sock` (Pi/Debian: usually 999).
- **Deploys**: commits to `master` that pass CI deploy to the Pi on their own; see [`docs/APPS.md`](docs/APPS.md#how-deploys-work).
- **Away from home**: the Pi is on Tailscale, so any device on the tailnet reaches the stack at the Pi's Tailscale IP or MagicDNS name. Every address gets the self-signed `home.local` certificate, so browsers warn unless the device trusts it.
- **Backups**: a nightly restic backup of every app to Google Cloud Storage; the Monitor shows its last run. Setup and restores: [`docs/BACKUPS.md`](docs/BACKUPS.md).

## Devices

The dashboard never connects to another device; a device asks it for work. Each one runs [`device/reporter.py`](device/reporter.py) (one file, no dependencies, macOS or Linux), which posts a report every minute with a key that's good for that, its own jobs and its apps' backups. A device that stops reporting shows as offline after three minutes.

- **Add one**: Monitor → Devices → **Add a device** gives its key and the command to run. `--app <folder>` adds an app by its `homestack.toml`, with Logs, Restart, Deploy and backup ([`docs/APPS.md`](docs/APPS.md#apps-on-a-mac)); `--service name=url` only watches an address; `--splash <folder>` counts a Splash server's calls from its log, whichever app made them.
- **Update one**: run the same command again with the same key, or copy the new file over `~/.config/home-reporter/reporter.py` and restart it. Its log is beside it on macOS, and in the journal on Linux.
- **By app**: the totals come from the model server's log, which doesn't say who called. Apps report their own calls to `/models/calls`: those using `llm-caller` do it by themselves, others post it after each answer.
- **Prices** for the comparison with Claude are in [`src/routes/models.rs`](src/routes/models.rs), with the date they were read.

## Settings

Copy [`.env.example`](.env.example) to `.env`; it also holds the other apps' settings.

| Variable | Does |
|---|---|
| `DOCKER_GID` | GID of the Docker socket |
| `ALLOWED_ORIGINS` | Other addresses the stack is reached by, allowed to sign in and save |
| `INTERNAL_AUTH_SECRET` | Proves to an app that a request came through nginx |
| `GITHUB_OWNER`, `DEPLOY_GITHUB_TOKEN` | Whose repos the Deploy tab lists, and a read-only token for private ones |

The container's own paths are set in the `Dockerfile`; `src/config.rs` lists them all.

## Commands

```sh
dashboard create-admin <user>
dashboard create-user <user>
dashboard passwd <user>          # ends their sessions
dashboard list-users
```

In compose, `docker compose exec dashboard dashboard <command>`; in the repo, `cargo run -- <command>`.

## More

- [`docs/APPS.md`](docs/APPS.md): how an app joins the stack, what the stack and the app owe each other, and how the Pi deploys it.
- [`docs/API.md`](docs/API.md): every endpoint, and how API tokens work.
- [`docs/BACKUPS.md`](docs/BACKUPS.md): backups and restores.
- [`docs/design.md`](docs/design.md): the design principles and stylesheet rules every app follows, and each app's theme.
- [`mcp/README.md`](mcp/README.md): the MCP server.
- [`docs/roadmap.md`](docs/roadmap.md): what's left to do, for the dashboard, the stack and the MCP server.
