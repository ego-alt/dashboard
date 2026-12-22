"""Tool behaviour that lives in the server rather than the apps: merging
partial updates, keeping lengths, tag maths, looping single-item endpoints."""

from dataclasses import replace

import httpx
import pytest

from mcp import Client

from homehub_mcp.server import build_server

from .conftest import body

pytestmark = pytest.mark.anyio


async def run(config, backend, tool, **args):
    async with Client(build_server(config, backend)) as client:
        result = await client.call_tool(tool, args)
    return result.is_error, result.content[0].text


@pytest.fixture
def entry(fake):
    """One stored entry (#7) with a moment, and a PUT that applies the body."""
    state = {
        "id": 7, "name": "Dinner", "start_time": "2026-10-16 19:30", "end_time": "2026-10-16 22:00",
        "notes": "ramen", "with_who": "Sam", "where": "Soho", "subevents": [],
    }

    fake.on("GET", "calendar", r"/events/7")(lambda r, m: httpx.Response(200, json={"event": state}))

    @fake.on("PUT", "calendar", r"/events/7")
    def put(request, m):
        b = body(request)
        state.update(
            name=b["name"], notes=b["notes"], with_who=b["with_who"], where=b["where"],
            start_time=f"{b['start_date']} {b['start_time']}", end_time=f"{b['end_date']} {b['end_time']}",
        )
        return httpx.Response(200, json={"status": "success"})

    return state


async def test_update_moving_start_keeps_length_and_moves_moments(config, backend, fake, entry):
    err, text = await run(config, backend, "calendar_update_entry", id=7, start_date="2026-10-17",
                          start_time="20:00")
    assert not err, text
    sent = body(fake.last("PUT"))
    assert (sent["start_date"], sent["start_time"]) == ("2026-10-17", "20:00")
    assert (sent["end_date"], sent["end_time"]) == ("2026-10-17", "22:30")  # 2½ h kept
    assert sent["move_moments"] is True
    assert "Sat 17 Oct 2026 20:00–22:30" in text


async def test_update_keeps_blank_fields_and_clears_dash(config, backend, fake, entry):
    await run(config, backend, "calendar_update_entry", id=7, where="-", end_time="23:00")
    sent = body(fake.last("PUT"))
    assert sent["name"] == "Dinner" and sent["notes"] == "ramen" and sent["with_who"] == "Sam"
    assert sent["where"] == ""
    assert (sent["start_time"], sent["end_time"]) == ("19:30", "23:00")
    assert "move_moments" not in sent  # start unchanged


async def test_create_validates_before_calling(config, backend, fake):
    err, text = await run(config, backend, "calendar_create_entry", name="X", start_date="tomorrow")
    assert err and "YYYY-MM-DD" in text
    err, text = await run(config, backend, "calendar_create_entry", name="X", start_date="2026-10-16",
                          start_time="7pm")
    assert err and "HH:MM" in text
    assert fake.requests == []


def _range(events=(), days=()):
    return lambda r, m: httpx.Response(200, json={"status": "success", "events": list(events), "days": list(days)})


async def test_list_one_day_shows_its_mood_and_note_and_never_the_marker(config, backend, fake):
    fake.on("GET", "calendar", r"/events/range")(_range(days=[{"date": "2026-10-16", "mood": "good", "note": "Calm.", "has_marker": True}]))
    err, text = await run(config, backend, "calendar_list", from_date="2026-10-16")
    assert not err and "mood: good" in text and "Day note: Calm." in text and "No entries." in text
    assert "marker" not in text.lower()
    assert dict(fake.last().url.params) == {"from": "2026-10-16", "to": "2026-10-16"}


async def test_list_a_range_gives_days_then_entries(config, backend, fake, entry):
    e = {"id": 7, "name": "Dinner", "start_time": "2026-10-16 19:30", "end_time": "2026-10-16 22:00", "subevents": []}
    fake.on("GET", "calendar", r"/events/range")(_range(events=[e], days=[
        {"date": "2026-10-15", "mood": "low", "note": None}, {"date": "2026-10-16", "mood": None, "note": "word " * 100}]))
    err, text = await run(config, backend, "calendar_list", from_date="2026-10-14", to_date="2026-10-20")
    assert not err
    assert "Thu 15 Oct: low" in text and "Fri 16 Oct: no mood · note: word" in text and "…" in text
    assert text.index("Moods and notes:") < text.index("Entries:") < text.index("#7 Dinner")
    err, text = await run(config, backend, "calendar_list", from_date="2026-10-20", to_date="2026-10-14")
    assert err and "before" in text


