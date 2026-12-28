# Operations

How the Pi deploys and backs up the stack, and what to do by hand.

- [Deploys](#deploys): how a commit reaches the Pi
- [Backups](#backups): what's saved, and [how to restore it](#restoring)

## Deploys

```
push ──► GitHub: CI tests it, then builds its image ──► ghcr.io/<owner>/<repo>:<commit>
                                                                  │
Pi, every 5 min: new commit? passed CI? ──► pull the image ──► start it ──► healthy? keep : roll back
```

The Pi pulls; nothing pushes to it. A systemd timer runs `scripts/deploy.sh` every 5 minutes, and a path unit runs it at once when **Deploy now** asks. The repos sit side by side in one folder. For the dashboard and each app added in the Deploy tab, the script:

1. **Fetches** the deploy branch: the repo's default when the app was added.
2. **Stops** unless there's a new commit whose CI passed (`scripts/ci.py`, the rule the Deploy tab uses too). While CI runs, it looks again every 20 seconds for up to 10 minutes. It also goes on if the container runs another commit's image, or Deploy now asked.
3. **Fast-forwards**, makes the app's container and route again from its `homestack.toml` (`scripts/stack_render.py`), pulls the commit's image and restarts that one service. With no image published, it builds it there.
4. **Waits** for the health check. If it fails, the commit before runs again, and the bad one isn't tried until a newer one lands. A rollback that doesn't start either is tried again every 30 minutes.

- **A dashboard commit** carries the whole stack: it also applies `docker-compose.yml`, reloads nginx, and restarts the MCP server. A broken MCP server never rolls the dashboard back.
- **Hand-made changes are safe.** A repo with local edits, or a branch that has diverged from GitHub, is skipped. So never force-push a deploy branch.
- **An app whose shared folder is missing** gets no container, and the others aren't affected.
- **Migrations** run when a container starts.
- **nginx** is started at the end of every run if it's found stopped.

### States

Each repo's state is in `status.json`, with the commit it's about: `waiting-for-ci`, `no-ci`, `ci-failed`, `deploying`, `live`, `failed` (a first deploy that didn't start), `rolled-back` or `rollback-failed`. The Deploy tab shows it while it's about GitHub's newest commit, and otherwise what GitHub says of the newer one.

### The shared folder

The dashboard and the script meet only in `/var/lib/home-stack-deploy`:

| | Written by | Holds |
|---|---|---|
| `apps/<name>.json` | dashboard | the web apps added |
| `phone-apps/<name>.*` | dashboard | the phone apps added |
| `requests/<name>` | dashboard, `scripts/pre-push` | "do it now"; `look` only asks for a run |
| `power/` | dashboard | a request to shut the Pi down (`scripts/power.sh`) |
| `status.json`, `logs/` | script | where each repo stands, and what happened |
| `generated/` | script | the apps' compose file, nginx routes and icons, and the names of the shared folders |

### Install

Once, from the dashboard's folder on the Pi:

```sh
sudo scripts/install-deploy-timer.sh
```

It runs deploys as the user who owns the repos, who must be in the `docker` group, and prints two lines for the dashboard's `.env`. Run it again after pulling a version that adds a unit.

So a push deploys as soon as its CI passes, not at the timer's next look, give the computer you push from the Pi's address and each repo the hook that tells it (`scripts/pre-push`):

```sh
git config --global homestack.pi <user>@<pi>
ln -s ~/homestack/dashboard/scripts/pre-push .git/hooks/
```

`DEPLOY_GITHUB_TOKEN` in the same `.env` lifts GitHub's limit of 60 requests an hour and shows private repos. Make a fine-grained token with read-only **Contents**, **Actions** and **Metadata**, and use it for nothing else: it sits in a web-facing container. The Pi clones private repos with the GitHub credential git already has.

### By hand

```sh
journalctl -u home-stack-deploy -f              # watch deploys
sudo systemctl start home-stack-deploy          # check now
sudo systemctl stop home-stack-deploy.timer home-stack-deploy.path     # pause; start to resume
```

A change to `deploy.sh` deploys like any other: git puts a new file in place of the old one, so the run that pulls it finishes on the old one.

### Why this way

- **Images are built by CI** because building was the heaviest thing the Pi did. What runs is what CI tested, from a clean checkout, and a rollback is a download.
- **The Pi polls** because GitHub advises against self-hosted runners on public repos: a stranger's pull request could run code on it.
- **The images are public**, like most of the repos. Only pushes to the deploy branch publish one, with the workflow's own short-lived token.

## Backups

Every night at 03:30 the Pi sends an encrypted snapshot of the home stack to a Google Cloud Storage bucket with [restic](https://restic.net). It's encrypted on the Pi, so the bucket never holds anything readable. Seven daily, four weekly and six monthly snapshots are kept.

### What's in it

Data is found by convention, so a new app is covered without editing anything: every app keeps its data in `<repo>/instance/`, ignored by git, and the dashboard in `data/` ([APPS.md](APPS.md#the-contract), rule 7).

| What | Where on the Pi |
|---|---|
| Each app's data | `<repo>/instance/`, and the dashboard's `data/` |
| Every SQLite database in those folders | copied while the app runs and checked, then stored as `db/<app>.db` in place of the live file. A corrupt one stops the backup |
| Each app's private settings | `<repo>/.env` |
| Apps on other devices | `data/devices/<device>/<app>.tar`, which the device sends every 6 hours ([APPS.md](APPS.md#apps-on-a-device)) |
| The phone apps' signing keys | `~/keys/`: without them, phones refuse every update |
| Books and music | wherever the dashboard's `.env` points: `FOLDER_BOOKS`, `FOLDER_MUSIC` ([APPS.md](APPS.md#homestacktoml)) |

**Left out:** comics, by choice; folders named `cache`, `thumbs` or `covers`, and the phone apps' APKs, which can all be made or fetched again.

### Checking on it

**Monitor → Backups** shows the last run's state, when it ran, how many snapshots are kept and the space they take. The state is healthy, running, failed, cut off (it stopped before it finished), stale (older than 36 hours) or late (another device hasn't sent its data for a day). Under it is every app, with when its data was last saved, or sent to the Pi if it runs on another device. The script writes that status to `/var/lib/home-stack-backup-status/`, which the dashboard reads; it never holds the bucket's credentials.

On the Pi:

```sh
systemctl list-timers restic-backup.timer      # when it runs next
journalctl -u restic-backup -n 50              # the last run's log
sudo systemctl start restic-backup             # run it now
```

To use `restic` itself, open a root shell with its settings loaded:

```sh
sudo bash
set -a; . /etc/restic/home-stack.env; set +a
restic snapshots
restic check --read-data-subset=5%             # verify the bucket, reading a sample back
```

`RUN_CHECK=1` in that file checks the repository's structure after every backup.

### Restoring

Restores go to a scratch folder, never over the live stack. From the dashboard's folder:

```sh
sudo scripts/restic-restore.sh --list
sudo scripts/restic-restore.sh                        # the latest, into /var/tmp/restore
sudo scripts/restic-restore.sh --snapshot ab12cd34    # another one
sudo scripts/restic-restore.sh --db library           # one database
```

#### One database

Stop the app first, and remove the files SQLite keeps beside the old database, or it may apply them to the restored one.

```sh
docker compose stop library
sudo find /var/tmp/restore -name library.db           # where it was restored to
sudo rm -f ../library/instance/library.db-wal ../library/instance/library.db-shm
sudo cp <that path> ../library/instance/library.db
sudo chown 10001:10001 ../library/instance/library.db
docker compose start library
```

#### An app on another device

Stop the app there, unpack its tar in the app's folder, and start it again.

#### A new Pi

Two things aren't in the bucket and must come from your own offline copy: the **restic password** and the **Google service account key**.

1. Clone the repos side by side, and follow [Setting up backups](#setting-up-backups) with the saved password and key. Skip `restic init`.
2. Restore the latest snapshot.
3. Copy the databases, data folders, `.env` files, `~/keys`, books and music into place, and give the data to the apps: `sudo chown -R 10001:10001 <repo>/instance`.
4. Install the [deploy script](#install) and start the stack.

### Setting up backups

1. **Install restic:** `sudo apt install restic` (0.14 or later).
2. **Make a bucket**, and a service account that can reach only that bucket:

   ```sh
   gcloud storage buckets create gs://BUCKET --uniform-bucket-level-access
   gcloud iam service-accounts create restic-home
   gcloud storage buckets add-iam-policy-binding gs://BUCKET \
     --member="serviceAccount:restic-home@PROJECT.iam.gserviceaccount.com" --role=roles/storage.objectAdmin
   gcloud iam service-accounts keys create gcs-sa.json \
     --iam-account=restic-home@PROJECT.iam.gserviceaccount.com
   ```

   Leave the bucket's object versioning off: restic keeps its own history.
3. **Put the credentials in place**, readable only by root:

   ```sh
   sudo mkdir -p /etc/restic
   sudo mv gcs-sa.json /etc/restic/
   openssl rand -base64 32 | sudo tee /etc/restic/password >/dev/null
   sudo cp scripts/restic-backup.env.example /etc/restic/home-stack.env
   sudo nano /etc/restic/home-stack.env                # the bucket, the project, the retention
   sudo chmod 600 /etc/restic/*
   ```

   **Keep a copy of the password and the key somewhere else.** Without the password the backups can't be read, and there's no reset.
4. **Create the repository**, in a root shell as above: `restic init`.
5. **Schedule it.** Set `ExecStart=` in `restic-backup.service` to where the dashboard is, then:

   ```sh
   sudo cp scripts/systemd/restic-backup.* /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now restic-backup.timer
   sudo systemctl start restic-backup
   ```
