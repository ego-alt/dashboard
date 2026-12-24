# Devices

The Pi runs the stack. Any other macOS or Linux machine can join as a device: it shows on Monitor with its load and what runs on it, and on a Mac its apps can be managed from the dashboard.

## How it works

Each device runs [`device/reporter.py`](../device/reporter.py): one file, no dependencies, Python 3.9 or later. The dashboard never connects to a device. The reporter calls the dashboard:

| | |
|---|---|
| Every minute | posts its CPU, memory and disk, whether its apps answer, and its model server's calls |
| All the time | keeps asking for work, so a Logs or Restart from the dashboard reaches it at once |
| Every 6 hours | sends the data its apps want backed up |

Its key is good for those three things only, and it does only what an app's own file allows. After three minutes without a report, the device shows as offline.

## Adding one

**Monitor → Add a device** gives a key, shown once, and the command to run there. It installs a service that starts at boot. The options:

| | |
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
health = "http://127.0.0.1:8080"
service = "local.dadiaochat"              # its launchd label: allows Restart
log = "~/Library/Logs/dadiao/server.log"  # allows Logs
backup = ["chats", "data/*.db"]           # what to send to the Pi
```

- **Restart** stops the app and launchd starts it again, so it needs no password. It can't start one that's off.
- **Deploy** is offered when the folder is a git clone of one of the owner's repos. **Deploy now** pulls the branch and restarts the app; if there are commits that aren't on GitHub, it stops and says so. Nothing deploys there on its own.
- **Backup**: databases are copied the way SQLite does it, and checked, before they're sent. They're kept in the dashboard's `data/devices/`, where the nightly backup finds them ([BACKUPS.md](BACKUPS.md)).

## Counting model calls

Monitor → Models takes its totals from the model server's log, which doesn't say who called. Apps report their own calls to `/models/calls`: those using `llm-caller` do it by themselves, others post after each answer. Calls no app reported, including all those from before apps began reporting, show as `other`. Claude's prices for the comparison are in `src/routes/models.rs`, with the date they were read.