async def test_update_day_clears_the_mood(config, backend, fake):
    fake.on("POST", "calendar", r"/mood/update")(
        lambda r, m: httpx.Response(200, json={"status": "success", "previous": "low"}))
    err, text = await run(config, backend, "calendar_update_day", date="2026-10-16", mood="clear")
    assert body(fake.last())["mood"] is None
    assert "mood cleared (was low)" in text


async def test_update_day_adds_to_the_note_on_top_of_what_it_read(config, backend, fake):
    fake.on("GET", "calendar", r"/events/")(lambda r, m: httpx.Response(200, json={"status": "success", "events": [], "note": "Morning run."}))
    fake.on("POST", "calendar", r"/mood/note")(lambda r, m: httpx.Response(200, json={"status": "success", "previous": "Morning run."}))
    fake.on("POST", "calendar", r"/mood/update")(lambda r, m: httpx.Response(200, json={"status": "success", "previous": None}))
    err, text = await run(config, backend, "calendar_update_day", date="2026-10-16", note="Dinner with Sam.", mood="good")
    assert text == "Fri 16 Oct 2026: mood set to good (was not set), added to the note."
    sent = body(fake.last("POST"))
    assert sent["note"] == "Morning run.\n\nDinner with Sam." and sent["base"] == "Morning run.", "the calendar refuses a note without its base"
    err, text = await run(config, backend, "calendar_update_day", date="2026-10-16", note="-", note_mode="replace")
    assert body(fake.last("POST"))["note"] == "" and "note cleared" in text


async def test_update_books_tags_many_in_one_call(config, backend, fake):
    fake.on("POST", "library", r"/api/books/bulk")(
        lambda r, m: httpx.Response(200, json={"updated": ["a.epub", "b.epub"], "not_found": ["c.epub"]}))
    err, text = await run(config, backend, "library_update_books", filenames=["a.epub", "b.epub", "c.epub"],
                          add_tags=["Noir"], remove_tags=["todo"], status="finished")
    assert not err, text
    assert body(fake.last()) == {"filenames": ["a.epub", "b.epub", "c.epub"], "add_tags": ["Noir"], "remove_tags": ["todo"], "status": "Finished"}
    assert text == "2 book(s) tagged Noir and untagged todo and marked finished. Not found: c.epub."


async def test_update_books_renames_one_book_only(config, backend, fake):
    meta = {"title": "Piranesi", "author": "Clarke", "tags": ["fantasy", "Fave"], "status": "Unread",
            "filename": "a b.epub", "created_at": "2026-01-01 00:00:00"}

    @fake.on("POST", "library", r"/book_metadata/a b\.epub")
    def save(request, m):
        meta.update(body(request))
        return httpx.Response(200, json={"message": "Saved"})

    fake.on("GET", "library", r"/book_metadata/a b\.epub")(lambda r, m: httpx.Response(200, json=meta))
    err, text = await run(config, backend, "library_update_books", filenames=["a b.epub"], title="Piranesi (2020)",
                          add_tags=["FANTASY", "re-read"], remove_tags=["fave"])
    assert not err, text
    assert fake.last("POST").url.raw_path == b"/book_metadata/a%20b.epub"
    assert meta["tags"] == ["fantasy", "re-read"] and meta["title"] == "Piranesi (2020)"
    err, text = await run(config, backend, "library_update_books", filenames=["a.epub", "b.epub"], author="X")
    assert err and "one book at a time" in text


def _uploads(fake, already=False):
    staged = []

    @fake.on("POST", "library", r"/upload_book")
    def upload(request, m):
        staged.append(request.content)
        return httpx.Response(200, json={"upload_id": f"u{len(staged)}", "title": "Dune", "author": "Frank Herbert",
                                         "cover_path": "c.jpg", "already_have": already})

    fake.on("POST", "library", r"/upload_book_metadata")(lambda r, m: httpx.Response(200, json={
        "message": "Book added", "book": {"filename": "Dune__Frank_Herbert.epub", "title": body(r)["title"], "author": body(r)["author"]}}))
    fake.on("DELETE", "library", r"/upload_book/u\d+")(lambda r, m: httpx.Response(200, json={"message": "Discarded"}))
    return staged


