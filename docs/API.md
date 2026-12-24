# API

Everything the dashboard serves, for its own pages, nginx, phone apps, devices and the MCP server. "user" means any signed-in session cookie; "admin" an admin's.

Every time is ISO 8601 with its zone (`2026-11-08T03:59:44+00:00`); clients show it in the viewer's zone. `Stamp` (`src/stamp.rs`) stores them in UTC.

| Route | Method | Auth | Purpose |
|---|---|---|---|
| `/ping` | GET | public | Healthcheck (Docker `HEALTHCHECK` target) |
| `/login` | POST | public | Username + password → session cookie |
| `/logout` | POST | public | Revoke the current session |
| `/me` | GET | user | Current user (id, role, 2FA, recovery codes left) |
| `/me/password` | POST | user | Change your password (`current_password`, `new_password`, `sign_out_others`) |
| `/auth/sessions` | GET | user | Your sessions (public ids, device, last seen; never the cookie) |
| `/auth/sessions/{id}` | DELETE | user | Sign out one of your other sessions |
| `/auth/sessions/revoke-others` | POST | user | Sign out everywhere else |
| `/auth/login-events` | GET | user | Your recent sign-ins, including failed attempts |
| `/auth/verify` | GET | internal | nginx `auth_request`: session cookie **or** `Authorization: Bearer <api-token>`; returns `X-User` on 200 |
| `/auth/totp/{setup,enable,disable}` | POST | user | Enrol and manage TOTP 2FA (`enable` returns recovery codes) |
| `/auth/totp/recovery-codes` | POST | user | New recovery codes (needs a current authenticator code) |
| `/auth/totp/verify` | POST | pending | Second-factor step during login |
| `/auth/tokens` | GET / POST | user | List your API tokens (no raw values) / mint one (`name`; the raw token is returned **once**) |
| `/auth/tokens/{id}` | DELETE | user | Revoke an API token |
| `/users` | GET / POST | admin | List / create users |
| `/users/{id}/{password,admin,reset-2fa}` | POST | admin | Set a password (ends that user's sessions), toggle admin, clear 2FA |
| `/users/{id}` | DELETE | admin | Delete a user (purges their sessions and tokens) |
| `/services` | GET | user | The apps' tiles, from their containers' `homehub.*` labels, with state (up/starting/degraded/down) and since when; 503 with the last known tiles when Docker is unreachable |
| `/services/{name}/icon.svg` | GET | user | An app's icon |
| `/containers` | GET | admin | Containers with their state, since when, and restart count (`?stats=1` adds CPU and memory) |
| `/containers/{id}/start\|stop\|restart` | POST | admin | Container lifecycle. Only apps stop; a part of the stack answers 409 |
| `/containers/{id}/logs` | GET | admin | Recent log lines (`?tail=`) |
| `/uptime` | GET | user | Uptime strips: `days=1` → 24 hourly buckets, else daily; `tz` = the viewer's UTC offset in minutes |
| `/stats/system` | GET | admin | Host CPU, memory, disk, temperature |
| `/devices` | GET / POST | admin | The other devices with their latest report, whether they're online, and when each app's data was last sent (`backed_up`) / add one (`name`; its key is returned **once**) |
| `/devices/{id}` | DELETE | admin | Forget a device, its key and its history |
| `/devices/report` | POST | device key | A device's report: readings, services, models, and its models' calls by hour (totals, so a repeat is harmless) |
| `/devices/reporter.py` | GET | public | The script a device runs |
| `/devices/{id}/apps/{name}/logs` | GET | admin | The last lines of an app's log, fetched from the device |
| `/devices/{id}/apps/{name}/{restart,deploy}` | POST | admin | Asks the device to; answers once it's done (504 if it doesn't answer) |
| `/devices/work`, `/devices/work/{id}` | GET, POST | device key | The device's next job, held up to 8 s / its answer (`ok`, `text`) |
| `/devices/backup/{app}` | PUT | device key | An app's data as a tar (90 MB at most), kept for the nightly backup |
| `/models/calls` | POST | the stack's apps (`X-Internal-Auth`) or a device key | One model call from the app that made it (`app`, `input` with `cached` in it, `cached`, `output`) |
| `/models/usage` | GET | admin | Calls and tokens per local day (`days`, `tz`), each app's part (in all and per day) and what no app reported (`other`) since the apps began reporting, and Claude's prices |
| `/backups/status` | GET | admin | Last backup run (reads the status file the backup script writes), with its `state`: running, interrupted, failed, stale, late or healthy, and the devices that haven't sent their data for a day (`late`) |
| `/stack/status` | GET | admin (session, API token or the mcp container) | Read-only summary for assistants: each app's deploy state and container, uptime over 24 hours, the last backup, the Pi's load. No logs |
| `/deploy/apps` | GET / POST | admin | The stack's apps with the commit the Pi has checked out (`running`) and the deploy script's recorded state (`pi`: state, sha, at), and the apps on other devices that Deploy covers (`kind: device`) / add an app from GitHub (`name`); a phone app joins `/phone-apps` instead |
| `/deploy/apps/latest` | GET | admin | Each app's latest commit on GitHub with its CI result |
| `/deploy/apps/{name}/deploy` | POST | admin | Deploy the latest commit now (it still has to pass CI); for `mcp`, start it again on the dashboard's commit |
| `/deploy/apps/{name}` | DELETE | admin | Take an app off the stack, or a phone app off Services |
| `/deploy/apps/{name}/log` | GET | admin | The deploy script's log for it (`?tail=`) |
| `/deploy/repos`, `/deploy/repos/{name}/check` | GET | admin | Your GitHub repos not on the stack / whether one can join, as a checklist |
| `/system/shutdown` | POST | admin | Power the Pi off (scripts/power.sh acts on it); it stays off until it's unplugged and plugged back in |
| `/phone-apps` | GET | user | Phone apps with their latest release, whether its APK is here, and the version you have |
| `/phone-apps/{name}/latest` | GET | user or token | The app's update check (`installed`, `installed_name`): records the version you have, says whether to update |
| `/phone-apps/{name}/download` | GET | user or token | The latest APK |
| `/phone-apps/{name}/icon.svg` | GET | user | Its icon |

Signing in, changing your password and 2FA codes each allow five tries a minute, then answer 429. Errors are `{"detail": "…"}`. Any other address answers with the page.

`/auth/verify` is `internal` in nginx, so outside clients get a 404; only nginx's own subrequests reach it.

## API tokens

Phone apps (Capture, sending a receipt to the calendar) and assistants can't hold a session cookie, so they use a long-lived API token, made in **Settings → API tokens** (shown once; only its SHA-256 hash is stored). The client sends `Authorization: Bearer <token>`; nginx passes it on the `auth_request` to `/auth/verify`, which resolves it to its owner and returns `X-User`, so the token works for the apps exactly like a browser session.

A token reaches the apps, plus the two endpoints a phone app needs to update itself (`/phone-apps/{name}/latest` and `/download`), and an admin's token can read `/stack/status` (for the MCP server's `homehub_status`). Everything else in the dashboard (`/containers`, `/me`, token management) stays cookie-only. Revoke it from the same screen.
