# Off-site backups (restic → Google Cloud Storage)

The home stack is backed up nightly with [restic](https://restic.net) to a
Google Cloud Storage bucket. restic deduplicates and **encrypts client-side**,
so the bucket never sees plaintext.

**What's in it is found by convention, not listed** ([APPS.md](APPS.md#the-contract), rule 7): every stack app keeps its data in `<repo>/instance/` (git-ignored; the dashboard in `data/`), so the backup takes each such folder whole, and a new app is covered without editing the script. A snapshot contains:

| What | Source | Notes |
|------|--------|-------|
| SQLite DBs | every `*.db` in those folders (today: dashboard, mcp, library, calendar, tapes, situation) | Copied with SQLite's online-backup API + `integrity_check` before upload — a corrupt DB **aborts** the run. The live files are excluded; the copies are stored as `db/<app>.db`. |
| App data | each app's `instance/` (and the dashboard's `data/`) | Calendar attachments, Situation's saved news and labels, the MCP server's grants, and whatever a new app keeps. |
| App config | each app's `.env` | Secrets; safe because the repo is encrypted. |
| Phone app signing keys | `~/keys/` on the Pi | Each phone app's release key and its password. Lose one and phones refuse every update to that app. |
| Apps on other devices | the dashboard's `data/devices/<device>/<app>.tar` | What an app's `homestack.toml` names (大鵰: chats, reminders, tickets), sent every 6 hours with its databases copied and checked the same way. Monitor shows when. To restore, stop the app and unpack the tar in its folder. |
| Books | `/mnt/backup/books` | EPUB library. |
| Music | `/mnt/backup/tapes` | MP3s. |

**Excluded** (regenerable / transient): folders named `cache`, `thumbs` or `covers`
(rebuilt: library thumbnails, tapes covers via `flask scan`), the dashboard's
`phone-apps/` (APKs, fetched again from GitHub), `_downloads/`, `*.bak` /
`*.corrupt-*` sidecars, `.git`, `__pycache__`, `node_modules`, `.venv`. Comics
(`/mnt/backup/comics`) are not backed up, by choice (December 2026).

The pieces live in `dashboard/scripts/`:

- `restic-backup.sh` — the backup job (snapshot DBs → restic backup → forget/prune).
- `restic-restore.sh` — convenience wrapper around `restic restore`.
- `restic-backup.env.example` — template for `/etc/restic/home-stack.env`.
- `systemd/restic-backup.{service,timer}` — the daily schedule.

---

## One-time setup

Assumes the four repos sit side by side in `~/Projects` on the Pi (so the
dashboard is at `/home/<you>/Projects/dashboard`). Adjust the paths below,
including `ExecStart=` in the service unit, if yours live elsewhere.

### 1. Install restic

```sh
sudo apt install restic        # Debian/Raspberry Pi OS
restic version                 # need >= 0.14 for the gs: backend niceties
```

### 2. Create the GCS bucket + service account

```sh
gcloud storage buckets create gs://YOUR_BUCKET_NAME --location=US --uniform-bucket-level-access
# Service account restricted to this one bucket:
gcloud iam service-accounts create restic-home --display-name "restic home backup"
gcloud storage buckets add-iam-policy-binding gs://YOUR_BUCKET_NAME \
  --member="serviceAccount:restic-home@YOUR_PROJECT.iam.gserviceaccount.com" \
  --role=roles/storage.objectAdmin
gcloud iam service-accounts keys create gcs-sa.json \
  --iam-account=restic-home@YOUR_PROJECT.iam.gserviceaccount.com
```

Optional but recommended: a bucket lifecycle rule to drop objects restic has
already deleted after N days, and Object Versioning **off** (restic manages its
own history; versioning just inflates cost).

### 3. Place credentials (root-only, never in git)

```sh
sudo mkdir -p /etc/restic
sudo mv gcs-sa.json /etc/restic/gcs-sa.json
openssl rand -base64 32 | sudo tee /etc/restic/password >/dev/null   # repo password
sudo cp /home/<you>/Projects/dashboard/scripts/restic-backup.env.example /etc/restic/home-stack.env
sudo nano /etc/restic/home-stack.env                                 # fill in bucket + project
sudo chmod 600 /etc/restic/password /etc/restic/gcs-sa.json /etc/restic/home-stack.env
```

