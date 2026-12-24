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

- **nginx** is the only way in. It asks the dashboard who you are before passing a request to an app, and tells the app your username.
- **The dashboard** is one Rust program with SQLite, serving its own pages (Preact). It watches containers through Docker's socket, but builds and deploys nothing itself: it leaves requests in a folder.
- **The deploy script** runs on the Pi outside Docker. It picks those requests up, pulls commits that passed CI, checks they start, and rolls back those that don't.
- **Each app describes itself** in a `homestack.toml` in its own repo. Its container, route, tile and Deploy row are all made from that file, so nothing in this repo is edited to add one.
- **Other devices** are never connected to. Each runs a reporter, which calls the Pi.

| Part of the stack | Defined in |
|---|---|
| Containers of the stack itself (nginx, search, the downloaders) | `docker-compose.yml` |
| Containers and routes of the apps | generated on the Pi by `scripts/stack_render.py` |
| Sign-in and routing | `nginx/`, `src/auth.rs` |
| Deploys | `scripts/deploy.sh` |
| Backups | `scripts/restic-backup.sh` |
| Devices | `device/reporter.py`, `src/routes/devices.rs` |

## Adding to it

### Apps

Every app has a `homestack.toml` saying what it is and needs. The rest depends on where it runs:

| | Web app | Phone app | App on a device |
|---|---|---|---|
| **Runs on** | the Pi, in a container | Android phones | a Mac, under launchd |
| **Also needs** | a `Dockerfile` and a CI workflow | a CI workflow that releases its APK | nothing |
| **Add it** | **Deploy → Add an app** | **Deploy → Add an app** | give its folder to the device's reporter |
| **Appears on** | Services, Monitor, Deploy | Services | Monitor, and Deploy if it's a git clone |
| **New versions** | by themselves, once CI passes | offered to phones, once CI passes | **Deploy now** |
| **Guide** | [APPS.md](docs/APPS.md#adding-one) | [APPS.md](docs/APPS.md#phone-apps) | [DEVICES.md](docs/DEVICES.md#apps-on-a-device) |

### Devices

**Monitor → Add a device** gives a key and one command to run on the new machine, macOS or Linux. Guide: [DEVICES.md](docs/DEVICES.md#adding-one).

### People and assistants

- **A person**: **Users → Add user**. Each app makes their account on their first visit.
- **An AI assistant**: point any MCP client at `/mcp`. Guide: [mcp/README.md](mcp/README.md).

## Pages

- **Services**: a tile for each web app, with its state and 30 days of uptime, and the phone apps under them.
- **Monitor** (admins):
  - **Devices**: a card for each device, with its load and what runs on it. Apps come first, then the stack's own parts in a lighter shade. Every row has Logs and Restart; web apps can also be stopped.
  - **Models**: the calls and tokens the home's own models took, and what Claude would have charged, for each day and app. Filter by period, metric, app and Claude model.
  - **Backups**: how the last nightly run went, and when each app's data was last saved.
- **Deploy** (admins): on each device, the commit each app runs beside the latest on GitHub. **Deploy now** ships it; **Remove** takes a web app off and keeps its data.
- **Users** (admins): add people, change roles, set passwords, reset two-factor sign-in.
- **Settings**: your password, two-factor sign-in, where you're signed in, and API tokens for phone apps and assistants.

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

- `src/routes/` has a module for each area. A handler says who may call it by what it takes: `SignedIn`, `Admin`, `Device`.
- `src/tests.rs` meets the server as a browser does, with stand-ins for Docker and GitHub.
- The server and the scripts both read manifests and CI results. `tests/manifests.json` and `tests/ci.json` hold the two to the same answers.

## Operating

- **Settings** are in `.env`; [`.env.example`](.env.example) explains each. `src/config.rs` lists the paths the container sets.
- **Data** is in `data/`, owned by uid 10001. The database is `data/dashboard.db`.
- **Accounts from the command line:** `docker compose exec dashboard dashboard <command>`, with `create-admin`, `create-user`, `passwd` (each followed by a username) or `list-users`.
- **Away from home:** the Pi is on Tailscale. Its certificate is self-signed, so browsers warn unless the device trusts it.

## Documents

| | |
|---|---|
| [APPS.md](docs/APPS.md) | How an app joins, and what the stack and the app owe each other |
| [DEVICES.md](docs/DEVICES.md) | Other devices, and the apps on them |
| [DEPLOYS.md](docs/DEPLOYS.md) | How a commit reaches the Pi |
| [BACKUPS.md](docs/BACKUPS.md) | What's backed up, and how to restore it |
| [API.md](docs/API.md) | Every endpoint |
| [design.md](docs/design.md) | The design rules every app follows |
| [capture.md](docs/capture.md) | How things get from the phone into the stack |
| [mcp/README.md](mcp/README.md) | The MCP server |
| [roadmap.md](docs/roadmap.md) | What's left to do |
