"""Tapes (the music app): rip songs from links, search the library, fix song
and album details (many songs at once), manage playlists (the app calls them
tapes), and podcasts."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field

from mcp.server.mcpserver import MCPServer

from ..backend import AppError
from ..common import FETCH, IDEMPOTENT, READ, SEARCH, WRITE, Deps, capped, current_user, duration

LIST_LIMIT = 80


def _track(t: dict) -> str:
    parts = [f"track #{t['id']} {t['title']}"]
    if t.get("artist"):
        parts.append(t["artist"])
    if t.get("album"):
        parts.append(t["album"])
    parts.append(duration(t.get("duration")))
    return " · ".join(parts)


def _ago(stamp: str) -> str:
    try:
        seconds = (datetime.now(UTC) - datetime.fromisoformat(stamp)).total_seconds()
    except ValueError:
        return f"at {stamp}"
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{seconds / 60:.0f} minutes ago"
    if seconds < 172800:
        return f"{seconds / 3600:.0f} hours ago"
    return f"{seconds / 86400:.0f} days ago"


def _job(j: dict) -> str:
    line = f"job #{j['id']} {j['status']}"
    if j["status"] == "running" and j.get("progress"):
        line += f" {j['progress']}%"
    if j.get("track"):
        line += " · " + _track(j["track"])
    else:
        line += f" · {j['url']}"
    if j.get("outcome"):
        line += f" · {j['outcome']}"
    if j.get("message"):
        line += f" · {j['message']}"
    return line


def register(server: MCPServer, deps: Deps) -> None:
    async def call(method: str, path: str, **kw):
        return await deps.backend.request("tapes", method, path, user=current_user(), **kw)

    async def add_tracks(playlist_id: int, track_ids: list[int]) -> tuple[int, list[str]]:
        """Add songs in order; returns how many went on and what didn't."""
        added, problems = 0, []
        for tid in track_ids:
            try:
                res = await call("POST", f"/api/playlists/{playlist_id}/tracks", json={"track_id": tid})
            except AppError as e:
                if not added and not problems and "isn't in the library" not in str(e):
                    raise  # e.g. no such playlist: nothing to report per song
                problems.append(f"#{tid}: {e}")
                continue
            added += bool(res.get("added"))
        return added, problems

    @server.tool(
        name="tapes_download",
        annotations=FETCH,
        description=(
            "Rip audio from a link (YouTube, SoundCloud, Bandcamp and other sites yt-dlp "
            "supports) into the music library. A playlist or album link queues every song and "
            "collects them on a new playlist named after it, or on one of the user's playlists "
            "when playlist_id is given. Find YouTube links with tapes_search_youtube. Rips run "
            "in the background; check them with tapes_list_downloads. Songs already in the "
            "library are detected and skipped."
        ),
    )
    async def tapes_download(
        url: Annotated[str, Field(description="Full https:// link to a song, album or playlist.")],
        playlist_id: Annotated[int, Field(ge=0, description="One of the user's playlists to put the songs on, or 0.")] = 0,
    ) -> str:
        res = await call("POST", "/api/downloads", json={"url": url, "playlist_id": playlist_id or None})
        ids = ", ".join(f"#{i}" for i in res.get("job_ids", []))
        msg = f"Queued {res['queued']} download(s) ({ids})."
        if res.get("playlist"):
            msg += f" They'll go on the playlist '{res['playlist']}' (key={res['playlist_id']})."
        return msg

    @server.tool(
        name="tapes_search_youtube",
        annotations=SEARCH,
        description=(
            "Search YouTube for videos. Nothing is downloaded: each result has the video's "
            "link (for tapes_download) and its channel's link (for tapes_add_podcast, to "
            "follow the channel as a show)."
        ),
    )
    async def tapes_search_youtube(
        query: Annotated[str, Field(min_length=1)],
        limit: Annotated[int, Field(ge=1, le=20)] = 8,
    ) -> str:
        results = await call("GET", "/api/youtube/search", params={"q": query, "limit": limit})
        if not results:
            return f"Nothing on YouTube for '{query}'."
        lines = []
        for r in results:
            line = f"{r['title']} · {duration(r.get('duration'))} · {r['url']}"
            if r.get("channel"):
                line += f" · channel {r['channel']}"
                if r.get("channel_url"):
                    line += f" {r['channel_url']}"
            lines.append(line)
        return "\n".join(lines)

    @server.tool(
        name="tapes_list_downloads",
        annotations=READ,
        description="Downloads in progress and recently finished or failed, with reasons for failures.",
    )
    async def tapes_list_downloads() -> str:
        jobs = await call("GET", "/api/downloads")
        if not jobs:
            return "No downloads queued or recently finished."
        return capped([_job(j) for j in jobs], LIST_LIMIT, "Older ones omitted.")

    @server.tool(
        name="tapes_search_tracks",
        annotations=READ,
        description=(
            "Find songs in the library. Every word of `query` must appear in the title, artist or "
            "album (case-insensitive). Sort by artist and album (the default), or by most played, "
            "recently played or recently added; with a sort, `query` may be '' to list the whole "
            "library that way. Returns track ids, for the playlist and song tools. For plays in a "
            "period (this year, last month), use tapes_listening_stats."
        ),
    )
    async def tapes_search_tracks(
        query: str = "",
        sort: Literal["artist", "most_played", "recently_played", "recently_added"] = "artist",
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
    ) -> str:
        if not query.strip() and sort == "artist":
            raise AppError("Give words to search for, or a sort to list songs by.")
        api_sort = {"artist": None, "most_played": "most", "recently_played": "played", "recently_added": "added"}[sort]
        tracks = await call("GET", "/api/tracks", params={"q": query.strip() or None, "sort": api_sort, "limit": limit})
        if not tracks:
            return f"No songs match '{query}'." if query.strip() else "The library is empty."
        return "\n".join(_track(t) for t in tracks)

    @server.tool(
        name="tapes_listening_stats",
        annotations=READ,
        description=(
            "What the user listened to between two dates (inclusive): how many plays and hours, "
            "and their top songs, artists and albums with play counts. For 'my top songs this "
            "year', 'what have I been listening to this week', a year in review."
        ),
    )
    async def tapes_listening_stats(
        from_date: Annotated[str, Field(description="YYYY-MM-DD")],
        to_date: Annotated[str, Field(description="YYYY-MM-DD, inclusive")],
        limit: Annotated[int, Field(ge=1, le=50, description="How many songs, artists and albums to list.")] = 15,
    ) -> str:
        s = await call("GET", "/api/plays/summary", params={"from": from_date, "to": to_date, "limit": limit})
        if not s["plays"]:
            return f"No plays between {from_date} and {to_date}."
        hours = s["minutes"] / 60
        out = [f"{from_date} to {to_date}: {s['plays']} plays of {s['songs']} songs, about "
               + (f"{hours:.0f} hours." if hours >= 2 else f"{s['minutes']} minutes.")]
        out.append("Top songs:")
        out += [f"  {t['plays']}× {_track(t)}" for t in s["tracks"]]
        if s["artists"]:
            out.append("Top artists: " + ", ".join(f"{a['name']} ({a['plays']})" for a in s["artists"]))
        if s["albums"]:
            out.append("Top albums: " + ", ".join(f"{a['album']} by {a['artist'] or '?'} ({a['plays']})" for a in s["albums"]))
        return "\n".join(out)

    @server.tool(
        name="tapes_now_playing",
        annotations=READ,
        description=(
            "What the user's player holds: the song or podcast episode it's on, how far in, "
            "what's queued next, and when the player last saved its place (it may be paused)."
        ),
    )
    async def tapes_now_playing() -> str:
        state = await call("GET", "/api/playstate")
        queue, i = state.get("queue") or [], state.get("index") or 0
        if not queue or not 0 <= i < len(queue):
            return "Nothing is playing or queued."
        cur = queue[i]
        if cur.get("kind") == "episode":
            line = f"Episode #{cur['id']} {cur['title']}"
        else:
            line = _track(cur)
        out = [f"Now: {line}, at {duration(state.get('position'))}"]
        if state.get("updated_at"):
            out.append(f"The player last saved its place {_ago(state['updated_at'])} (it may be paused since).")
        nxt = queue[i + 1:i + 6]
        if nxt:
            out.append("Next: " + "; ".join(e["title"] for e in nxt) + (f" (+{len(queue) - i - 6} more)" if len(queue) > i + 6 else ""))
        return "\n".join(out)

    @server.tool(
        name="tapes_list_playlists",
        annotations=READ,
        description=(
            "The shelf: built-in lists (key 'all' for every song, 'singles' for songs not on "
            "an album) and the user's own playlists (numeric keys), with song counts."
        ),
    )
    async def tapes_list_playlists() -> str:
        shelf = await call("GET", "/api/playlists")
        lines = []
        for s in shelf:
            if s["kind"] == "browse":
                continue  # albums/artists: search instead
            label = "playlist" if s["kind"] == "user" else "built-in"
            lines.append(f"{label} key={s['key']} · {s['name']} · {s['count']} song{'' if s['count'] == 1 else 's'}")
        return "\n".join(lines)

    @server.tool(
        name="tapes_get_playlist",
        annotations=READ,
        description="Songs on a playlist, in order. `key` is from tapes_list_playlists.",
    )
    async def tapes_get_playlist(
        key: Annotated[str, Field(description="A playlist id like '12', or 'all' / 'singles'.")],
    ) -> str:
        # One past the cap tells us whether there's more, without fetching it all.
        tracks = await call("GET", f"/api/playlists/{key.strip()}/tracks",
                            params={"limit": LIST_LIMIT + 1})
        if not tracks:
            return "That playlist is empty."
        lines = [_track(t) for t in tracks[:LIST_LIMIT]]
        if len(tracks) > LIST_LIMIT:
            lines.append(f"… more after the first {LIST_LIMIT}. Use tapes_search_tracks to find specific songs.")
        return "\n".join(lines)

    @server.tool(
        name="tapes_create_playlist",
        annotations=WRITE,
        description="Make a new playlist, empty or with songs (track ids from tapes_search_tracks), in that order.",
    )
    async def tapes_create_playlist(
        name: Annotated[str, Field(min_length=1, max_length=120)],
        track_ids: Annotated[list[int], Field(max_length=500)] = [],
    ) -> str:
        p = await call("POST", "/api/playlists", json={"name": name})
        msg = f"Created playlist key={p['key']} '{p['name']}'"
        if not track_ids:
            return msg + "."
        added, problems = await add_tracks(int(p["key"]), track_ids)
        return msg + f" with {added} song(s)." + (" Not added: " + "; ".join(problems) if problems else "")

    @server.tool(
        name="tapes_edit_playlist",
        annotations=IDEMPOTENT,
        description=(
            "Change one of the user's playlists in one go: rename it, add songs to the end "
            "(songs already on it are skipped), take songs off (they stay in the library), and/or "
            "set its order by listing track ids in the new order (songs left out keep their "
            "place after them). Leave a field empty to keep it as is."
        ),
    )
    async def tapes_edit_playlist(
        playlist_id: int,
        name: Annotated[str, Field(max_length=120)] = "",
        add_track_ids: Annotated[list[int], Field(max_length=500)] = [],
        remove_track_ids: Annotated[list[int], Field(max_length=500)] = [],
        order_track_ids: Annotated[list[int], Field(max_length=2000)] = [],
    ) -> str:
        if not (name or add_track_ids or remove_track_ids or order_track_ids):
            raise AppError("Say what to change: name, add_track_ids, remove_track_ids or order_track_ids.")
        done = []
        if name:
            p = await call("PATCH", f"/api/playlists/{playlist_id}", json={"name": name})
            done.append(f"renamed it '{p['name']}'")
        if add_track_ids:
            added, problems = await add_tracks(playlist_id, add_track_ids)
            done.append(f"added {added} song(s)" + (" (not added: " + "; ".join(problems) + ")" if problems else ""))
        for tid in remove_track_ids:
            await call("DELETE", f"/api/playlists/{playlist_id}/tracks/{tid}")
        if remove_track_ids:
            done.append(f"took off {len(remove_track_ids)} song(s)")
        if order_track_ids:
            tracks = await call("GET", f"/api/playlists/{playlist_id}/tracks", params={"limit": 5000})
            given = list(dict.fromkeys(order_track_ids))
            rest = [t["id"] for t in tracks if t["id"] not in set(given)]
            await call("PUT", f"/api/playlists/{playlist_id}/order", json={"track_ids": given + rest})
            done.append("reordered it")
        return f"Playlist {playlist_id}: " + ", ".join(done) + "."

    @server.tool(
        name="tapes_update_tracks",
        annotations=IDEMPOTENT,
        description=(
            "Fix song details for everyone (the library is shared): artist or album on one song or "
            "many at once (up to 500; track ids from tapes_search_tracks), or title and track "
            "number on one song. Only the fields you pass change; pass '-' to clear artist or album. "
            "To rename a whole album, or give all its songs one artist, use tapes_edit_album."
        ),
    )
    async def tapes_update_tracks(
        track_ids: Annotated[list[int], Field(min_length=1, max_length=500)],
        title: str = "",
        artist: str = "",
        album: str = "",
        track_no: Annotated[int, Field(ge=0, description="0 to leave as is.")] = 0,
    ) -> str:
        if (title or track_no) and len(track_ids) != 1:
            raise AppError("Change a title or track number one song at a time.")
        if not (title or artist or album or track_no):
            raise AppError("Say what to change: title, artist, album or track_no.")
        changes: dict = {}
        if title:
            changes["title"] = title
        for key, value in (("artist", artist), ("album", album)):
            if value:
                changes[key] = "" if value == "-" else value
        if track_no:
            changes["track_no"] = track_no
        if len(track_ids) == 1:
            return "Updated " + _track(await call("PATCH", f"/api/tracks/{track_ids[0]}", json=changes))
        failed = []
        for tid in track_ids:
            try:
                await call("PATCH", f"/api/tracks/{tid}", json=changes)
            except AppError as e:
                failed.append(f"#{tid}: {e}")
        what = ", ".join(f"{k} {'cleared' if v == '' else repr(v)}" for k, v in changes.items())
        msg = f"Updated {len(track_ids) - len(failed)} song(s): {what}."
        return msg + (" Not updated: " + "; ".join(failed) if failed else "")

    @server.tool(
        name="tapes_rename_artist",
        annotations=IDEMPOTENT,
        description=(
            "Rename an artist on every one of their songs, in the library and the files' tags "
            "(admins only), e.g. 'Fike' to 'Dominic Fike'. If the new name is an artist the library "
            "already has (spelled a little differently), the songs join that spelling. `artist` "
            "must match the current name exactly; if it doesn't, close names are suggested."
        ),
    )
    async def tapes_rename_artist(
        artist: Annotated[str, Field(min_length=1)],
        new_name: Annotated[str, Field(min_length=1)],
    ) -> str:
        preview = await call("GET", "/api/artists/rename-preview", params={"old": artist, "new": new_name})
        if not preview["tracks"]:
            words = artist.lower().split()
            close = [a["name"] for a in await call("GET", "/api/artists") if any(w in a["name"].lower() for w in words)]
            raise AppError(f"No songs are by '{artist}'." + (f" Did you mean: {', '.join(close[:10])}?" if close else ""))
        res = await call("PATCH", "/api/artists", json={"old": artist, "new": new_name})
        msg = f"Renamed {res['updated']} song(s) from '{artist}' to '{res['name']}'"
        if preview["merges_into"]:
            msg += f", joining the {preview['merges_into']} already under '{res['name']}'"
        if res.get("tag_failures"):
            msg += f" ({res['tag_failures']} file tag(s) couldn't be written; the library has the new name)"
        return msg + "."

    @server.tool(
        name="tapes_edit_album",
        annotations=IDEMPOTENT,
        description=(
            "Rename an album and/or give every song on it one artist, in the library and in the "
            "files' tags (admins only). `album` is its name as tapes_search_tracks shows it."
        ),
    )
    async def tapes_edit_album(
        album: Annotated[str, Field(min_length=1)],
        new_name: str = "",
        artist: str = "",
    ) -> str:
        if not (new_name or artist):
            raise AppError("Say what to change: new_name or artist.")
        res = await call("PATCH", "/api/albums", json={"album": album, "name": new_name or None, "artist": artist or None})
        return f"Updated {res['updated']} song(s) on '{res['album']}'."

    @server.tool(
        name="tapes_list_podcasts",
        annotations=READ,
        description="Podcast shows the user follows, with episode and unplayed counts.",
    )
    async def tapes_list_podcasts() -> str:
        data = await call("GET", "/api/podcast/shows")
        lines = [
            f"show #{s['id']} {s['title']} · {s['count']} episodes, {s['unplayed']} unplayed"
            for s in data["shows"]
        ]
        if data.get("loose_count"):
            lines.append(f"(plus {data['loose_count']} loose episodes not in any show)")
        return "\n".join(lines) or "No podcasts yet."

    @server.tool(
        name="tapes_add_podcast",
        annotations=FETCH,
        description=(
            "Follow a podcast from its RSS feed link or a YouTube channel/playlist link; a "
            "single YouTube video is added as a loose episode."
        ),
    )
    async def tapes_add_podcast(url: Annotated[str, Field(description="https:// feed or channel link.")]) -> str:
        res = await call("POST", "/api/podcast/add", json={"url": url})
        if res.get("loose"):
            return f"Added {res.get('added', 0)} loose episode(s)."
        if res.get("assigned"):
            return f"Added {res.get('added', 0)} episode(s) to show #{res['assigned']['id']} {res['assigned']['title']}."
        verb = "Now following" if res.get("created") else "Already following; refreshed"
        return f"{verb} show #{res['id']} {res['title']} ({res.get('added', 0)} new episodes)."

    @server.tool(name="tapes_list_episodes", annotations=READ,
                 description="Episodes of one show, newest first.")
    async def tapes_list_episodes(show_id: int) -> str:
        data = await call("GET", f"/api/podcast/shows/{show_id}/episodes")
        lines = []
        for e in data["episodes"]:
            state = "played" if e["played"] else ("in progress" if e["position"] else "unplayed")
            when = (e.get("published_at") or "")[:10]
            lines.append(
                f"episode #{e['id']} {e['title']} · {when or 'undated'} · {duration(e['duration'])} · {state}"
            )
        head = f"show #{data['show']['id']} {data['show']['title']}"
        return head + "\n" + (capped(lines, LIST_LIMIT, "Older episodes omitted.") or "No episodes.")
