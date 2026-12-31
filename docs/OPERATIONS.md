# Operations

How the Pi deploys and backs up the stack, and what to do by hand.

## Deploys

```
push ──► CI tests it, builds ghcr.io/<owner>/<repo>:<commit>
Pi, every 5 min: new commit that passed CI? ──► pull the image ──► start it ──► healthy? keep : roll back
```

A systemd timer runs `scripts/deploy.sh` every 5 minutes, and at once when **Deploy now** or the pre-push hook asks. For each app it fetches the deploy branch, waits up to 10 minutes for CI (`scripts/ci.py`), fast-forwards, renders the container and route from `homestack.toml` (`scripts/stack_render.py`), pulls the image and restarts that service. If the health check fails, the previous commit runs again. A dashboard commit also applies `docker-compose.yml`, reloads nginx and restarts the MCP server.

- A repo with local edits, or a branch that has diverged from GitHub, is skipped. **Never force-push a deploy branch.**
- Migrations run when a container starts.
- States, per repo in `status.json`: `waiting-for-ci`, `no-ci`, `ci-failed`, `deploying`, `live`, `failed`, `rolled-back`, `rollback-failed`.

The dashboard and the script meet only in `/var/lib/home-stack-deploy`: `apps/` and `phone-apps/` (what was added), `requests/` (run now), `power/` (shut down), `status.json` and `logs/`, and `generated/` (compose file, nginx routes, icons).

### Install

```sh
sudo scripts/install-deploy-timer.sh              # once, on the Pi; again after a version adds a unit
git config --global homestack.pi <user>@<pi>      # on the machine you push from
ln -s ~/homestack/dashboard/scripts/pre-push .git/hooks/
```

`DEPLOY_GITHUB_TOKEN` in the dashboard's `.env` lifts GitHub's rate limit and shows private repos: a fine-grained token with read-only Contents, Actions and Metadata, used for nothing else.

```sh
journalctl -u home-stack-deploy -f                # watch
sudo systemctl start home-stack-deploy            # run now
sudo systemctl stop home-stack-deploy.timer home-stack-deploy.path   # pause
```

## Backups

Every night at 03:30, restic sends an encrypted snapshot to a Google Cloud Storage bucket. It keeps 7 daily, 4 weekly and 6 monthly.

| What | Where on the Pi |
|---|---|
| Each app's data | `<repo>/instance/`, and the dashboard's `data/` |
| SQLite databases | copied live and checked, stored as `db/<app>.db`. A corrupt one stops the backup |
| Private settings | `<repo>/.env` |
| Apps on other devices | `data/devices/<device>/<app>.tar`, sent every 6 hours |
| Phone app signing keys | `~/keys/`: without them phones refuse every update |
| Books and music | `FOLDER_BOOKS`, `FOLDER_MUSIC` |

Left out: comics, folders named `cache`, `thumbs` or `covers`, and APKs. **Monitor → Backups** shows the last run and each app's last save.

```sh
journalctl -u restic-backup -n 50                 # the last run
sudo systemctl start restic-backup                # run now
sudo bash -c 'set -a; . /etc/restic/home-stack.env; restic snapshots'
```

### Restoring

Restores go to a scratch folder, never over the live stack:

```sh
sudo scripts/restic-restore.sh                    # the latest, into /var/tmp/restore
sudo scripts/restic-restore.sh --list | --snapshot ab12cd34 | --db library
```

One database: stop the app, delete its `-wal` and `-shm` files, copy the restored `.db` in, `chown 10001:10001`, start it. An app on another device: stop it, unpack its tar in its folder, start it.

A new Pi needs two things that aren't in the bucket, from your own offline copy: the **restic password** and the **service account key**. Clone the repos side by side, set up backups as below (skip `restic init`), restore, copy everything into place, `chown -R 10001:10001 <repo>/instance`, then install the deploy script.

### Setting up backups

1. `sudo apt install restic` (0.14+).
2. Make a bucket (versioning off) and a service account that can reach only it, with `roles/storage.objectAdmin`, and download its key.
3. Put the key, a password (`openssl rand -base64 32`) and `scripts/restic-backup.env.example` (as `home-stack.env`, filled in) in `/etc/restic/`, `chmod 600`. **Keep a copy of the password and key elsewhere**: there's no reset.
4. `restic init`, from a root shell with the env loaded.
5. Set `ExecStart=` in `scripts/systemd/restic-backup.service`, copy both units to `/etc/systemd/system/`, then `sudo systemctl enable --now restic-backup.timer`.
