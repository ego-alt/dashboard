# homehub-mcp

A [Model Context Protocol](https://modelcontextprotocol.io) server for the home
stack. It lets any MCP-capable assistant use the **calendar**, **tapes**
(music), **library** and **situation** (news) as you: Claude, ChatGPT, Gemini, Cursor, VS Code, or a
local model in LM Studio, Goose or Open WebUI.

> "Log dinner with Sam on Friday at 7:30", "how was my mood in March?",
> "download this album and put it on Road trip", "do I own *Piranesi*?"

It speaks the open Model Context Protocol, so nothing in it is tied to one
vendor. Open items are in the dashboard's [roadmap](../docs/roadmap.md).

## Two ways to connect

| | **Local (stdio)** | **Remote (HTTP + OAuth)** |
|---|---|---|
| Runs | on your laptop, launched by the client | in the `mcp` container on the Pi |
| Reaches the apps | through nginx, with your API token | directly on the compose network |
| You sign in with | a dashboard API token | the dashboard login, in the browser |
| Good for | Claude Desktop / Code, Cursor, VS Code, Gemini CLI, local models | clients that take a URL; anything on the LAN |

### Local (stdio)

1. Make an API token: dashboard → **Settings → API tokens**. It is shown once.
2. Tell your client to launch the server. For Claude Desktop, add this to
   `claude_desktop_config.json`. GUI apps don't see your shell's PATH, so give
   `uv` as a full path (`which uv`):

   ```json
   {
     "mcpServers": {
       "homehub": {
         "command": "/Users/you/.local/bin/uv",
         "args": ["run", "--directory", "/path/to/dashboard/mcp", "homehub-mcp"],
         "env": {
           "HOMEHUB_URL": "https://home.local",
           "HOMEHUB_TOKEN": "<the token>",
           "HOMEHUB_CA": "/path/to/dashboard/tls/home.crt"
         }
       }
     }
   }
   ```

   Other clients use the same command and env:
   - **Claude Code:**
     `claude mcp add homehub -e HOMEHUB_URL=… -e HOMEHUB_TOKEN=… -e HOMEHUB_CA=… -- uv run --directory /path/to/dashboard/mcp homehub-mcp`
   - **Cursor:** `~/.cursor/mcp.json`, same shape as above.
   - **Gemini CLI:** `~/.gemini/settings.json`, under `mcpServers`.
   - **VS Code:** `.vscode/mcp.json`, under `servers` with `"type": "stdio"`.

   These formats change, so check each client's docs.

`HOMEHUB_CA` is the home's self-signed certificate. Set it to `0` to skip
verification, but only on a network you trust.

### Remote (streamable HTTP)

Point the client at **`https://home.local/mcp`**. A client that speaks MCP OAuth
(Claude Code: `claude mcp add --transport http homehub https://home.local/mcp`)
then does the following:

1. It registers itself and opens the dashboard login in your browser.
2. It shows **Allow … to use your home apps?** You approve.
3. It gets a 1-hour access token that refreshes on its own.

A client that only takes a static header can send
`Authorization: Bearer <dashboard API token>` instead.

You can see and disconnect apps, and their recent activity, at
**`https://home.local/oauth/connections`**.

Two caveats:

- **TLS.** Remote clients check the certificate. Node-based clients (Claude
  Code, Cursor, VS Code) accept the home's self-signed cert with
  `NODE_EXTRA_CA_CERTS=/path/to/home.crt`. Others need a trusted cert (e.g.
  Tailscale's) or stdio.
- **Cloud clients** (claude.ai connectors, ChatGPT) connect from the vendor's
  servers, so they can't reach `home.local`: the stack stays on the LAN and
  Tailscale, for desktop and local clients. Over Tailscale, set
  `MCP_PUBLIC_URL` to the Pi's MagicDNS name, so the OAuth issuer matches the
  address clients use.

## Tools

The calendar's private day marker is left out on purpose: it is never read, shown or set.

| Area | Tools |
|---|---|
| Calendar | `calendar_list` · `calendar_search` · `calendar_get_entry` · `calendar_create_entry` · `calendar_update_entry` · `calendar_update_day` · `calendar_stats` |
| Songs | `tapes_search` · `tapes_update_tracks` · `tapes_rename` · `tapes_listening_stats` · `tapes_now_playing` |
| Playlists | `tapes_list_playlists` · `tapes_get_playlist` · `tapes_create_playlist` · `tapes_update_playlist` |
| Getting music | `tapes_download` · `tapes_list_downloads` · `tapes_search_youtube` |
| Podcasts | `tapes_list_podcasts` · `tapes_get_podcast` · `tapes_add_podcast` |
| Books | `library_search_books` · `library_list_books` · `library_get_book` · `library_update_books` · `library_set_cover` · `library_import_books` · `library_list_tags` · `library_download_book` · `library_list_downloads` · `library_update_downloads` |
| Comics | `library_list_comics` · `library_get_series` · `library_update_comics` · `library_download_comic` · `library_import_comics` |
| Situation | `situation_news` · `situation_dispatch` · `situation_country` |
| The web | `web_search` · `web_read_page` · `web_open` · `web_fetch_file` |
| The stack | `homehub_status` · `homehub_usage` · `homehub_logs` |
| General | `current_time` · `view_images` |

Each tool has one job, and the names follow one grammar: `list_` a collection,
`get_` one thing in full, `search_` by words, `create_`/`add_` something new,
`update_` what exists. Date ranges are always `from_date`/`to_date`, days at
home. Ids in results always say what they are (`entry #7`, `track #12`,
`series #3`).

- **Calendar:** `calendar_list` reads a day or a range: each day's mood and note,
  and the entries. `calendar_update_day` sets a day's mood and adds to or
  replaces its note. Moments are handled by the entry tools (`kind`, `parent_id`).
- **Songs:** `tapes_search` finds songs (with track ids), or artists and albums
  (with the exact names `tapes_rename` needs). `tapes_update_tracks` changes the
  songs you list; `tapes_rename` renames an artist or album everywhere. Anything
  about plays (most played, this year, a year in review) is
  `tapes_listening_stats`.
- **Playlists:** `tapes_update_playlist` renames, adds, removes and reorders in
  one call, and reports anything it couldn't do instead of stopping halfway.
- **Getting music:** `tapes_search_youtube` and `tapes_download` take a list, for
  one song or many (20 searches or 50 links a call), and report on each item.
  `tapes_download` can put what it rips on one of your playlists.
- **Podcasts:** `tapes_get_podcast` with `show_id` 0 lists loose episodes.
- **Books:** `library_search_books` finds particular books, many at once, each as
  'Title | Author';
  `library_list_books` browses by status, an exact tag, words, when you last
  read them ("what did I read in 2026") and when they were added ("what's new this week"). `library_update_books` tags, untags or
  sets the status of many books at once. `library_set_cover` gives books new
  covers ('filename | picture') from a link (or, in local mode, a file), saved inside its EPUB.
  `library_import_books` shelves EPUBs you
  already have: in local mode a path, a pattern like `*.epub`, or a bare name
  looked up in Downloads; in either mode a public `https://` link (private
  addresses are refused).
  `library_download_book` asks the home server to get books it doesn't have: they
  go on the wanted list, and the library's worker searches the indexers,
  downloads the best EPUBs and shelves them. `library_list_downloads` shows what's
  downloading, still wanted, or needing attention, and `library_update_downloads`
  stops getting any of it (books or comics) or retries a download with another file.
- **Comics:** `library_update_comics` marks runs of issues read or unread ('1-12').
  `library_download_comic` follows a series and asks for issues of it: a run, some,
  every missing one or those still to come. The library's worker finds and shelves
  them. When several series share the name it lists them with ids to choose by.
  `library_import_comics` shelves comic files you already have: in local mode a
  path, a pattern like `*.cbz`, or a bare name looked up in Downloads; in either
  mode a public `https://` link. It files each under the series its name gives (or
  one you name), making that series if the library doesn't have it, and skips an
  issue you already have unless told to replace it.
- **Situation:** read-only: the news as it stands, a day's Dispatch, and one
  country's card with its stories.
- **The web:** `web_search` asks the stack's SearXNG; `web_read_page` gives a public
  page's text, in parts, opening it in the browser if it's empty without its scripts. `web_open` lists a page's links and controls, or those a
  selector picks. `web_fetch_file` downloads a file from its link or from the page
  that offers it, into the library (EPUB) or Downloads (local mode). For links that
  scripts add, both open the page in a headless Chromium if there's one at
  `HOMEHUB_BROWSER` (default `~/.local/share/homehub/chrome-headless-shell/chrome-headless-shell`).
  If no link is a file, `web_fetch_file` also looks for file addresses in the page's script data.
  Private addresses are refused, in the browser too.
- **The stack** (admins, and only to look): `homehub_status` says how every machine
  is doing: its load, its apps and what's deployed, the running model and the last
  backup. `homehub_usage` says what the models were used for, by app, and which
  tools fail and why. `homehub_logs` gives the end of one app's log, without
  passwords and keys. None can restart or deploy anything, because an assistant
  also reads pages written by strangers.

Tools that belong to no app have no prefix. `current_time` gives today's date and
time at home, for models that don't know it. `view_images` lets the model look at
pictures, shrunk: from a public link, the Downloads folder (local mode) or a
book's cover in the library.

**There are no delete tools.** Deleting stays with you, in the apps. Text the
model reads, such as podcast titles from RSS feeds or YouTube metadata, comes
from strangers, so an instruction planted there must not be able to remove
anything.

### Why the tools look the way they do

The aim is to work across models, including weak local tool-callers:

- **Tools only.** No resources or prompts, which many clients ignore.
- **Flat schemas.** There is no `anyOf`, `oneOf` or `null` anywhere. Optional
  text defaults to `''` and optional numbers to `0`.
- **Plain formats.** Dates are `YYYY-MM-DD` and times are 24-hour `HH:MM`.
  Moods are an enum.
- **Short text results** with ids inline.
- **Lists over loops.** Tools that change things take lists where it helps
  (filenames, track ids), so a small model makes one call, not fifty.
- **App errors pass through verbatim** ("The end is before the start."), so the
  model can fix its call.

## How it works

**Who it acts as.** Every request resolves to one dashboard user. In the
container, the server calls the apps directly on the compose network with
`X-Forwarded-User: <username>`, as nginx does after its sign-in check. It never
forwards the client's token to the apps (the MCP spec forbids "token
passthrough"), and a token minted for the MCP server is only accepted by it.
Over stdio it can't reach the compose network, so it calls the apps through
nginx with your own API token, which `/auth/verify` accepts.

**Remote sign-in** is the standard MCP authorization flow:
- `/mcp` answers `401` pointing to `/.well-known/oauth-protected-resource/mcp`
  and `/.well-known/oauth-authorization-server`.
- The `mcp` container is the authorization server (`/register`, `/authorize`,
  `/token`, `/revoke`), PKCE S256 only. Plain `http` redirect URIs are allowed
  only to localhost; app schemes (`cursor://`) are fine.
- The dashboard stays the identity source. `/authorize` sends the browser to
  `/oauth/consent`, which asks the dashboard who is signed in (and sends you
  through the normal login if needed). Arriving from another
  site, the browser withholds the `SameSite=strict` cookie, so the page reloads
  itself once, same-site. It shows the client's name and where it will
  redirect, has a CSRF token and can't be framed. Only approve connections you
  started yourself: anyone on the network can register a client called
  "Claude".
- Codes are single-use and live 5 minutes; access tokens live 1 hour; refresh
  tokens 30 days, and rotate. All are stored as SHA-256 hashes. Unused
  registrations are pruned after 7 days. nginx limits the OAuth endpoints to 20
  requests a minute per IP.
- A dashboard API token is also accepted as the bearer, checked with
  `/auth/verify` and cached for 60 seconds.

**Activity.** Every tool call through the HTTP server is logged in the
container's SQLite (user, client, tool, trimmed arguments, success or error)
and kept 90 days. Calls in local (stdio) mode go straight to the apps and
aren't logged there; the dashboard's API tokens page shows when each token was
last used.
`/oauth/connections` shows your connected apps, when each was last used, and
recent activity, with **Disconnect** to end a grant.

**What reaches the model.** Notes, people and places go to whichever model the
client uses. So does text you didn't write: podcast titles from RSS feeds,
track titles from YouTube, book metadata from EPUBs. An instruction planted
there can't delete anything (there are no delete tools), and the activity log
shows what ran.

## Configuration

| Variable | Mode | Default |
|---|---|---|
| `HOMEHUB_URL`, `HOMEHUB_TOKEN`, `HOMEHUB_CA` | stdio | (none) |
| `HOMEHUB_DOWNLOADS` | stdio | `~/Downloads`: where `library_import_books` and `library_import_comics` look for a bare file name |
| `MCP_PUBLIC_URL` | http | (required) How clients reach nginx; sets the OAuth issuer. |
| `DASHBOARD_URL` | http | `http://dashboard:8000` |
| `CALENDAR_URL`, `TAPES_URL`, `LIBRARY_URL`, `SITUATION_URL`, `SEARXNG_URL` | http | the compose service names |
| `INTERNAL_AUTH_SECRET` | http | (none) Sent as `X-Internal-Auth`, without which the apps ignore `X-Forwarded-User`. |
| `MCP_DB` | http | `/data/mcp.db` (OAuth grants + activity log) |
| `TZ` | both | `Europe/London`. Calendar times are local. |

## Development

```sh
cd mcp
uv sync --all-groups
uv run pytest -q             # fakes for the apps and the dashboard; no services needed
uvx ruff@0.9.7 check .
uv run homehub-mcp --http    # needs MCP_PUBLIC_URL; serves :8100
```

The tests drive the real HTTP app: discovery, registration, consent with
CSRF, PKCE, single-use codes, refresh rotation, revocation, API-token
fallback, audit. They also run every tool's own logic against fake apps.
