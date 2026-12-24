# Dashboard roadmap

What's left to do for the dashboard, the stack around it and the MCP server.

**One framework for every device** ([ECOSYSTEM.md](ECOSYSTEM.md)), in order
1. **Splash in git**, so it can be deployed like the rest.
2. **Safe deploys on a Mac**: wait for the checks, test its health after the restart, roll back.
3. **An address book**, starting with the model's address and settings.
4. **The Pi under the same agent** as every other device.
5. **Tailscale**: device names instead of IP addresses, and access by role.
6. **A third device**, added with one command, to test it all.

**Apps and the stack** ([the contract](APPS.md#the-contract))
- **Tapes lets anyone in when it runs on its own.** Without `AUTH_PROXY_HEADER` there's one local user and no sign-in.
- **Which apps each person may open**, decided in `/auth/verify`, which already knows which app a request is for.
- **The backup has its own copy of where books and music are** (`/etc/restic/home-stack.env`). It could read the stack's `FOLDER_*` settings.
- **Add an app to a device from the dashboard**, once there's something to run there that isn't set up by hand.

**Security**
- **What yt-dlp follows.** Tapes checks a link before queueing it (`netguard.py`), but not what that page leads to, nor a host that resolves differently a moment later.
- **API tokens never expire and can do everything.** An optional expiry and a read-only kind.
- **One playlist link can queue 500 rips.** Cap it around 100, and say so.

**MCP**
- **More tools from endpoints that exist:** mark episodes played or hidden, see the calendar's photos and receipts, answer Dispatch's question.
- **A book recap**: a chapter's text, stopping at your bookmark. Needs a Library endpoint.
- **"Finished in 2026" by the day you finished**, not the day you last opened the book. Library would record it.
- **A "no notes" connection**, if diary text shouldn't reach a model vendor.

**Capture** ([its rules](APPS.md#capture))
- **A recordings app**: upload from Capture, list, play, trash.
- **Transcription on the Mac mini** (Whisper large-v3-turbo through MLX, SenseVoice for mixed Cantonese and English), with speakers to rename and merge, and search.
- **Apps say what they accept** in `homestack.toml`, and Capture uploads to them, retrying until each confirms.

**Pages**
- Placeholder lines while a card loads, instead of "Loading…".
- Keyboard shortcuts like the other apps' (`?` for the list).
- The add-user form shows its rules and checks them as you type.
- A favicon of its own, and each page's name in the tab.

## Decided against

- **Push alerts**, for the stack or any app. Monitor is where a down service shows.
- **A trusted certificate for the everyday address.** The stack is reached by IP address, which no public certificate covers. Tailscale's HTTPS address is there for installing apps on a phone.
