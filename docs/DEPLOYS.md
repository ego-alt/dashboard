# Deploys

How a commit reaches the Pi.

```
push ──► GitHub: CI tests it, then builds its image ──► ghcr.io/<owner>/<repo>:<commit>
                                                                  │
Pi, every 5 min: new commit? passed CI? ──► pull the image ──► start it ──► healthy? keep : roll back
```

The Pi pulls; nothing pushes to it. A systemd timer runs `scripts/deploy.sh` every 5 minutes, and a path unit runs it at once when **Deploy now** asks. The repos sit side by side in one folder. For the dashboard and each app added in the Deploy tab, the script:

1. **Fetches** the deploy branch: the repo's default when the app was added.
2. **Stops** unless there's a new commit whose CI passed (`scripts/ci.py`, the rule the Deploy tab uses too). It also goes on if the container runs another commit's image, or Deploy now asked.
3. **Fast-forwards**, makes the app's container and route again from its `homestack.toml` (`scripts/stack_render.py`), pulls the commit's image and restarts that one service. With no image published, it builds it there.
4. **Waits** for the health check. If it fails, the commit before runs again, and the bad one isn't tried until a newer one lands. A rollback that doesn't start either is tried again every 30 minutes.

- **A dashboard commit** carries the whole stack: it also applies `docker-compose.yml`, reloads nginx, and restarts the MCP server. A broken MCP server never rolls the dashboard back.
- **Hand-made changes are safe.** A repo with local edits, or a branch that has diverged from GitHub, is skipped. So never force-push a deploy branch.
- **An app whose shared folder is missing** gets no container, and the others aren't affected.
- **Migrations** run when a container starts.
- **nginx** is started at the end of every run if it's found stopped.

## States

Each repo's state is in `status.json`, with the commit it's about: `waiting-for-ci`, `no-ci`, `ci-failed`, `deploying`, `live`, `failed` (a first deploy that didn't start), `rolled-back` or `rollback-failed`. The Deploy tab shows it while it's about GitHub's newest commit, and otherwise what GitHub says of the newer one.

## The shared folder

The dashboard and the script meet only in `/var/lib/home-stack-deploy`:

| | Written by | Holds |
|---|---|---|
| `apps/<name>.json` | dashboard | the web apps added |
| `phone-apps/<name>.*` | dashboard | the phone apps added |
| `requests/<name>` | dashboard | "do it now" |
| `power/` | dashboard | a request to shut the Pi down (`scripts/power.sh`) |
| `status.json`, `logs/` | script | where each repo stands, and what happened |
| `generated/` | script | the apps' compose file, nginx routes and icons, and the names of the shared folders |

## Install

Once, from the dashboard's folder on the Pi:

```sh
sudo scripts/install-deploy-timer.sh
```

It runs deploys as the user who owns the repos, who must be in the `docker` group, and prints two lines for the dashboard's `.env`. Run it again after pulling a version that adds a unit.

`DEPLOY_GITHUB_TOKEN` in the same `.env` lifts GitHub's limit of 60 requests an hour and shows private repos. Make a fine-grained token with read-only **Contents**, **Actions** and **Metadata**, and use it for nothing else: it sits in a web-facing container. The Pi clones private repos with the GitHub credential git already has.

## Operating

```sh
journalctl -u home-stack-deploy -f              # watch deploys
sudo systemctl start home-stack-deploy          # check now
sudo systemctl stop home-stack-deploy.timer home-stack-deploy.path     # pause; start to resume
```

A change to `deploy.sh` is rolled out by hand, with the timer and path stopped: bash reads a script as it runs, so a run that pulled a new one would carry on partway into it. Pull the dashboard yourself, then start `home-stack-deploy`.

## Why this way

- **Images are built by CI** because building was the heaviest thing the Pi did. What runs is what CI tested, from a clean checkout, and a rollback is a download.
- **The Pi polls** because GitHub advises against self-hosted runners on public repos: a stranger's pull request could run code on it.
- **The images are public**, like most of the repos. Only pushes to the deploy branch publish one, with the workflow's own short-lived token.
