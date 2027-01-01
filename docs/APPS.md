# Apps

How an app joins the home stack, and what the stack and the app owe each other. Any repo can join, in any language.

## Adding a web app

1. Give the repo a `Dockerfile` (serves HTTP on its port, with a `HEALTHCHECK`; copy Situation's or Tapes' for Rust, Library's for Python), a `homestack.toml`, and a `.github/workflows/ci.yml` whose `image` job publishes `ghcr.io/<owner>/<repo>:<commit>`.
2. Push it to GitHub. A private repo needs a `DEPLOY_GITHUB_TOKEN` that can read it.
3. **Deploy → Add an app**. A checklist says what's missing. From then on every push that passes CI deploys within 5 minutes.

## homestack.toml

```toml
title = "Situation"              # the only one required
description = "World news on a map"
icon = "icon.svg"                # one colour (currentColor)
accent = "#ffb020"               # 3:1 on the dark tile
port = 8000                      # default 8000
health = "/healthz"              # 2xx when up; default /healthz
data = "/app/instance"           # kept across deploys: <repo>/instance/ on the Pi
folders = ["books"]              # shared folders, each at /data/<folder>
files = ["books"]                # of those, what nginx serves on signed links
path = "music"                   # its address, when it isn't the repo's name
memory = 768                     # MB the container may use; default no ceiling

[env]                            # "${VAR}" reads the dashboard's .env
FETCH_EVERY_MINUTES = "15"
```

Keys go in a `.env` in the app's clone on the Pi. The model is set once in the dashboard's `.env`: list `LLM_BASE_URL = "${LLM_BASE_URL:-}"`, `LLM_API_KEY` and `LLM_MODEL` under `[env]`. Shared folders are the Pi's: `FOLDER_BOOKS=/mnt/backup/books` in the dashboard's `.env`. The rules are in `src/manifest.rs` and `scripts/stack_manifest.py`, held together by `tests/manifests.json`.

## The contract

The stack gives every app:

- **Sign-in.** nginx lets through only a dashboard session or API token (`Authorization: Bearer`), and adds `X-Forwarded-User` and `X-Internal-Auth: <INTERNAL_AUTH_SECRET>`. When the session ends, page requests get a 401 with `X-Signed-Out: 1`.
- **Its own path**, `/<name>/`, with the prefix stripped and passed as `X-Forwarded-Prefix`, and `APPLICATION_ROOT=/<name>`.
- **Environment:** `APPLICATION_ROOT`, `AUTH_PROXY_HEADER`, `INTERNAL_AUTH_SECRET`, `DASHBOARD_URL`, and `[env]`.
- **Notifications**: `POST $DASHBOARD_URL/notify/send` with `X-Internal-Auth` and `{"app", "title", "body", "url", "tag"}`. The phone app collects them every 15 minutes. Send only what can't wait.
- **Files from disk** for folders under `files`: `/<path>/files/<folder>/<file>?v=<version>&s=<sig>`, where `s` is the base64url MD5 of `"/<path>/files/<folder>/<file> <version> <INTERNAL_AUTH_SECRET>"`.
- **Deploys, rollbacks, backups**, websockets, uploads up to 2 GB.

Every app owes the stack:

1. Trust `X-Forwarded-User` only when `AUTH_PROXY_HEADER` is set and `X-Internal-Auth` matches (constant time). Create users on first visit.
2. Without the header, have its own sign-in or refuse. Never open.
3. Answer the health path without sign-in, and only when it can do its job.
4. Build every link from the prefix.
5. On a 401 with `X-Signed-Out`, keep unsaved work and offer to sign in (`signed_out.js`, shared byte for byte).
6. Send times with their zone. A typed wall-clock time is sent as written.
7. Keep its data in `instance/`, git-ignored. The backup takes the whole folder and checks every `*.db`; it skips folders named `cache`, `thumbs` or `covers`.
8. Follow [design.md](design.md).

## Phone apps

The same, with no `Dockerfile`:

```toml
title = "Capture"
kind = "android"
package = "com.scanner.app"
icon = "icon.svg"
accent = "#2ba88c"
```

CI releases each passing build on GitHub, tagged `v<versionCode>`. The dashboard fetches it, `scripts/sign-apks.sh` signs it with the key in `~/keys`, and Services offers it. The app checks with `GET /phone-apps/<name>/latest?installed=<versionCode>&installed_name=<versionName>` and downloads from `/phone-apps/<name>/download`, both with its API token. Code: `src/routes/phone_apps.rs`.

## Devices

**Monitor → Add a device** gives a key and one command, which installs [`device/reporter.py`](../device/reporter.py) (Python 3.9+, no dependencies) as a boot service. Every minute it reports load, its apps' health, models and model calls; it keeps asking for work (Logs, Restart); every 6 hours it sends its apps' backups. It shows offline after three minutes without a report. Options: `--app <folder>`, `--service <name>=<url>`, `--splash <folder>`, kept in `~/.config/home-reporter/config.json`.

## Apps on a device

On a Mac, a launchd app has a `homestack.toml` in its folder:

```toml
title = "大鵰"
kind = "launchd"
service = "local.dadiaochat"
run = "uv run --directory web --frozen --no-dev python -m dadiao --port {port}"
port = 8080
health = "/"
log = "~/Library/Logs/dadiao/server.log"
backup = ["data/chats", "data/*.db"]
```

`reporter.py apply [DIR ...]` makes each one's launchd service from it. Run it again after changing `run`, `port` or `log`. **Deploy now** pulls and restarts; nothing deploys there by itself. An app with its own models lists them in its health answer as `{"models": [{"name", "state", "seconds"}]}`.

## Model calls

Splash's `meter.py` counts every call by model, hour and the app in its `X-Home-App` header (`other` without one); llm-caller sets it. Claude's comparison prices are in `src/routes/models.rs`. Tool counts go to `POST /models/tools`: `app`, and per `tool` and `hour` the `calls`, `failed`, `refused`, `timed`, `ms` and `scheduled`. Counts only, never what a tool was asked.