async def test_add_books_from_downloads_by_name_or_pattern(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "dune.epub").write_bytes(b"PK-dune")
    (tmp_path / "other.epub").write_bytes(b"PK-other")
    staged = _uploads(fake)
    err, text = await run(config, backend, "library_add_books", files=["dune.epub"], tags=["SF"])
    assert not err and text == "dune.epub: added Dune by Frank Herbert (filename=Dune__Frank_Herbert.epub)."
    assert b"PK-dune" in staged[0] and body(fake.last())["tags"] == ["SF"]
    err, text = await run(config, backend, "library_add_books", files=["*.epub"])
    assert text.count("added") == 2


async def test_add_books_says_whats_in_downloads_when_a_file_is_missing(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "piranesi.epub").write_bytes(b"PK")
    err, text = await run(config, backend, "library_add_books", files=["dune.epub"])
    assert not err and "There's no file at" in text and "piranesi.epub" in text
    assert fake.requests == []


async def test_add_books_skips_one_you_have_unless_asked(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "dune.epub").write_bytes(b"PK")
    _uploads(fake, already=True)
    err, text = await run(config, backend, "library_add_books", files=["dune.epub"])
    assert "skipped, Dune by Frank Herbert is already in the library" in text and fake.last().method == "DELETE"
    err, text = await run(config, backend, "library_add_books", files=["dune.epub"], even_if_owned=True)
    assert "added Dune" in text


async def test_add_books_refuses_private_links(config, backend, fake):
    err, text = await run(config, backend, "library_add_books", files=["https://127.0.0.1/book.epub", "http://example.com/b.epub"])
    assert "private network" in text and "must start with https://" in text and fake.requests == []


async def test_comics_shelf_and_series(config, backend, fake):
    fake.on("GET", "library", r"/comics/api/shelf")(lambda r, m: httpx.Response(200, json=[
        {"id": 3, "name": "Saga (2012)", "publisher": "Image", "issues": 12, "state": "reading", "line": "#4 · 50%", "next": "Continue Saga #4", "last_read": "x"}]))
    fake.on("GET", "library", r"/comics/api/series/3/issues")(lambda r, m: httpx.Response(200, json={
        "series": {"id": 3, "name": "Saga (2012)"}, "up_next": 41, "issues": [
            {"id": 40, "number": "3", "title": "", "has_file": True, "finished": True, "page": 0, "pages": 30},
            {"id": 41, "number": "4", "title": "Chapter Four", "has_file": True, "finished": False, "page": 14, "pages": 28},
            {"id": 42, "number": "5", "title": None, "has_file": False, "finished": False, "page": 0, "pages": None}]}))
    err, text = await run(config, backend, "library_list_comics")
    assert text == "series #3 Saga (2012) · Image · 12 issue(s) · reading: #4 · 50% · next: Continue Saga #4"
    err, text = await run(config, backend, "library_list_comics", series_id=3)
    assert text.splitlines() == ["series #3 Saga (2012) · up next: issue #4", "issue #3 · read",
                                 "issue #4 Chapter Four · at page 15 of 28", "issue #5 · not in the library"]


async def test_tapes_edit_playlist_does_it_all_in_one_call(config, backend, fake):
    @fake.on("POST", "tapes", r"/api/playlists/3/tracks")
    def add(request, m):
        tid = body(request)["track_id"]
        if tid == 9:
            return httpx.Response(404, json={"error": "That song isn't in the library any more."})
        return httpx.Response(200, json={"added": tid != 2, "tape": "Mix"})

    fake.on("PATCH", "tapes", r"/api/playlists/3")(lambda r, m: httpx.Response(200, json={"key": "3", "name": body(r)["name"]}))
    fake.on("DELETE", "tapes", r"/api/playlists/3/tracks/5")(lambda r, m: httpx.Response(204))
    fake.on("GET", "tapes", r"/api/playlists/3/tracks")(lambda r, m: httpx.Response(200, json=[{"id": i} for i in (1, 2, 6, 7)]))
    fake.on("PUT", "tapes", r"/api/playlists/3/order")(lambda r, m: httpx.Response(204))
    err, text = await run(config, backend, "tapes_edit_playlist", playlist_id=3, name="Road trip",
                          add_track_ids=[1, 2, 9], remove_track_ids=[5], order_track_ids=[7, 1])
    assert not err, text
    assert text.startswith("Playlist 3: renamed it 'Road trip', added 1 song(s) (not added: #9:")
    assert "took off 1 song(s), reordered it." in text
    assert body(fake.last("PUT")) == {"track_ids": [7, 1, 2, 6]}, "songs left out keep their place after"


