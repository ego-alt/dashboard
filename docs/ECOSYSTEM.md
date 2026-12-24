# Ecosystem

How the home's machines and apps fit together, and the rules for adding more. What runs today is in the [README](../README.md#architecture); this is the design it's moving to.

## The shape

One centre with spokes: a **control plane** and an **agent** on each machine, the standard design for running apps on several computers.

```
        phone · browser · assistant
                   │
                  HUB
     sign-in · dashboard · deploys · backups
          ▲        ▲        ▲
          │        │        │      each device calls the hub
        Pi       Mac mini    next one
       (apps)   (大鵰, models)
```

There are three concepts:

- **Hub**: the front door and the record of what runs where. It's a role, not a machine. The Pi has it because it's always on; another machine could take it over from a backup.
- **Device**: a name, its resources and the apps put on it. The Pi is one too, besides being the hub.
- **App**: a repo with a `homestack.toml`. It names what it needs, never a machine.

## Rules

1. **Devices call the hub, never the reverse.** A new one opens no ports to it and needs only a key.
2. **Every device runs the same agent.** Only the last step differs: Docker on Linux, launchd on a Mac.
3. **Every app ships the same way.** Its checks pass, it deploys, its health is checked, and it rolls back if that fails.
4. **People place apps.** An app stays on the device it was given to. The dashboard shows what each device has to spare and moves nothing. Moving one means restoring its backup elsewhere.
5. **Addresses come from the hub.** Apps look up what they use, like the model, by name.
6. **Control goes through the hub; heavy traffic needn't.** An app calls the model directly. If the hub is down, the front door is too, but what runs on other devices keeps working.
7. **Tailscale is the network, not the sign-in.** Devices are reached by name, not IP address, and its access rules go by role.

## What's standard and what's ours

| Part | Usual name | Done by |
|---|---|---|
| Hub and devices | control plane and agents | the dashboard, `device/reporter.py` |
| One front door | reverse proxy, single sign-on | nginx, the dashboard |
| `homestack.toml` | declarative manifest | ours |
| Push, checks, deploy | continuous deployment | GitHub Actions, `scripts/deploy.sh` |
| Running apps | process supervision | Docker, launchd |
| Network | mesh VPN | Tailscale |
| Backups | | restic |
| Address book | service discovery | not built |

We write only the glue between standard parts. Scheduling, failover and clustering are never built here: if they're needed, or there are several more Linux servers, move to a tool that has them.

- **Komodo** is the closest to this design, but it's built around Docker, and containers on a Mac can't use its GPU, which the models need.
- **Nomad** also runs programs without containers, but it's mainly a scheduler.
- **Kubernetes** solves failover across many servers, and would be more work than the apps.

## Where it falls short today

| Rule | Now |
|---|---|
| The same agent everywhere | The Pi has its own deploy script and is watched through Docker; other devices run the reporter |
| The same deploys everywhere | On a Mac, **Deploy now** doesn't wait for checks, test health or roll back |
| Addresses from the hub | Each app's `.env` holds the model's IP address |

The steps to close these, in order, are in the [roadmap](roadmap.md).
