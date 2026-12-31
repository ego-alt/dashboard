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
 │  reporter.py ──► 大鵰 · Splash · Speech │
 └──────────────────────────────────────┘
```

- **nginx** is the only way in. It asks the dashboard who you are, then passes your username to the app.
- **The dashboard** is one Rust program with SQLite and Preact pages. It watches the containers, and leaves requests in a folder for the deploy script.
- **The deploy script** pulls commits that passed CI, checks they start, and rolls back those that don't.
- **Each app describes itself** in a `homestack.toml` in its own repo; its container, route and tile are made from that.
- **Other devices** run a reporter, which calls the Pi. Nothing connects to them.
- **The MCP server** (`mcp/`) is a second program in this repo, in its own container: it gives AI assistants the apps as tools, signed in as you.

### The rules it keeps to

The Pi is the **hub**: the front door and the record of what runs where. It's a role, not a machine; another could take it over from a backup. Each **device** has a name, its resources and the apps put on it. An **app** is a repo with a `homestack.toml`, which names what it needs, never a machine.

1. **Devices call the hub, never the reverse.** A new one opens no ports and needs only a key.
2. **Every device runs the same agent**, and every app ships the same way: its checks pass, it deploys, its health is checked, and it rolls back if that fails.
3. **People place apps.** The dashboard shows what each device has to spare and moves nothing.
4. **Control goes through the hub; heavy traffic needn't.** An app calls the model directly, so if the hub is down, the rest keeps working.
5. **Tailscale is the network, not the sign-in.**

Only the glue between standard parts is written here: nginx is the front door, GitHub Actions and `scripts/deploy.sh` deploy, Docker and launchd run things, restic backs up, and Tailscale is the network. Scheduling, failover and clustering are never built here; if they're needed, move to a tool that has them (Komodo is the closest, but can't use a Mac's GPU; Nomad is mainly a scheduler; Kubernetes is more work than the apps).

Where it falls short today: the Pi has its own deploy script instead of the reporter; **Deploy now** on a Mac doesn't wait for checks, test health or roll back; and the dashboard's `.env` holds the model's IP address. Each is a ticket.

## Adding to it

| | Web app | Phone app | App on a device |
|---|---|---|---|
| **Runs on** | the Pi, in a container | Android phones | a Mac, under launchd |
| **Needs a `homestack.toml` and** | a `Dockerfile` and CI | CI that releases its APK | nothing more |
| **Add it** | **Deploy → Add an app** | **Deploy → Add an app** | name its folder to the reporter |
| **New versions** | by themselves, once CI passes | offered to phones, once CI passes | **Deploy now** |
| **Guide** | [APPS.md](docs/APPS.md#adding-one) | [APPS.md](docs/APPS.md#phone-apps) | [APPS.md](docs/APPS.md#apps-on-a-device) |

- **A device**: **Monitor → Add a device** gives one command to run there ([APPS.md](docs/APPS.md#devices)).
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

It starts without apps: those come from the Deploy tab, once the [deploy script is installed](docs/OPERATIONS.md#install).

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
- **Away from home:** the Pi is on Tailscale. Its certificate is self-signed, so browsers warn unless the device trusts it. Phones use `https://raspberrypi.tail4dd650.ts.net:8443`, Tailscale's own certificate, set up once with `sudo tailscale serve --bg --https=8443 http://127.0.0.1:8081`: Tailscale encrypts the request and nginx takes it on its loopback port, so it isn't encrypted twice.

## Documents

| | |
|---|---|
| [APPS.md](docs/APPS.md) | How an app or a device joins, and what the stack and the app owe each other |
| [OPERATIONS.md](docs/OPERATIONS.md) | Deploys and backups on the Pi, and how to restore |
| [design.md](docs/design.md) | The design rules every app follows |
| [mcp/README.md](mcp/README.md) | The MCP server |

What's left to do is in 大鵰's tickets (repo `dashboard`), not in a file.

Decided against: **push alerts**, for the stack or any app (Monitor is where a down service shows), and **a trusted certificate for the everyday address**, which is an IP address no public certificate covers (Tailscale's HTTPS address is there for installing apps on a phone).
