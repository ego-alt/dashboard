# homehub-mcp

A [Model Context Protocol](https://modelcontextprotocol.io) server that lets any MCP client (Claude, ChatGPT, Cursor, VS Code, a local model) use the calendar, Tapes, Library and Situation as you.

## Connecting

**Local (stdio)**, run by the client on your machine, through nginx with a dashboard API token (**Settings → API tokens**):

```json
{
  "mcpServers": {
    "homehub": {
      "command": "/full/path/to/uv",
      "args": ["run", "--directory", "/path/to/dashboard/mcp", "homehub-mcp"],
      "env": {"HOMEHUB_URL": "https://home.local", "HOMEHUB_TOKEN": "<token>", "HOMEHUB_CA": "/path/to/dashboard/tls/home.crt"}
    }
  }
}
```

Claude Code: `claude mcp add homehub -e HOMEHUB_URL=… -e HOMEHUB_TOKEN=… -e HOMEHUB_CA=… -- uv run --directory /path/to/dashboard/mcp homehub-mcp`. `HOMEHUB_CA=0` skips certificate checks.

**Remote (HTTP + OAuth)**, in the `mcp` container on the Pi: point the client at `https://home.local/mcp` (`claude mcp add --transport http homehub https://home.local/mcp`). It opens the dashboard sign-in and asks you to allow it. A static `Authorization: Bearer <API token>` works too. Connections and their activity are at `/oauth/connections`. Node clients accept the self-signed certificate with `NODE_EXTRA_CA_CERTS`. Cloud clients can't reach the LAN; over Tailscale, set `MCP_PUBLIC_URL` to the Pi's MagicDNS name.

## Tools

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
| The stack (admins, read-only) | `homehub_status` · `homehub_usage` · `homehub_logs` |
| General | `current_time` · `view_images` |

What each does is in its own description. The rules they keep to, so weak local models can use them:

- One job each, one grammar: `list_`, `get_`, `search_`, `create_`/`add_`, `update_`. Dates are `from_date`/`to_date`, `YYYY-MM-DD`; times 24-hour `HH:MM`. Ids say what they are (`track #12`).
- Tools only, flat schemas (no `anyOf`, `oneOf` or `null`), short text results, lists over loops, app errors passed through verbatim.
- **No delete tools**, and the stack tools can't restart or deploy: models read text written by strangers (feeds, YouTube, EPUBs, web pages). Private addresses are refused. The calendar's private day marker is never read or set.

## How it works

Every request resolves to one dashboard user. In the container it calls the apps on the compose network with `X-Forwarded-User`, as nginx does, and never passes the client's token on. Over stdio it goes through nginx with your API token.

Remote sign-in is the standard MCP authorization flow: the container is the authorization server (PKCE S256, single-use 5-minute codes, 1-hour access tokens, rotating 30-day refresh tokens, all stored hashed), and `/oauth/consent` asks the dashboard who is signed in. Only approve connections you started: anyone on the network can register a client called "Claude". Every HTTP tool call is logged for 90 days.

## Configuration

| Variable | Mode | Default |
|---|---|---|
| `HOMEHUB_URL`, `HOMEHUB_TOKEN`, `HOMEHUB_CA` | stdio | |
| `HOMEHUB_DOWNLOADS` | stdio | `~/Downloads`, for bare file names in the import tools |
| `HOMEHUB_BROWSER` | both | `~/.local/share/homehub/chrome-headless-shell/chrome-headless-shell`, for pages built by scripts |
| `MCP_PUBLIC_URL` | http | required: sets the OAuth issuer |
| `DASHBOARD_URL`, `CALENDAR_URL`, `TAPES_URL`, `LIBRARY_URL`, `SITUATION_URL`, `SEARXNG_URL` | http | the compose service names |
| `INTERNAL_AUTH_SECRET` | http | sent as `X-Internal-Auth` |
| `MCP_DB` | http | `/data/mcp.db` |
| `TZ` | both | `Europe/London` |

## Development

```sh
uv sync --all-groups
uv run pytest -q             # fake apps; no services needed
uvx ruff@0.9.7 check .
uv run homehub-mcp --http    # needs MCP_PUBLIC_URL; serves :8100
```
