"""Tapes (the music app): songs (search, fix details, rename artists and
albums), what the user played, playlists (the app calls them tapes), getting
music from links, and podcasts."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from mcp.server.mcpserver import MCPServer

from ..backend import AppError
from ..common import FETCH, IDEMPOTENT, READ, SEARCH, WRITE, Deps, capped, ago, current_user, duration, parse_date

LIST_LIMIT = 80
SEARCHES_AT_ONCE = 3


def _track(t: dict) -> str:
    parts = [f"track #{t['id']} {t['title']}"]
    if t.get("artist"):
        parts.append(t["artist"])
    if t.get("album"):
        parts.append(t["album"])
    parts.append(duration(t.get("duration")))
    return " · ".join(parts)


def _close(name: str, names: list[str]) -> str:
    """' Did you mean: …?' from names sharing a word with `name`, or ''."""
    words = name.lower().split()
    close = [n for n in names if any(w in n.lower() for w in words)]
    return f" Did you mean: {', '.join(close[:10])}?" if close else ""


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


def _video(r: dict) -> str:
    line = f"{r['title']} · {duration(r.get('duration'))} · {r['url']}"
    if r.get("channel"):
        line += f" · channel {r['channel']}"
        if r.get("channel_url"):
            line += f" {r['channel_url']}"
    return line


def register(server: MCPServer, deps: Deps) -> None:
    try:
        home = ZoneInfo(deps.config.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        home = UTC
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
        name="tapes_search",
        annotations=READ,
        description=(
            "Search the music library. `show` 'songs' (the default) lists songs with their track ids, "
            "for the playlist and song tools; 'artists' and 'albums' list those with their exact "
            "names, for tapes_rename and tapes_update_tracks. Every word of `query` must appear in the "
            "title, artist or album (case-insensitive). Songs sort by artist and album, or by "
            "recently added, where `query` may be '' to see the newest. For what the user played, "
            "use tapes_listening_stats."
        ),
    )
    async def tapes_search(
        query: str = "",
        show: Literal["songs", "artists", "albums"] = "songs",
        sort: Literal["artist", "recently_added"] = "artist",
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
    ) -> str:
        words = query.lower().split()
        if show != "songs":
            rows = await call("GET", f"/api/{show}")

            def text(r: dict) -> str:
                return f"{r['name']} {r.get('artist') or ''}".lower()

            found = [r for r in rows if all(w in text(r) for w in words)]
            if not found:
                return f"No {show} match '{query}'." if words else f"No {show} yet."
            if show == "artists":
                lines = [f"{r['name']} · {r['count']} song{'' if r['count'] == 1 else 's'}" for r in found]
            else:
                lines = [f"{r['name']} · {r['artist'] or 'no artist'} · {r['count']} song{'' if r['count'] == 1 else 's'}" for r in found]
            return capped(lines, limit, f"Add words to the query to narrow the {show}.")
        if not words and sort == "artist":
            raise AppError("Give words to search for, or sort by recently_added.")
        api_sort = "added" if sort == "recently_added" else None
        tracks = await call("GET", "/api/tracks", params={"q": query.strip() or None, "sort": api_sort, "limit": limit})
        if not tracks:
            return f"No songs match '{query}'." if words else "The library is empty."
        return "\n".join(_track(t) for t in tracks)

    @server.tool(
        name="tapes_update_tracks",
        annotations=IDEMPOTENT,
        description=(
            "Fix details of the songs you list, for everyone (the library is shared): artist or "
            "album on one song or many at once (up to 500; track ids from tapes_search), or title "
            "and track number on one song. Only the fields you pass change; pass '-' to clear "
            "artist or album. To rename an artist or album everywhere, use tapes_rename."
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
        name="tapes_rename",
        annotations=IDEMPOTENT,
        description=(
            "Rename an artist or an album on every song that has it, in the library and in the "
            "files' tags (admins only), e.g. artist 'Fike' to 'Dominic Fike'. `name` must be exact, "
            "as tapes_search with show 'artists' or 'albums' gives it; close names are suggested "
            "if it isn't. A new artist name that matches one the library has, spelled a little "
            "differently, joins that spelling."
        ),
    )
    async def tapes_rename(
        what: Literal["artist", "album"],
        name: Annotated[str, Field(min_length=1)],
        new_name: Annotated[str, Field(min_length=1)],
    ) -> str:
        if what == "album":
            albums = [a["name"] for a in await call("GET", "/api/albums")]
            if name not in albums:
                raise AppError(f"No album is called '{name}'." + _close(name, albums))
            res = await call("PATCH", "/api/albums", json={"album": name, "name": new_name})
            return f"Renamed the album '{name}' to '{res['album']}' on {res['updated']} song(s)."
        preview = await call("GET", "/api/artists/rename-preview", params={"old": name, "new": new_name})
        if not preview["tracks"]:
            artists = [a["name"] for a in await call("GET", "/api/artists")]
            raise AppError(f"No songs are by '{name}'." + _close(name, artists))
        res = await call("PATCH", "/api/artists", json={"old": name, "new": new_name})
        msg = f"Renamed the artist '{name}' to '{res['name']}' on {res['updated']} song(s)"
        if preview["merges_into"]:
            msg += f", joining the {preview['merges_into']} already under '{res['name']}'"
        if res.get("tag_failures"):
            msg += f" ({res['tag_failures']} file tag(s) couldn't be written; the library has the new name)"
        return msg + "."

    @server.tool(
        name="tapes_listening_stats",
        annotations=READ,
        description=(
            "What the user listened to between two dates (inclusive, days at home), or over all "
            "time when both are '': how many plays and hours, and their top songs, artists and "
            "albums with play counts. For 'my most played songs', 'my top artists this year', "
            "'what have I been listening to this week', a year in review."
        ),
    )
    async def tapes_listening_stats(
        from_date: Annotated[str, Field(description="YYYY-MM-DD, or '' for the beginning.")] = "",
        to_date: Annotated[str, Field(description="YYYY-MM-DD inclusive, or '' for today.")] = "",
        limit: Annotated[int, Field(ge=1, le=50, description="How many songs, artists and albums to list.")] = 15,
    ) -> str:
        start = f"{parse_date(from_date, 'from_date')}" if from_date else "2000-01-01"
        end = f"{parse_date(to_date, 'to_date')}" if to_date else f"{datetime.now(home):%Y-%m-%d}"
        s = await call("GET", "/api/plays/summary", params={"from": start, "to": end, "limit": limit, "tz": deps.config.timezone})
        period = f"{from_date or 'the beginning'} to {to_date or 'today'}" if (from_date or to_date) else "All time"
        if not s["plays"]:
            return f"No plays: {period}."
        hours = s["minutes"] / 60
        out = [f"{period}: {s['plays']} plays of {s['songs']} songs, about "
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
            out.append(f"The player last saved its place {ago(state['updated_at'])} (it may be paused since).")
        nxt = queue[i + 1:i + 6]
        if nxt:
            out.append("Next: " + "; ".join(e["title"] for e in nxt) + (f" (+{len(queue) - i - 6} more)" if len(queue) > i + 6 else ""))
        return "\n".join(out)

    @server.tool(
        name="tapes_list_playlists",
        annotations=READ,
        description="The user's playlists with their ids and song counts, and how many songs the library has.",
    )
    async def tapes_list_playlists() -> str:
        shelf = await call("GET", "/api/playlists")
        total = next((s["count"] for s in shelf if s["key"] == "all"), None)
        lines = [f"The library has {total} songs." if total is not None else "Playlists:"]
        mine = [s for s in shelf if s["kind"] == "user"]
        lines += [f"playlist #{s['key']} · {s['name']} · {s['count']} song{'' if s['count'] == 1 else 's'}" for s in mine]
        return "\n".join(lines) if mine else lines[0] + " No playlists yet."

    @server.tool(
        name="tapes_get_playlist",
        annotations=READ,
        description=f"Songs on one of the user's playlists, in order, with their track ids, {LIST_LIMIT} a page.",
    )
    async def tapes_get_playlist(playlist_id: int, page: Annotated[int, Field(ge=1)] = 1) -> str:
        tracks = await call("GET", f"/api/playlists/{playlist_id}/tracks")
        if not tracks:
            return "That playlist is empty."
        pages = -(-len(tracks) // LIST_LIMIT)
        shown = tracks[(page - 1) * LIST_LIMIT:page * LIST_LIMIT]
        if not shown:
            return f"There's no page {page}: the playlist has {len(tracks)} songs ({pages} pages)."
        start = (page - 1) * LIST_LIMIT
        head = f"Page {page} of {pages} ({len(tracks)} songs)" if pages > 1 else f"{len(tracks)} song{'' if len(tracks) == 1 else 's'}"
        return head + "\n" + "\n".join(f"{start + n + 1}. {_track(t)}" for n, t in enumerate(shown))

    @server.tool(
        name="tapes_create_playlist",
        annotations=WRITE,
        description="Make a new playlist, empty or with songs (track ids from tapes_search), in that order.",
    )
    async def tapes_create_playlist(
        name: Annotated[str, Field(min_length=1, max_length=120)],
        track_ids: Annotated[list[int], Field(max_length=500)] = [],
    ) -> str:
        p = await call("POST", "/api/playlists", json={"name": name})
        msg = f"Created playlist #{p['key']} '{p['name']}'"
        if not track_ids:
            return msg + "."
        added, problems = await add_tracks(int(p["key"]), track_ids)
        return msg + f" with {added} song(s)." + (" Not added: " + "; ".join(problems) if problems else "")

    @server.tool(
        name="tapes_update_playlist",
        annotations=IDEMPOTENT,
        description=(
            "Change one of the user's playlists in one go: rename it, add songs to the end "
            "(songs already on it are skipped), take songs off (they stay in the library), and/or "
            "set its order by listing track ids in the new order (songs left out keep their "
            "place after them). Leave a field empty to keep it as is."
        ),
    )
    async def tapes_update_playlist(
        playlist_id: int,
        name: Annotated[str, Field(max_length=120)] = "",
        add_track_ids: Annotated[list[int], Field(max_length=500)] = [],
        remove_track_ids: Annotated[list[int], Field(max_length=500)] = [],
        order_track_ids: Annotated[list[int], Field(max_length=2000)] = [],
    ) -> str:
        if not (name or add_track_ids or remove_track_ids or order_track_ids):
            raise AppError("Say what to change: name, add_track_ids, remove_track_ids or order_track_ids.")
        # The playlist must be the user's before anything changes (a 404 here
        # means nothing was done); after that each step reports, never aborts.
        current = await call("GET", f"/api/playlists/{playlist_id}/tracks")
        done, problems = [], []
        if name:
            p = await call("PATCH", f"/api/playlists/{playlist_id}", json={"name": name})
            done.append(f"renamed it '{p['name']}'")
        if add_track_ids:
            added, missed = await add_tracks(playlist_id, add_track_ids)
            done.append(f"added {added} song(s)")
            problems += [f"not added {m}" for m in missed]
        if remove_track_ids:
            on = {t["id"] for t in current} | set(add_track_ids)
            removed = 0
            for tid in dict.fromkeys(remove_track_ids):
                if tid not in on:
                    problems.append(f"#{tid} wasn't on it")
                    continue
                try:
                    await call("DELETE", f"/api/playlists/{playlist_id}/tracks/{tid}")
                    removed += 1
                except AppError as e:
                    problems.append(f"#{tid} not taken off: {e}")
            done.append(f"took off {removed} song(s)")
        if order_track_ids:
            tracks = await call("GET", f"/api/playlists/{playlist_id}/tracks")
            on = [t["id"] for t in tracks]
            given = [t for t in dict.fromkeys(order_track_ids) if t in set(on)]
            problems += [f"#{t} isn't on it, so not ordered" for t in dict.fromkeys(order_track_ids) if t not in set(on)]
            try:
                await call("PUT", f"/api/playlists/{playlist_id}/order", json={"track_ids": given + [t for t in on if t not in set(given)]})
                done.append("reordered it")
            except AppError as e:
                problems.append(f"not reordered: {e}")
        msg = f"Playlist #{playlist_id}: " + (", ".join(done) or "nothing changed") + "."
        return msg + (" Problems: " + "; ".join(problems) + "." if problems else "")

    @server.tool(
        name="tapes_download",
        annotations=FETCH,
        description=(
            "Rip audio from links (YouTube, SoundCloud, Bandcamp and other sites yt-dlp "
            "supports) into the music library. Give every link in one call. A playlist or album "
            "link queues every song and collects them on a new playlist named after it; with "
            "playlist_id, everything goes on that playlist of the user's instead. Find YouTube "
            "links with tapes_search_youtube. Rips run in the background; check them with "
            "tapes_list_downloads. Songs already in the library are detected and skipped. "
            "Reports what happened to each link."
        ),
    )
    async def tapes_download(
        urls: Annotated[list[str], Field(min_length=1, max_length=50, description="Full https:// links to songs, albums or playlists.")],
        playlist_id: Annotated[int, Field(ge=0, description="One of the user's playlists to put the songs on, or 0.")] = 0,
    ) -> str:
        lines = []
        for url in dict.fromkeys(u.strip() for u in urls):
            try:
                res = await call("POST", "/api/downloads", json={"url": url, "playlist_id": playlist_id or None})
            except AppError as e:
                lines.append(f"{url}: not queued, {e}")
                continue
            ids = ", ".join(f"#{i}" for i in res.get("job_ids", []))
            line = f"{url}: queued {res['queued']} download(s) ({ids})"
            if res.get("playlist"):
                line += f" for playlist #{res['playlist_id']} '{res['playlist']}'"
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
        name="tapes_search_youtube",
        annotations=SEARCH,
        description=(
            "Search YouTube for videos, one search per item in `queries`: to find many songs, "
            "give them all in one call as 'artist title'. Nothing is downloaded: each result has "
            "the video's link (for tapes_download) and its channel's link (for tapes_add_podcast, "
            "to follow the channel as a show). Compare title, channel and length to pick the right one."
        ),
    )
    async def tapes_search_youtube(
        queries: Annotated[list[Annotated[str, Field(min_length=1)]], Field(min_length=1, max_length=20)],
        limit: Annotated[int, Field(ge=1, le=20, description="Results per search.")] = 5,
    ) -> str:
        turns = asyncio.Semaphore(SEARCHES_AT_ONCE)

        async def search(query: str) -> str:
            async with turns:
                try:
                    results = await call("GET", "/api/youtube/search", params={"q": query, "limit": limit})
                except AppError as e:
                    return f"'{query}': {e}"
            if not results:
                return f"'{query}': nothing found."
            return "\n".join([f"'{query}':", *map(_video, results)])

        return "\n\n".join(await asyncio.gather(*map(search, dict.fromkeys(queries))))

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
            lines.append(f"(plus {data['loose_count']} loose episodes not in any show: tapes_get_podcast with show_id 0)")
        return "\n".join(lines) or "No podcasts yet."

    @server.tool(
        name="tapes_get_podcast",
        annotations=READ,
        description=(
            "One podcast show's episodes, newest first, with whether each is played. show_id 0 "
            "gives the loose episodes (single videos added on their own)."
        ),
    )
    async def tapes_get_podcast(show_id: Annotated[int, Field(ge=0)]) -> str:
        if show_id:
            data = await call("GET", f"/api/podcast/shows/{show_id}/episodes")
            head = f"show #{data['show']['id']} {data['show']['title']}"
        else:
            data = await call("GET", "/api/podcast/episodes/loose")
            head = "Loose episodes"
        lines = []
        for e in data["episodes"]:
            state = "played" if e["played"] else ("in progress" if e["position"] else "unplayed")
            when = (e.get("published_at") or "")[:10]
            lines.append(f"episode #{e['id']} {e['title']} · {when or 'undated'} · {duration(e['duration'])} · {state}")
        return head + "\n" + (capped(lines, LIST_LIMIT, "Older episodes omitted.") or "No episodes.")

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
