# Dashboard

The front door and control room of the home stack. It signs you in once for every app, shows whether everything is up and backed up, and runs the latest code of each app from GitHub.

![Services](images/services.png)

![Monitor](images/monitor.png)

![Models](images/models.png)

![Deploy](images/deploy.png)

![On a phone: Services, Monitor, Deploy](images/phone.png)

## Architecture

```
 browser · phone app · AI assistant
        │ https
        ▼
 ┌─ Raspberry Pi (Docker Compose) ─────────────────────────────┐
 │  nginx ──"who is this?"──► dashboard ──► Docker, GitHub     │
 │    ├─► /calendar/ /library/ /music/ /situation/   the apps  │
 │    ├─► /mcp                   MCP server, for assistants    │
 │    └─► /searxng/search        web search, for assistants    │
 │  jackett · qbittorrent        the library's downloads       │
 │                                                             │
 │  outside Docker: deploy.sh (every 5 min) · restic (nightly) │
 └────────▲────────────────────────────────────────────────────┘
          │ reports, asks for work, sends data to back up
 ┌─ Mac mini (launchd) ─────────────────┐
 │  reporter.py ──► 大鵰 · Splash        │
 └──────────────────────────────────────┘
```

- **nginx** is the only way in. It asks the dashboard who you are, then passes your username to the app.
- **The dashboard** is one Rust program with SQLite and Preact pages. It watches the containers, and leaves requests in a folder for the deploy script.
- **The deploy script** pulls commits that passed CI, checks they start, and rolls back those that don't.
- **Each app describes itself** in a `homestack.toml` in its own repo; its container, route and tile are made from that.
- **Other devices** run a reporter, which calls the Pi. Nothing connects to them.

## Adding to it

| | Web app | Phone app | App on a device |
|---|---|---|---|
| **Runs on** | the Pi, in a container | Android phones | a Mac, under launchd |
| **Needs a `homestack.toml` and** | a `Dockerfile` and CI | CI that releases its APK | nothing more |
| **Add it** | **Deploy → Add an app** | **Deploy → Add an app** | name its folder to the reporter |
| **New versions** | by themselves, once CI passes | offered to phones, once CI passes | **Deploy now** |
| **Guide** | [APPS.md](docs/APPS.md#adding-one) | [APPS.md](docs/APPS.md#phone-apps) | [DEVICES.md](docs/DEVICES.md#apps-on-a-device) |

- **A device**: **Monitor → Add a device** gives one command to run there ([DEVICES.md](docs/DEVICES.md#adding-one)).
- **A person**: **Users → Add user**.
- **An AI assistant**: point any MCP client at `/mcp` ([mcp/README.md](mcp/README.md)).

## Pages

- **Services**: the web apps, with their uptime, and the phone apps to install.
- **Monitor** (admins): each device's load and what runs on it, the models' usage and what Claude would have charged, and the backups.
- **Deploy** (admins): the commit each app runs beside the latest on GitHub.
- **Users** (admins) and **Settings**: accounts, passwords, two-factor sign-in, sessions and API tokens.

## Run it

Just the dashboard, for development:

```sh
cargo run -- create-admin <username>
cargo run -- serve                                     # :8000
cd frontend && npm install && npm run dev              # :5173, in another terminal
```

If something else has port 8000, set `PORT` for the server and `DASHBOARD_API_TARGET=http://localhost:<port>` for the pages.

The stack, with nginx in front:

```sh
cp .env.example .env
scripts/dev-certs.sh                                   # a certificate for home.local and localhost
docker compose up -d --build
docker compose exec dashboard dashboard create-admin <username>
```

It starts without apps: those come from the Deploy tab, once the [deploy script is installed](docs/DEPLOYS.md#install).

| Code | Tests | Lint |
|---|---|---|
| Server, `src/` | `cargo test` | `cargo clippy --all-targets`, `cargo fmt --check` |
| Pages, `frontend/` | | `npm run lint` |
| Scripts, `scripts/` and `device/` | `uvx pytest tests` | `uvx ruff check device scripts tests` |
| MCP server, `mcp/` | `uv run pytest` | `uvx ruff check .` |

## Operating

- **Settings** are in `.env`, each explained in [`.env.example`](.env.example).
- **Data** is in `data/`, owned by uid 10001.
- **Accounts from the command line:** `docker compose exec dashboard dashboard <command>`, with `create-admin`, `create-user`, `passwd` (each followed by a username) or `list-users`.
- **Away from home:** the Pi is on Tailscale. Its certificate is self-signed, so browsers warn unless the device trusts it.

## Documents

| | |
|---|---|
| [ECOSYSTEM.md](docs/ECOSYSTEM.md) | How devices and apps fit together, and the rules for adding more |
| [APPS.md](docs/APPS.md) | How an app joins, and what the stack and the app owe each other |
| [DEVICES.md](docs/DEVICES.md) | Other devices, and the apps on them |
| [DEPLOYS.md](docs/DEPLOYS.md) | How a commit reaches the Pi |
| [BACKUPS.md](docs/BACKUPS.md) | What's backed up, and how to restore it |
| [API.md](docs/API.md) | Every endpoint |
| [design.md](docs/design.md) | The design rules every app follows |
| [capture.md](docs/capture.md) | How things get from the phone into the stack |
| [mcp/README.md](mcp/README.md) | The MCP server |
| [roadmap.md](docs/roadmap.md) | What's left to do |
