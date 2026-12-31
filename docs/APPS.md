# Apps

How an app joins the home stack, and what the stack and the app owe each other.

The stack is one thing at its edges, not in its code: who you are, where an app lives, whether it's up, how it ships. Inside, each app has its own repo, database and framework, and still makes sense without the stack. So any repo can join, in any language.

This page is about web apps on the Pi first, then [phone apps](#phone-apps) and [apps on a device](#apps-on-a-device).

## Adding one

1. Give the repo three files:

   | File | What it's for |
   |---|---|
   | `Dockerfile` | At the root. It serves HTTP on the manifest's port, and holds how the app starts: the command, any migrations, a `HEALTHCHECK`. Start from one in the same language: Situation's or Tapes' for Rust (one binary, built in a stage of its own), Library's for Python (only the code is sent on an ordinary push, and the check, which runs all day, doesn't start Python). |
   | `homestack.toml` | [What the app is and needs](#homestacktoml). |
   | `.github/workflows/ci.yml` | Its tests; only commits that pass are deployed. Give it an `image` job like the library's, which publishes `ghcr.io/<owner>/<repo>:<commit>`: the Pi only pulls images. (Without one the deploy script still builds the image on the Pi, which is slow and heavy on it.) |

2. Push it to GitHub under the stack's account. A private repo needs a `DEPLOY_GITHUB_TOKEN` that can read it ([OPERATIONS.md](OPERATIONS.md#install)).
3. In the dashboard, **Deploy → Add an app**, and pick it. A checklist says what's missing.
4. **Deploy.** The Pi clones it, makes its container and route, and starts it once its CI has passed. Progress is in the app's **Log**, and its tile appears on Services.

From then on every push that passes CI deploys within 5 minutes. **Remove**, under the app's Log on Deploy, stops the container; its folder and data stay on the Pi.

## homestack.toml

```toml
title = "Situation"              # the only one required: its name everywhere
description = "World news on a map"
icon = "icon.svg"                # an SVG in the repo, in one colour (use currentColor)
accent = "#ffb020"               # that colour; 3:1 contrast on the dark tile
port = 8000                      # what the container listens on (default 8000)
health = "/healthz"              # answers 2xx when the app is up (default /healthz)
data = "/app/instance"           # a folder kept across deploys: <repo>/instance/ on the Pi
folders = ["books"]              # shared folders it uses, each at /data/<folder>
files = ["books"]                # of those, the ones nginx hands out on links the app signs
path = "music"                   # its address, when it isn't the repo's name

[env]                            # more environment; "${VAR}" reads the dashboard's .env
FETCH_EVERY_MINUTES = "15"
```

This is the only place an app is described. Three things stay out of it:

- **Private settings** (keys) go in a `.env` in the app's clone on the Pi, which its container reads.
- **The model** is set once, in the dashboard's `.env`. An app that uses it lists `LLM_BASE_URL = "${LLM_BASE_URL:-}"`, `LLM_API_KEY` and `LLM_MODEL` under `[env]`, which win over its own `.env`.
- **Where a shared folder is** belongs to the Pi: `FOLDER_BOOKS=/mnt/backup/books` in the dashboard's `.env`. An app that needs a folder the Pi doesn't have can't be added. To share a new one, add its `FOLDER_<NAME>=/path` line there.

The rules are in `src/manifest.rs` for the Deploy tab and `scripts/stack_manifest.py` for the Pi, held together by `tests/manifests.json`.

## The contract

What the stack gives every app:

- **Sign-in.** nginx lets a request through only with a dashboard session (or a dashboard API token, for native apps), and adds `X-Forwarded-User`: who it is. Which apps a user may open would be decided here too, so apps never need to know.
- **Signed out.** When the session ends, nginx answers the page's requests with a 401 and `X-Signed-Out: 1`, and a full page load goes to the dashboard's sign-in.
- **Its own path:** `/<name>/` (or its `path`), with the prefix removed before the request reaches the app and passed as `X-Forwarded-Prefix`. `APPLICATION_ROOT` is set to `/<name>` (in Flask, `ProxyFix(x_prefix=1)` makes `url_for` use it).
- **Environment:** `APPLICATION_ROOT`, `AUTH_PROXY_HEADER=X-Forwarded-User`, `INTERNAL_AUTH_SECRET` (empty until the Pi's `.env` sets it), `DASHBOARD_URL` (the dashboard on the stack's own network), and anything under `[env]`.
- **A secret with the user header.** nginx and `mcp` send `X-Internal-Auth: <INTERNAL_AUTH_SECRET>` alongside `X-Forwarded-User` (nginx renders it from `nginx/templates/` into a tmpfs at start).
- **Notifications** to everyone's phone, through the Home stack phone app, which collects what's new every quarter of an hour and shows each under the app it opens. `POST $DASHBOARD_URL/notify/send` with `X-Internal-Auth` and `{"app", "title", "body", "url", "tag"}`: `url` is a path on this site (`/situation/`), and a later one with the same `tag` replaces the last on the phone. Send only what can't wait: everything sent is listed under **Settings → Notifications**, with when each phone last checked.
- **Files straight from disk.** A shared folder listed under `files` is served by nginx at `/<path>/files/<folder>/<file>?v=<version>&s=<signature>`, with no sign-in round trip and kept by the browser for good. The app makes the links: `s` is the MD5 of `"/<path>/files/<folder>/<file> <version> <INTERNAL_AUTH_SECRET>"` (the path as nginx decodes it), base64url without padding, and `v` changes whenever the file does. A link works for whoever holds it, so give them only to people who may have the file.
- **Deploys, rollbacks and backups** ([OPERATIONS.md](OPERATIONS.md)), websockets, and uploads of up to 2 GB.
- **API tokens** for clients that can't hold a session cookie, like phone apps and assistants. One is made in **Settings → API tokens** and sent as `Authorization: Bearer <token>`. It works for the apps like a browser session. In the dashboard itself it reaches only phone-app updates and, for an admin, what the MCP server reads: `/stack/status`, `/stack/logs` and `/models/usage`.

What every app owes the stack:

1. **Trust the user header only in the stack.** Read `X-Forwarded-User` only when `AUTH_PROXY_HEADER` is set and, when `INTERNAL_AUTH_SECRET` is set, only with `X-Internal-Auth` equal to it (compared in constant time). Create the user on their first visit. Another container on the compose network can then send the header but not be believed.
2. **Fail safe on its own.** Without the header (run outside the stack, or reached directly) an app has its own sign-in, or refuses. It is never open to whoever reaches it.
3. **Answer the health path** without signing in, and only when it can do its job.
4. **Build every link from the prefix.** Never assume the app is at `/`.
5. **Notice being signed out.** A 401 with `X-Signed-Out` keeps what was being saved on the page and offers to sign in again (the apps share `signed_out.js` for this, copied byte for byte).
6. **Send times with their zone** (`2026-11-08T03:59:44+00:00`), for the browser to show in the viewer's zone. A wall-clock time someone typed (a diary entry at 12:30) is sent as written.
7. **Keep its data in `instance/`**, git-ignored (mounted at `data`), and nothing that can't be rebuilt anywhere else. The nightly backup finds it by this rule alone: the whole folder is backed up, and every `*.db` in it (SQLite) is first copied with the online backup and checked. Put what can be rebuilt in a folder named `cache`, `thumbs` or `covers`, which it skips. (The dashboard, being the stack, keeps its own in `data/`.)
8. **Look like itself, by the shared rules** in [design.md](design.md): its own theme and tokens, the shared principles and stylesheet rules.

Where the apps stand:

| | Signs people in by the header | On its own |
|---|---|---|
| Calendar, Library | yes | its own sign-in |
| Tapes | yes | **open**: one local user, for development |
| Situation | reads it only to keep each person's forecast answers | refuses whatever lacks `X-Internal-Auth` once the secret is set, open without it |

## Phone apps

An Android app joins the same way, without a `Dockerfile`:

```toml
title = "Capture"
kind = "android"
package = "com.scanner.app"      # its applicationId
description = "Scan documents and record conversations, then share or file them"
icon = "icon.svg"
accent = "#2ba88c"
```

- **Its CI publishes the builds.** Each push that builds produces an APK, released on GitHub with the tag `v<versionCode>`, named after its `versionName`, and the APK attached. A release exists only when CI passed, so the rule holds: nothing ships that didn't pass.
- **The Pi signs them.** The dashboard fetches each new release and `scripts/sign-apks.sh` signs it with the one key in `~/keys` before phones are offered it, so an app's repo needs no key and no secrets. Phones refuse an update signed with any other key, so a copy installed straight from GitHub has to be uninstalled first.
- **Adding it** (Deploy → Add an app) lists it under **Phone apps** on Services, and an admin removes it from its panel there. Its title, description, colour and icon are read from `homestack.toml` again with each new release, so a rename or a new icon shows once it ships. No container runs for it: the dashboard keeps each new release's APK (in the dashboard's `data/phone-apps/` on the Pi), so phones install over the tailnet.
- **Services** offers Install, Update to 1.0.12, or Up to date. A web page can't see what a phone has installed, so the app says so itself when it checks for updates.
- **The app checks for updates** with `GET /phone-apps/<name>/latest?installed=<versionCode>&installed_name=<versionName>` and downloads from `GET /phone-apps/<name>/download`. Both take the dashboard API token the app already holds (`Authorization: Bearer …`); a token reaches nothing else in the dashboard but what an admin's assistant may read.

The code is `src/routes/phone_apps.rs`.

## Devices

Any macOS or Linux machine can join. It shows on Monitor with its load and what runs on it. **Monitor → Add a device** gives a key, shown once, and the command to run there. That installs [`device/reporter.py`](../device/reporter.py) as a service that starts at boot: one file, no dependencies, Python 3.9 or later. It calls the dashboard:

| | |
|---|---|
| Every minute | posts its CPU, memory and disk, whether its apps answer, the models they serve, and its model server's calls |
| All the time | keeps asking for work, so a Logs or Restart from the dashboard reaches it at once |
| Every 6 hours | sends the data its apps want backed up |

Its key is good for those three things only, and it does only what an app's own file allows. After three minutes without a report, the device shows as offline.

| Option | |
|---|---|
| `--app <folder>` | an app with a `homestack.toml` (below); repeat for more |
| `--service <name>=<url>` | an address to watch, and nothing more; repeat for more |
| `--splash <folder>` | a Splash server, whose calls are counted for Monitor → Models |

They're kept in `~/.config/home-reporter/config.json`, read again for every report. The reporter's log is beside it on a Mac, and in the journal on Linux. To update the reporter, run the command again with the same key and options.

## Apps on a device

On a Mac, an app that launchd runs has a `homestack.toml` in its folder, one setting a line:

```toml
title = "大鵰"
kind = "launchd"
service = "local.dadiaochat"              # its launchd label: allows Restart
run = "uv run --directory web --frozen --no-dev python -m dadiao --port {port}"   # what launchd runs, in this folder
port = 8080                               # filled in for {port} in run
health = "/"                              # on that port; or a whole address
log = "~/Library/Logs/dadiao/server.log"  # allows Logs
backup = ["data/chats", "data/*.db"]      # what to send to the Pi
```

`reporter.py apply [DIR ...]` adds those folders to the reporter, then makes each app's launchd service from its file: as you, in its folder, started at boot and again whenever it stops. It asks for your password only when a service has changed, and leaves the others running. The reporter's own service is made the same way. Run it again after changing `run`, `port` or `log`. No app keeps a launchd file of its own.

An app that serves models of its own (Speech does) lists them in its health answer: JSON `{"models": [{"name", "state", "seconds"}]}`, with `state` `up`, `idle` (loaded only while needed, so not a fault) or `down`, and `seconds` the time its last answer took. They're listed under Monitor → Models with Splash's; while the app is silent, those it listed before show as down.

- **Restart** stops the app and launchd starts it again, so it needs no password. It can't start one that's off.
- **Deploy** is offered when the folder is a git clone of one of the owner's repos. **Deploy now** pulls the branch and restarts the app; if there are commits that aren't on GitHub, it stops and says so. Nothing deploys there on its own.
- **Backup**: databases are copied the way SQLite does it, and checked, before they're sent. They're kept in the dashboard's `data/devices/`, where the nightly backup finds them ([OPERATIONS.md](OPERATIONS.md#backups)).

## Counting model calls

Monitor → Models counts calls where they're answered. Splash's meter (`meter.py` in its folder) passes every call through and counts its tokens by model, hour and the app named in its `X-Home-App` header, percent-encoded; a call without one counts as `other`. The device's reporter sends those counts with its report. An app only sets the header: those using `llm-caller` send it by themselves. Claude's prices for the comparison are in `src/routes/models.rs`, with the date they were read.

An app whose model uses tools can post what they did to `/models/tools`: its `app`, and `hours`, the totals for each `tool` and `hour` (`calls`, `failed`, `refused`, `timed`, `ms`, and `scheduled` for those made in jobs). An hour sent again replaces the one before. Send the counts only, never what a tool was asked.

## Capture

Capture, the Android app in the `doc-scanner` repo, is the phone's way into the stack: scans today, conversations next. It isn't a store, and follows four rules:

1. **Everything lands in an owner**: the app that owns that kind of thing, like Calendar for receipts. There's no general inbox. Until an owner exists, an item leaves through the phone's share sheet.
2. **Apps say what they accept** in `homestack.toml`, so a new destination needs no Capture update (planned).
3. **Models live with the owner.** Capture does only what must happen on the phone: edges, a date, a live draft of the words.
4. **Nothing is lost on the way**: an item stays on the phone until its owner confirms it (planned, with recordings).
