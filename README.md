# Dashboard

The front door and control room of the home stack: one sign-in for every app, whether everything is up and backed up, and each app running its latest passing commit.

![Monitor](images/monitor.png)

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
 │  outside Docker: deploy.sh (every 5 min) · restic (nightly) │
 └────────▲────────────────────────────────────────────────────┘
          │ reports, asks for work, sends data to back up
 ┌─ Mac mini (launchd) ─────────────────┐
 │  reporter.py ──► 大鵰 · Splash · Speech │
 └──────────────────────────────────────┘
```

- **nginx** is the only way in. It asks the dashboard who you are, then passes your username to the app.
- **The dashboard** is one Rust program with SQLite and Preact pages.
- **Each app describes itself** in a `homestack.toml`; its container, route and tile are made from that.
- **The MCP server** (`mcp/`) gives AI assistants the apps as tools, signed in as you.

The rules: devices call the hub, never the reverse; every app ships the same way (checks, deploy, health check, rollback); people place apps, nothing moves them; apps call the model directly, so the rest works when the hub is down; Tailscale is the network, not the sign-in. Only the glue between standard parts is written here. Scheduling, failover and clustering are never built.

## Run it

```sh
cargo run -- create-admin <username>
cargo run -- serve                                     # :8000, or set PORT
cd frontend && npm install && npm run dev              # :5173; DASHBOARD_API_TARGET if not :8000
```

The whole stack: `cp .env.example .env`, `scripts/dev-certs.sh`, `docker compose up -d --build`, then `docker compose exec dashboard dashboard create-admin <username>`. Settings are explained in `.env.example`; data is in `data/`, owned by uid 10001.

| Code | Tests | Lint |
|---|---|---|
| `src/` | `cargo test` | `cargo clippy --all-targets`, `cargo fmt --check` |
| `frontend/` | | `npm run lint` |
| `scripts/`, `device/` | `uvx pytest tests` | `uvx ruff check device scripts tests` |
| `mcp/` | `uv run pytest` | `uvx ruff check .` |

## Docs

| | |
|---|---|
| [APPS.md](docs/APPS.md) | How an app, phone app or device joins |
| [OPERATIONS.md](docs/OPERATIONS.md) | Deploys, backups, restoring |
| [design.md](docs/design.md) | The design rules every app follows |
| [mcp/README.md](mcp/README.md) | The MCP server |

Decided against: push alerts (Monitor shows what's down), and a trusted certificate for the everyday address.