async def test_tapes_edit_missing_playlist_is_an_error(config, backend, fake):
    fake.on("POST", "tapes", r"/api/playlists/3/tracks")(
        lambda r, m: httpx.Response(404, json={"error": "The requested URL was not found on the server."}))
    err, text = await run(config, backend, "tapes_edit_playlist", playlist_id=3, add_track_ids=[1])
    assert err and "Not found." in text


async def test_tapes_create_playlist_with_songs(config, backend, fake):
    fake.on("POST", "tapes", r"/api/playlists")(lambda r, m: httpx.Response(201, json={"key": "8", "name": "Calm"}))
    fake.on("POST", "tapes", r"/api/playlists/8/tracks")(lambda r, m: httpx.Response(200, json={"added": True}))
    err, text = await run(config, backend, "tapes_create_playlist", name="Calm", track_ids=[4, 5])
    assert text == "Created playlist key=8 'Calm' with 2 song(s)."


async def test_tapes_update_tracks_in_a_batch(config, backend, fake):
    @fake.on("PATCH", "tapes", r"/api/tracks/(\d+)")
    def patch(request, m):
        if m.group(1) == "3":
            return httpx.Response(404, json={"error": "That song isn't in the library any more."})
        return httpx.Response(200, json={"id": int(m.group(1)), "title": "x", **body(request)})

    err, text = await run(config, backend, "tapes_update_tracks", track_ids=[1, 2, 3], artist="Dominic Fike", album="-")
    assert text.startswith("Updated 2 song(s): artist 'Dominic Fike', album cleared. Not updated: #3:")
    err, text = await run(config, backend, "tapes_update_tracks", track_ids=[1, 2], title="One")
    assert err and "one song at a time" in text


async def test_tapes_download_onto_a_playlist(config, backend, fake):
    fake.on("POST", "tapes", r"/api/downloads")(lambda r, m: httpx.Response(201, json={
        "queued": 3, "playlist": "Road trip", "playlist_id": 4, "job_ids": [7, 8, 9]}))
    err, text = await run(config, backend, "tapes_download", url="https://www.youtube.com/playlist?list=x", playlist_id=4)
    assert body(fake.last()) == {"url": "https://www.youtube.com/playlist?list=x", "playlist_id": 4}
    assert text == "Queued 3 download(s) (#7, #8, #9). They'll go on the playlist 'Road trip' (key=4)."
    await run(config, backend, "tapes_download", url="https://youtu.be/x")
    assert body(fake.last())["playlist_id"] is None


async def test_tapes_search_youtube_gives_links_to_rip_and_channels_to_follow(config, backend, fake):
    @fake.on("GET", "tapes", r"/api/youtube/search")
    def search(request, m):
        assert request.url.params["q"] == "dwarkesh" and request.url.params["limit"] == "8"
        return httpx.Response(200, json=[
            {"title": "Episode 1", "url": "https://www.youtube.com/watch?v=a", "channel": "Dwarkesh",
             "channel_url": "https://www.youtube.com/@dwarkesh", "duration": 3600},
            {"title": "Clip", "url": "https://www.youtube.com/watch?v=b", "channel": "", "channel_url": "", "duration": None},
        ])

    err, text = await run(config, backend, "tapes_search_youtube", query="dwarkesh")
    assert not err, text
    first, second = text.splitlines()
    assert "https://www.youtube.com/watch?v=a" in first and "channel Dwarkesh https://www.youtube.com/@dwarkesh" in first
    assert "channel" not in second


async def test_tapes_search_youtube_with_no_results(config, backend, fake):
    fake.on("GET", "tapes", r"/api/youtube/search")(lambda r, m: httpx.Response(200, json=[]))
    err, text = await run(config, backend, "tapes_search_youtube", query="zzzz")
    assert not err and text == "Nothing on YouTube for 'zzzz'."


async def test_list_books_shows_each_books_status(config, backend, fake):
    fake.on("GET", "library", r"/load_more/0")(lambda r, m: httpx.Response(200, headers={"X-Total-Count": "3"}, json=[
        {"title": "A", "author": "X", "filename": "a.epub", "finished": True, "progress": None},
        {"title": "B", "author": "Y", "filename": "b.epub", "finished": False, "progress": 0.4234},
        {"title": "C", "author": "Z", "filename": "c.epub", "finished": False, "progress": None}]))
    err, text = await run(config, backend, "library_list_books", query="noir")
    assert text.splitlines() == ["Page 1 of 1 (3 books)", "A · X · filename=a.epub · finished",
                                 "B · Y · filename=b.epub · reading, 42%", "C · Z · filename=c.epub"]
    assert dict(fake.last().url.params) == {"q": "noir", "view": "all"}