> **Back up the repo password offline** (password manager / paper). Lose it and
> the encrypted bucket is unrecoverable — there is no reset.

### 4. Initialise the repository (once)

```sh
set -a; . /etc/restic/home-stack.env; set +a
restic init
```

### 5. First run + install the timer

```sh
# manual first backup to confirm everything works (sources the env as root):
sudo bash -c 'set -a; . /etc/restic/home-stack.env; set +a; \
  /home/<you>/Projects/dashboard/scripts/restic-backup.sh'

# install + enable the schedule:
sudo cp /home/<you>/Projects/dashboard/scripts/systemd/restic-backup.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now restic-backup.timer
```

(The unit loads the env file itself, so day-to-day runs don't need the manual
env sourcing above — that's only for the ad-hoc first run.)

---

## Operating it

```sh
systemctl status restic-backup.timer       # next scheduled run
systemctl list-timers restic-backup.timer
journalctl -u restic-backup.service -n 50   # last run's log
sudo systemctl start restic-backup.service  # run now, on demand
```

Inspect the repo (loads env first):

```sh
set -a; . /etc/restic/home-stack.env; set +a
restic snapshots
restic stats latest
```

### Weekly integrity check

A nightly `restic check` adds GCS egress; once a week is plenty. Either set
`RUN_CHECK=1` in the env file, or add a second timer that runs:

```sh
restic check --read-data-subset=5%   # also re-reads a sample of actual data
```

### Status in the dashboard

Each run marks the JSON status file as running when it starts, and writes it
in full when it exits (outcome, time, duration, per-DB integrity, snapshot
count, repo size). The dashboard reads it read-only and gives it one state
(`src/routes/backups.rs`): running, interrupted (still marked running after 6
hours: cut off before it could write), failed, stale (older than ~36h) or
healthy. The **Monitor → Backups** card and the Services status line both show
that state, so a silent failure surfaces in the UI. The dashboard never gets
restic creds.

No config needed: the script writes to `/var/lib/home-stack-backup-status/` by
default (a **dedicated** dir, not the staging dir — so the read-only mount can't
see staged DBs), and `docker-compose.yml` already mounts that dir into the
dashboard at `/backups:ro`. Override both with `BACKUP_STATUS_FILE` (env file)
and `BACKUP_STATUS_DIR` (compose) only if you relocate it. Tune staleness with
`BACKUP_STALE_AFTER_HOURS` on the dashboard service.

---

## Restoring

List, then restore into a scratch dir (never straight over the live stack):

```sh
sudo scripts/restic-restore.sh --list
sudo scripts/restic-restore.sh                       # latest -> /var/tmp/restore
sudo scripts/restic-restore.sh --snapshot ab12cd34   # a specific one
```

### Recover a single database

```sh
sudo scripts/restic-restore.sh --db library          # -> /var/tmp/restore/.../db/library.db
# then put it back and fix ownership + restart the container:
sudo cp /var/tmp/restore/**/db/library.db /home/<you>/Projects/library/instance/library.db
sudo chown 10001:10001 /home/<you>/Projects/library/instance/library.db   # dashboard.db too; apps run as uid 10001
docker compose restart library
```

### Browse the whole repo as a filesystem

```sh
set -a; . /etc/restic/home-stack.env; set +a
mkdir -p /mnt/restic && restic mount /mnt/restic    # Ctrl-C to unmount
```

---

## Disaster recovery (Pi died)

On a fresh machine: install restic, restore `/etc/restic/*` from your offline
copy (or recreate `home-stack.env` + drop the **saved** repo password and the
GCS service-account key back in place), then:

```sh
set -a; . /etc/restic/home-stack.env; set +a
restic snapshots                       # confirm access
restic restore latest --target /var/tmp/home-stack-restore
```

Copy the DBs, `.env` files, attachments, books and music back into the rebuilt
stack, fix ownership (`chown 10001:10001` for the app data), and bring compose
up. The two things that are NOT in the bucket and must come from your offline
copy: the **restic repo password** and the **GCS service-account key**.
