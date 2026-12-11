# Dashboard roadmap

What's left to do for the dashboard, the stack around it and the MCP server. The audits it came from (October 2026) are in git history; everything else from them is done.

No push alerts, for the stack or any app: decided in December 2026. The Monitor page is where a down service shows.

A trusted Tailscale certificate was tried and reverted in October 2026: the stack is reached by IP address, which no public certificate can cover, and the ts.net name is too clunky to use instead.

**The stack contract** ([APPS.md](APPS.md#the-contract))
- **Tapes doesn't fail safe on its own.** Without `AUTH_PROXY_HEADER` it lets anyone in as one local user. (Situation refuses requests without the stack's secret since December 2026.)
- **Which apps each user may open,** decided in `/auth/verify` (it already knows which app a request is for), so the apps never need to know.

**Security**
- **What yt-dlp follows.** Tapes checks a rip's link before queueing it (`netguard.py`), but yt-dlp fetches what that page leads to itself; and a host that resolves differently between the check and the fetch (DNS rebinding) isn't caught.
- **API tokens never expire and can do everything.** Add an optional expiry and a read-only scope, and link Settings to `/oauth/connections`.
- **One call can queue up to 500 rips** (a playlist link). Cap it per call, around 100, and say so.

**MCP**
- **List the trash,** so "bring back what I deleted" can find it: `GET /events/trash`, `/api/tracks/trash`, `/books/trash` and three list tools.
- **More tools from endpoints that exist:** fetch or mark a podcast episode played, reorder a tape, calendar photos and their captions (read-only).
- **Add many songs to a tape in one call** (the endpoint takes one `track_id`), and add a book from a link (with a host check like Tapes' `netguard.py`).
- **A "no notes" read mode** per connection, if diary text shouldn't reach a model vendor.
- Not rechecked since the October audit: removing a tag from its last book may leave the tag offered in autocomplete.

**Capture** ([capture.md](capture.md))
- **A recordings app** on the stack: upload from Capture, list, play, trash, backups (recordings can't be fetched again).
- **Transcription on the Mac mini**, once it's set up: the final transcript with speakers, then rename, merge and reassign speakers, and search.
- **Apps declare what they accept** in `homestack.toml`, and Capture's outbox uploads to them until each confirms.

**Feel**
- **Loading skeletons**: each card drawn straight away with placeholder lines, instead of "Loading…".
- **Keyboard shortcuts** like the other apps: `g s` / `g m` / `g u` to switch pages, `r` refresh, `l` live, `?` for the list.

**Copy**
- The backup card: `241s` → `4 min 1 s`, and the time of day next to "9 h ago".
- Service descriptions in `docker-compose.yml` labels are out of date ("Mood tracker + events" for what is now a diary).
- Add-user form: show the rules (username characters, 8+ character password) and check them as you type.

**Users**
- Run `scripts/sync_household_users.py` automatically after adding or deleting someone, rather than by hand (apps already create accounts on first visit, so this is only about having them ready).

**Blueprint look** (set aside for now)
- One vocabulary everywhere: small monospace annotation labels, title-block card headings, corner ticks on every card, the Login page on the grid.
- Status colours as tokens (`--color-ok`, `--color-warn`) instead of Tailwind's green, amber and red.
- A real favicon (it's still Vite's) and per-page tab titles ("Monitor · Home").
