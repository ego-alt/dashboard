"""Tool behaviour that lives in the server rather than the apps: merging
partial updates, keeping lengths, tag maths, looping single-item endpoints."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from mcp import Client

from homehub_mcp import fetch
from homehub_mcp.server import build_server
from homehub_mcp.tools import library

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
    assert text.index("Moods and notes:") < text.index("Entries:") < text.index("entry #7 Dinner")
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
    err, text = await run(config, backend, "library_import_books", files=["dune.epub"], tags=["SF"])
    assert not err and text == "dune.epub: added Dune by Frank Herbert (filename=Dune__Frank_Herbert.epub)."
    assert b"PK-dune" in staged[0] and body(fake.last())["tags"] == ["SF"]
    err, text = await run(config, backend, "library_import_books", files=["*.epub"])
    assert text.count("added") == 2


async def test_add_books_says_whats_in_downloads_when_a_file_is_missing(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "piranesi.epub").write_bytes(b"PK")
    err, text = await run(config, backend, "library_import_books", files=["dune.epub"])
    assert not err and "There's no file at" in text and "piranesi.epub" in text
    assert fake.requests == []


async def test_add_books_skips_one_you_have_unless_asked(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "dune.epub").write_bytes(b"PK")
    _uploads(fake, already=True)
    err, text = await run(config, backend, "library_import_books", files=["dune.epub"])
    assert "skipped, Dune by Frank Herbert is already in the library" in text and fake.last().method == "DELETE"
    err, text = await run(config, backend, "library_import_books", files=["dune.epub"], even_if_owned=True)
    assert "added Dune" in text


async def test_add_books_refuses_private_links(config, backend, fake):
    err, text = await run(config, backend, "library_import_books", files=["https://127.0.0.1/book.epub", "http://example.com/b.epub"])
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
    err, text = await run(config, backend, "library_get_series", series_id=3)
    assert text.splitlines() == ["series #3 Saga (2012) · up next: issue #4", "issue #3 · read",
                                 "issue #4 Chapter Four · at page 15 of 28", "issue #5 · not in the library"]


def _comic_import(fake, **row_overrides):
    """The library's staging API: one staged file, and the filing that follows."""
    staged = []
    row = {"guess": 3, "path": "ab12cd/saga.cbz", "size": 6,
           "parsed": {"series": "Saga", "number": "4", "year": 2012},
           "issue": None, "series": {"id": 3, "name": "Saga (2012)"}, "reason": "", "name": "saga.cbz"}
    row.update(row_overrides)

    @fake.on("POST", "library", r"/api/import/stage")
    def stage(request, m):
        staged.append(request.content)
        return httpx.Response(200, json={"file": row, "series": [[3, "Saga (2012)"]]})

    filed = []

    @fake.on("POST", "library", r"/api/import/stage/.+")
    def file_it(request, m):
        filed.append(body(request))
        return httpx.Response(200, json={"id": 41, "series_id": 3, "series": "Saga (2012)", "number": "4",
                                         "title": "", "has_file": True, "pages": 24})

    fake.on("GET", "library", r"/comics/api/series/3/issues")(lambda r, m: httpx.Response(200, json={
        "series": {"id": 3, "name": "Saga (2012)"}, "issues": [{"number": "4", "has_file": False}, {"number": "5", "has_file": True}]}))
    fake.on("DELETE", "library", r"/api/import/stage/.+")(lambda r, m: httpx.Response(200, json={"ok": True}))
    return staged, filed


async def test_import_comics_skips_an_issue_you_have_unless_replacing(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "saga.cbz").write_bytes(b"PK-saga")
    _, filed = _comic_import(fake)
    err, text = await run(config, backend, "library_import_comics", files=["saga.cbz"], number="005")
    assert "skipped, Saga (2012) #005 is already in the library" in text and filed == []
    assert fake.last().method == "DELETE"
    err, text = await run(config, backend, "library_import_comics", files=["saga.cbz"], number="005", replace=True)
    assert "shelved" in text and filed == [{"series_id": 3, "number": "005"}]


async def test_import_comics_shelves_a_cbz_from_downloads(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "saga.cbz").write_bytes(b"PK-saga")
    staged, filed = _comic_import(fake)
    err, text = await run(config, backend, "library_import_comics", files=["saga.cbz"])
    assert not err, text
    assert text == "saga.cbz: shelved Saga (2012) #4 (series #3)."
    assert b"PK-saga" in staged[0]
    assert filed == [{"series_id": 3, "number": "4"}]
    err, text = await run(config, backend, "library_import_comics", files=["*.cbz"])
    assert text.count("shelved") == 1


async def test_import_comics_takes_a_number_only_for_one_file(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "saga.cbz").write_bytes(b"PK-saga")
    (tmp_path / "saga2.cbz").write_bytes(b"PK-saga2")
    _comic_import(fake)
    err, text = await run(config, backend, "library_import_comics", files=["saga.cbz", "saga2.cbz"], number="4")
    assert err and "only when adding one comic" in text
    assert fake.requests == []


async def test_import_comics_files_under_the_series_it_is_named_for(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "saga.cbz").write_bytes(b"PK-saga")
    _, filed = _comic_import(fake, series=None, parsed={"series": "The Saga", "number": "4", "year": 2012})
    err, text = await run(config, backend, "library_import_comics", files=["saga.cbz"], series="saga")
    assert not err, text
    assert filed == [{"series_id": 3, "number": "4"}]
    err, text = await run(config, backend, "library_import_comics", files=["saga.cbz"], series="Brand New")
    assert filed[-1] == {"new_series": "Brand New", "number": "4"}
    err, text = await run(config, backend, "library_import_comics", files=["saga.cbz"])
    assert not err, text
    assert filed[-1] == {"series_id": 3, "number": "4"}, "with no series named, the file's own name is matched"


async def test_import_comics_says_whats_in_downloads_when_a_file_is_missing(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "other.cbz").write_bytes(b"PK")
    _comic_import(fake)
    err, text = await run(config, backend, "library_import_comics", files=["saga.cbz"])
    assert not err and "There's no file at" in text and "other.cbz" in text
    assert fake.requests == []


async def test_import_comics_from_a_public_link(config, backend, fake, monkeypatch):
    staged, _ = _comic_import(fake)

    async def address(host, port=443):
        return "93.184.215.14"

    real = fetch.get
    monkeypatch.setattr(fetch, "public_address", address)
    monkeypatch.setattr(library, "get", lambda url, **kw: real(url, transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"PK-saga")), **kw))
    err, text = await run(config, backend, "library_import_comics", files=["https://a.test/saga.cbz"])
    assert not err, text
    assert b"PK-saga" in staged[0]


async def test_import_comics_asks_for_a_series_it_cannot_read(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "mystery.cbz").write_bytes(b"PK")
    _, filed = _comic_import(fake, series=None, parsed={"series": "", "number": "4", "year": None},
                             reason="Couldn't read a series name from it.")
    err, text = await run(config, backend, "library_import_comics", files=["mystery.cbz"])
    assert not err and "mystery.cbz:" in text and "Couldn't read a series name from it." in text
    assert filed == []
    assert fake.last().method == "DELETE", "the staged copy is let go"


async def test_tapes_update_playlist_does_it_all_and_reports_what_it_couldnt(config, backend, fake):
    @fake.on("POST", "tapes", r"/api/playlists/3/tracks")
    def add(request, m):
        tid = body(request)["track_id"]
        if tid == 9:
            return httpx.Response(404, json={"error": "That song isn't in the library any more."})
        return httpx.Response(200, json={"added": tid != 2, "tape": "Mix"})

    fake.on("PATCH", "tapes", r"/api/playlists/3")(lambda r, m: httpx.Response(200, json={"key": "3", "name": body(r)["name"]}))
    fake.on("DELETE", "tapes", r"/api/playlists/3/tracks/5")(lambda r, m: httpx.Response(204))
    fake.on("GET", "tapes", r"/api/playlists/3/tracks")(lambda r, m: httpx.Response(200, json=[{"id": i} for i in (1, 2, 5, 6, 7)]))
    fake.on("PUT", "tapes", r"/api/playlists/3/order")(lambda r, m: httpx.Response(204))
    err, text = await run(config, backend, "tapes_update_playlist", playlist_id=3, name="Road trip",
                          add_track_ids=[1, 2, 9], remove_track_ids=[5, 44], order_track_ids=[7, 1, 88])
    assert not err, text
    assert text.startswith("Playlist #3: renamed it 'Road trip', added 1 song(s), took off 1 song(s), reordered it. Problems: not added #9:")
    assert "#44 wasn't on it" in text and "#88 isn't on it, so not ordered" in text
    assert body(fake.last("PUT")) == {"track_ids": [7, 1, 2, 5, 6]}, "songs left out keep their place after"


async def test_tapes_update_missing_playlist_changes_nothing(config, backend, fake):
    err, text = await run(config, backend, "tapes_update_playlist", playlist_id=3, name="X", add_track_ids=[1])
    assert err and [r.method for r in fake.requests] == ["GET"]


async def test_tapes_create_playlist_with_songs(config, backend, fake):
    fake.on("POST", "tapes", r"/api/playlists")(lambda r, m: httpx.Response(201, json={"key": "8", "name": "Calm"}))
    fake.on("POST", "tapes", r"/api/playlists/8/tracks")(lambda r, m: httpx.Response(200, json={"added": True}))
    err, text = await run(config, backend, "tapes_create_playlist", name="Calm", track_ids=[4, 5])
    assert text == "Created playlist #8 'Calm' with 2 song(s)."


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
    url = "https://www.youtube.com/playlist?list=x"
    err, text = await run(config, backend, "tapes_download", urls=[url], playlist_id=4)
    assert body(fake.last()) == {"url": url, "playlist_id": 4}
    assert text == f"{url}: queued 3 download(s) (#7, #8, #9) for playlist #4 'Road trip'"
    await run(config, backend, "tapes_download", urls=["https://youtu.be/x"])
    assert body(fake.last())["playlist_id"] is None


async def test_tapes_download_says_when_the_queue_is_paused(config, backend, fake):
    fake.on("POST", "tapes", r"/api/downloads")(lambda r, m: httpx.Response(201, json={
        "queued": 1, "playlist": None, "playlist_id": None, "job_ids": [7],
        "paused": "paused: the music disk has 2.0 GB free"}))
    err, text = await run(config, backend, "tapes_download", urls=["https://youtu.be/x"])
    assert text == "https://youtu.be/x: queued 1 download(s) (#7); paused: the music disk has 2.0 GB free"


async def test_tapes_download_many_links_reports_each_one(config, backend, fake):
    @fake.on("POST", "tapes", r"/api/downloads")
    def rip(request, m):
        if "bad" in body(request)["url"]:
            return httpx.Response(400, json={"error": "That isn't a link."})
        return httpx.Response(201, json={"queued": 1, "job_ids": [len(fake.requests)]})

    a, bad, b = "https://youtu.be/a", "bad", "https://youtu.be/b"
    err, text = await run(config, backend, "tapes_download", urls=[a, bad, b, a])
    assert not err, text
    assert text.splitlines() == [f"{a}: queued 1 download(s) (#1)", "bad: not queued, That isn't a link.",
                                 f"{b}: queued 1 download(s) (#3)"]
    err, _ = await run(config, backend, "tapes_download", urls=[])
    assert err


async def test_tapes_search_youtube_gives_links_to_rip_and_channels_to_follow(config, backend, fake):
    @fake.on("GET", "tapes", r"/api/youtube/search")
    def search(request, m):
        assert request.url.params["q"] == "dwarkesh" and request.url.params["limit"] == "5"
        return httpx.Response(200, json=[
            {"title": "Episode 1", "url": "https://www.youtube.com/watch?v=a", "channel": "Dwarkesh",
             "channel_url": "https://www.youtube.com/@dwarkesh", "duration": 3600},
            {"title": "Clip", "url": "https://www.youtube.com/watch?v=b", "channel": "", "channel_url": "", "duration": None},
        ])

    err, text = await run(config, backend, "tapes_search_youtube", queries=["dwarkesh"])
    assert not err, text
    head, first, second = text.splitlines()
    assert head == "'dwarkesh':"
    assert "https://www.youtube.com/watch?v=a" in first and "channel Dwarkesh https://www.youtube.com/@dwarkesh" in first
    assert "channel" not in second


async def test_tapes_search_youtube_for_many_songs_keeps_their_order(config, backend, fake):
    @fake.on("GET", "tapes", r"/api/youtube/search")
    def search(request, m):
        q = request.url.params["q"]
        if q == "down":
            return httpx.Response(502, json={"error": "Couldn't search YouTube."})
        return httpx.Response(200, json=[] if q == "zzzz" else [
            {"title": q.upper(), "url": f"https://www.youtube.com/watch?v={q}", "channel": "", "duration": 60}])

    err, text = await run(config, backend, "tapes_search_youtube", queries=["a", "zzzz", "down", "b", "a"])
    assert not err, text
    assert text.split("\n\n") == ["'a':\nA · 1:00 · https://www.youtube.com/watch?v=a", "'zzzz': nothing found.",
                                  "down: Couldn't search YouTube.", "'b':\nB · 1:00 · https://www.youtube.com/watch?v=b"]


async def test_list_books_shows_each_books_status(config, backend, fake):
    fake.on("GET", "library", r"/load_more/0")(lambda r, m: httpx.Response(200, headers={"X-Total-Count": "3"}, json=[
        {"title": "A", "author": "X", "filename": "a.epub", "finished": True, "progress": None},
        {"title": "B", "author": "Y", "filename": "b.epub", "finished": False, "progress": 0.4234},
        {"title": "C", "author": "Z", "filename": "c.epub", "finished": False, "progress": None}]))
    err, text = await run(config, backend, "library_list_books", query="noir")
    assert text.splitlines() == ["Page 1 of 1 (3 books)", "A · X · filename=a.epub · finished",
                                 "B · Y · filename=b.epub · reading, 42%", "C · Z · filename=c.epub"]
    assert dict(fake.last().url.params) == {"limit": "100", "q": "noir", "view": "all"}


async def test_search_songs_newest_first_or_by_words(config, backend, fake):
    fake.on("GET", "tapes", r"/api/tracks")(lambda r, m: httpx.Response(200, json=[{"id": 1, "title": "Ocean", "artist": "Fike", "album": "", "duration": 125}]))
    err, text = await run(config, backend, "tapes_search", sort="recently_added", limit=5)
    assert text == "track #1 Ocean · Fike · 2:05" and dict(fake.last().url.params) == {"sort": "added", "limit": "5"}
    err, text = await run(config, backend, "tapes_search")
    assert err and "recently_added" in text


async def test_search_artists_and_albums_gives_exact_names(config, backend, fake):
    fake.on("GET", "tapes", r"/api/artists")(lambda r, m: httpx.Response(200, json=[{"name": "Dominic Fike", "count": 7}, {"name": "Fike", "count": 1}, {"name": "Other", "count": 2}]))
    fake.on("GET", "tapes", r"/api/albums")(lambda r, m: httpx.Response(200, json=[{"name": "Sunburn", "artist": "Dominic Fike", "count": 12}, {"name": "Blue", "artist": "", "count": 1}]))
    err, text = await run(config, backend, "tapes_search", query="fike", show="artists")
    assert text.splitlines() == ["Dominic Fike · 7 songs", "Fike · 1 song"]
    err, text = await run(config, backend, "tapes_search", query="fike", show="albums")
    assert text == "Sunburn · Dominic Fike · 12 songs", "album words match its artist too"
    err, text = await run(config, backend, "tapes_search", show="albums", limit=1)
    assert text.startswith("Sunburn") and "… 1 more." in text


async def test_listening_stats_reads_like_a_year_in_review(config, backend, fake):
    fake.on("GET", "tapes", r"/api/plays/summary")(lambda r, m: httpx.Response(200, json={
        "plays": 412, "songs": 80, "minutes": 1500,
        "tracks": [{"id": 1, "title": "Ocean", "artist": "Fike", "album": "Sunburn", "duration": 125, "plays": 40}],
        "artists": [{"name": "Fike", "plays": 120, "songs": 9}], "albums": [{"album": "Sunburn", "artist": "Fike", "plays": 90}]}))
    err, text = await run(config, backend, "tapes_listening_stats", from_date="2026-01-01", to_date="2026-12-31")
    assert text.splitlines() == ["2026-01-01 to 2026-12-31: 412 plays of 80 songs, about 25 hours.", "Top songs:",
                                 "  40× track #1 Ocean · Fike · Sunburn · 2:05", "Top artists: Fike (120)", "Top albums: Sunburn by Fike (90)"]
    assert dict(fake.last().url.params) == {"from": "2026-01-01", "to": "2026-12-31", "limit": "15", "tz": "Europe/London"}
    err, text = await run(config, backend, "tapes_listening_stats")
    assert text.startswith("All time: 412 plays") and fake.last().url.params["from"] == "2000-01-01"


async def test_now_playing(config, backend, fake):
    queue = [{"id": i, "title": f"Song {i}", "artist": "A", "album": "", "duration": 200} for i in range(1, 10)]
    fake.on("GET", "tapes", r"/api/playstate")(lambda r, m: httpx.Response(200, json={
        "queue": queue, "index": 1, "position": 61, "context": "music",
        "updated_at": (datetime.now(UTC) - timedelta(minutes=12)).isoformat(timespec="seconds")}))
    err, text = await run(config, backend, "tapes_now_playing")
    assert text.splitlines() == ["Now: track #2 Song 2 · A · 3:20, at 1:01", "The player last saved its place 12 minutes ago (it may be paused since).",
                                 "Next: Song 3; Song 4; Song 5; Song 6; Song 7 (+2 more)"]


async def test_rename_an_artist_suggests_close_names_then_reports_the_merge(config, backend, fake):
    @fake.on("GET", "tapes", r"/api/artists/rename-preview")
    def preview(request, m):
        found = request.url.params["old"] == "Fike"
        return httpx.Response(200, json={"name": "Dominic Fike", "tracks": 3 if found else 0, "merges_into": 7 if found else 0})

    fake.on("GET", "tapes", r"/api/artists")(lambda r, m: httpx.Response(200, json=[{"name": "Fike", "count": 3}, {"name": "Dominic Fike", "count": 7}]))
    fake.on("PATCH", "tapes", r"/api/artists")(lambda r, m: httpx.Response(200, json={"name": "Dominic Fike", "updated": 3, "track_ids": [1, 2, 3], "tag_failures": 0}))
    err, text = await run(config, backend, "tapes_rename", what="artist", name="fike", new_name="Dominic Fike")
    assert err and "Did you mean: Fike, Dominic Fike?" in text and fake.last().method == "GET"
    err, text = await run(config, backend, "tapes_rename", what="artist", name="Fike", new_name="dominic fike")
    assert text == "Renamed the artist 'Fike' to 'Dominic Fike' on 3 song(s), joining the 7 already under 'Dominic Fike'."


async def test_rename_an_album(config, backend, fake):
    fake.on("GET", "tapes", r"/api/albums")(lambda r, m: httpx.Response(200, json=[{"name": "Sunburn", "artist": "Fike", "count": 12}]))
    fake.on("PATCH", "tapes", r"/api/albums")(lambda r, m: httpx.Response(200, json={"album": body(r)["name"], "updated": 12}))
    err, text = await run(config, backend, "tapes_rename", what="album", name="sunburn", new_name="Sunburn (Deluxe)")
    assert err and "Did you mean: Sunburn?" in text
    err, text = await run(config, backend, "tapes_rename", what="album", name="Sunburn", new_name="Sunburn (Deluxe)")
    assert text == "Renamed the album 'Sunburn' to 'Sunburn (Deluxe)' on 12 song(s)."
    assert body(fake.last("PATCH")) == {"album": "Sunburn", "name": "Sunburn (Deluxe)"}


async def test_list_books_read_in_a_year(config, backend, fake):
    fake.on("GET", "library", r"/load_more/0")(lambda r, m: httpx.Response(200, headers={"X-Total-Count": "1"}, json=[
        {"title": "A", "author": "X", "filename": "a.epub", "finished": True, "progress": None, "last_read": "2026-03-01T12:00:00+00:00"}]))
    err, text = await run(config, backend, "library_list_books", status="finished", tag="Noir", from_date="2026-01-01", to_date="2026-12-31")
    assert text.splitlines()[1] == "A · X · filename=a.epub · finished, last read 2026-03-01"
    assert dict(fake.last().url.params) == {"limit": "100", "view": "finished", "tag": "Noir", "read_from": "2026-01-01", "read_to": "2026-12-31", "tz": "Europe/London"}
    err, text = await run(config, backend, "library_list_books", from_date="last year")
    assert err and "YYYY-MM-DD" in text


async def test_list_books_added_this_week(config, backend, fake):
    fake.on("GET", "library", r"/load_more/0")(lambda r, m: httpx.Response(200, headers={"X-Total-Count": "1"}, json=[
        {"title": "A", "author": "X", "filename": "a.epub", "finished": False, "progress": 0.1,
         "added": "2026-12-22T09:00:00+00:00", "last_read": "2026-12-23T12:00:00+00:00"}]))
    err, text = await run(config, backend, "library_list_books", added_from="2026-12-16")
    assert text.splitlines()[1] == "A · X · filename=a.epub · added 2026-12-22 · reading, 10%, last read 2026-12-23"
    assert dict(fake.last().url.params) == {"limit": "100", "view": "all", "added_from": "2026-12-16", "tz": "Europe/London"}
    err, text = await run(config, backend, "library_list_books", added_to="lately")
    assert err and "added_to" in text


def _saga(fake):
    numbers = ["1", "2", "2.5", "3", "4", "5"]
    fake.on("GET", "library", r"/comics/api/series/3/issues")(lambda r, m: httpx.Response(200, json={
        "series": {"id": 3, "name": "Saga"}, "up_next": 10, "issues": [
            {"id": 10 + n, "number": num, "has_file": num != "5", "finished": False, "page": 0, "pages": 24} for n, num in enumerate(numbers)]}))
    saved = []

    @fake.on("PUT", "library", r"/comics/api/issues/(\d+)/progress")
    def save(request, m):
        saved.append((int(m.group(1)), body(request)))
        return httpx.Response(200, json={})
    return saved


async def test_mark_comics_takes_ranges_and_lists(config, backend, fake):
    saved = _saga(fake)
    err, text = await run(config, backend, "library_update_comics", series_id=3, issues="1-3")
    assert text == "Marked 4 issue(s) of Saga read: #1, #2, #2.5, #3."
    assert saved[0] == (10, {"page": 23, "finished": True})
    saved.clear()
    err, text = await run(config, backend, "library_update_comics", series_id=3, issues="#4, 1", state="unread")
    assert [s[0] for s in saved] == [10, 14] and saved[0][1] == {"page": 0, "finished": False}
    err, text = await run(config, backend, "library_update_comics", series_id=3, issues="5")
    assert err and "no issue #5 to choose" in text and "1, 2, 2.5, 3, 4" in text


def _follows_saga(fake, can_download=True):
    def issue(n, **more):
        return {"id": 10 + n, "number": str(n), "has_file": False, "status": "skipped", "released": True, **more}

    issues = [issue(1, has_file=True, status="downloaded"), issue(2, status="snatched"), issue(3), issue(4), issue(5, released=False)]
    fake.on("POST", "library", r"/comics/api/series/by-name")(lambda r, m: httpx.Response(200, json={
        "id": 3, "name": "Saga (2012)", "issues": issues, "can_download": can_download}))
    fake.on("POST", "library", r"/comics/api/issues/bulk")(lambda r, m: httpx.Response(200, json={"changed": 3}))
    fake.on("PATCH", "library", r"/comics/api/series/3")(lambda r, m: httpx.Response(200, json={"monitor": "all", "wanted": 3}))


async def test_download_comic_asks_for_a_run_and_says_what_becomes_of_it(config, backend, fake):
    _follows_saga(fake)
    err, text = await run(config, backend, "library_download_comic", series="Saga", issues="1-5", year=2012)
    assert not err and text == (
        "Saga (2012) (series #3), asked for: #3, #4; already in the library: #1; already downloading: #2; "
        "not out yet, so got when they are: #5. library_list_downloads shows what's found.")
    assert body(fake.requests[0]) == {"name": "Saga", "year": 2012}
    assert body(fake.last()) == {"ids": [11, 12, 13, 14, 15], "status": "wanted"}


@pytest.mark.parametrize("issues, monitor", [("new", "future"), ("All", "all")])
async def test_download_comic_follows_for_new_or_all(config, backend, fake, issues, monitor):
    _follows_saga(fake, can_download=False)
    err, text = await run(config, backend, "library_download_comic", series="comicvine:49901", issues=issues)
    assert not err and "Wanted now: 3." in text and "Nothing can download yet" in text
    assert body(fake.last()) == {"monitor": monitor}


async def test_download_comic_asks_for_nothing_when_an_issue_doesnt_exist(config, backend, fake):
    _follows_saga(fake)
    err, text = await run(config, backend, "library_download_comic", series="Saga", issues="9")
    assert err and "is followed, but nothing was asked for" in text and "no issue #9" in text
    assert len(fake.requests) == 1


async def test_homehub_status(config, backend, fake):
    fake.on("GET", "dashboard", r"/stack/status")(lambda r, m: httpx.Response(200, json={
        "apps": [
            {"name": "tapes", "title": "Tapes", "kind": "app", "container_name": "tapes", "container": {"state": "healthy"},
             "pi": {"state": "live", "sha": "1dad86bc", "at": "2026-12-22T08:00:00Z"}, "latest": {"sha": "f78d6780"}, "queued": False, "uptime": 97.5},
        ],
        "helpers": [{"name": "searxng", "state": "down"}],
        "devices": [
            {"name": "Mac", "online": True, "metrics": {"cpu_percent": 13.4, "memory_used": 24, "memory_total": 32, "disk_used": 50, "disk_total": 200},
             "services": [{"name": "Agent", "state": "up", "running": "6d444acf", "unpushed": 2, "latest": {"sha": "b8b754d1"}}, {"name": "Splash", "state": "down", "uptime": 50}], "models": [{"name": "Q", "state": "up", "tokens_per_second": 71.2}]},
            {"name": "Old", "online": False, "last_seen": None}],
        "github_problem": None,
        "backup": {"available": True, "state": "failed", "finished_at": None, "error": "DNS lookup failed"},
        "system": {"cpu_percent": 4.2, "memory_percent": 61, "disk_percent": 31, "data_disk_percent": 40, "cpu_temp_c": 48.6}}))
    err, text = await run(config, backend, "homehub_status")
    lines = text.splitlines()
    assert lines[1].startswith("  Tapes: healthy, deployed 1dad86b ") and lines[1].endswith(", GitHub has newer f78d678, up 97.5% of the last 24h")
    assert lines[2:8] == [
        "Their helpers: searxng down", "Mac: online, CPU 13%, memory 75%, disk 25% full",
        "  Agent: up, running 6d444ac, GitHub has b8b754d, which waits for Deploy now, 2 commits not on GitHub",
        "  Splash: down, up 50% of the last 24h", "  model Q: up, 71 tokens/s on its last call", "Old: OFFLINE, last heard from ?"]
    assert lines[8] == "Backup: FAILED, last finished ?. Error: DNS lookup failed"
    assert lines[9] == "Pi: CPU 4%, memory 61%, SD card 31% full, media disk 40% full, 49°C"
    assert fake.last().headers["x-forwarded-user"] == "grey" and fake.last().url.host == "dash.test"


async def test_homehub_usage(config, backend, fake):
    day = {"date": "2026-12-25", "calls": 10, "input": 1000, "cached": 0, "output": 50}
    fake.on("GET", "dashboard", r"/models/usage")(lambda r, m: httpx.Response(200, json={
        "days": [day, day], "apps": [{"app": "Library", "days": [day]}, {"app": "other", "days": [day]}], "tools": [
            {"app": "chat", "tool": "web_search", "calls": 9, "failed": 0, "refused": 0, "scheduled": 4, "reasons": []},
            {"app": "chat", "tool": "web_fetch_file", "calls": 5, "failed": 3, "refused": 1, "scheduled": 0,
             "reasons": [{"reason": "The link answered 404.", "count": 3}]}]}))
    err, text = await run(config, backend, "homehub_usage", days=2)
    assert text.splitlines() == [
        "All model calls: 20 calls, 2,000 tokens in, 100 out", "  Library: 10 calls, 1,000 tokens in, 50 out",
        "  other: 10 calls, 1,000 tokens in, 50 out", "Tools, those that failed most first:",
        "  chat · web_fetch_file: 5 calls, 3 failed, 1 refused. Why: 3× The link answered 404.",
        "  chat · web_search: 9 calls, 4 more in scheduled jobs"]
    assert fake.last().url.params["days"] == "2"


async def test_homehub_logs(config, backend, fake):
    fake.on("GET", "dashboard", r"/stack/logs")(lambda r, m: httpx.Response(200, json={"logs": "started\n"}) if r.url.params["app"] == "tapes"
                                                else httpx.Response(404, json={"detail": "No app is called that. There are: tapes."}))
    assert await run(config, backend, "homehub_logs", app="tapes") == (False, "started")
    err, text = await run(config, backend, "homehub_logs", app="x")
    assert err and "There are: tapes." in text


async def test_playlists_are_numbers_everywhere(config, backend, fake):
    fake.on("GET", "tapes", r"/api/playlists")(lambda r, m: httpx.Response(200, json=[
        {"key": "all", "kind": "builtin", "name": "All Tracks", "count": 120}, {"key": "singles", "kind": "builtin", "name": "Singles", "count": 4},
        {"key": "albums", "kind": "browse", "name": "Albums", "count": 9}, {"key": "12", "kind": "user", "name": "Road trip", "count": 1}]))
    fake.on("GET", "tapes", r"/api/playlists/12/tracks")(lambda r, m: httpx.Response(200, json=[{"id": 5, "title": "Ocean", "artist": "", "album": "", "duration": 60}]))
    err, text = await run(config, backend, "tapes_list_playlists")
    assert text.splitlines() == ["The library has 120 songs.", "playlist #12 · Road trip · 1 song"]
    err, text = await run(config, backend, "tapes_get_playlist", playlist_id=12)
    assert text == "1 song\n1. track #5 Ocean · 1:00"


async def test_long_playlists_come_in_pages(config, backend, fake):
    fake.on("GET", "tapes", r"/api/playlists/4/tracks")(lambda r, m: httpx.Response(200, json=[
        {"id": i, "title": f"S{i}", "artist": "", "album": "", "duration": 60} for i in range(1, 171)]))
    err, text = await run(config, backend, "tapes_get_playlist", playlist_id=4, page=3)
    assert text.splitlines()[:2] == ["Page 3 of 3 (170 songs)", "161. track #161 S161 · 1:00"] and len(text.splitlines()) == 11
    err, text = await run(config, backend, "tapes_get_playlist", playlist_id=4, page=4)
    assert "There's no page 4" in text


async def test_loose_podcast_episodes_can_be_seen(config, backend, fake):
    fake.on("GET", "tapes", r"/api/podcast/episodes/loose")(lambda r, m: httpx.Response(200, json={"episodes": [
        {"id": 8, "title": "A talk", "played": False, "position": 30, "published_at": None, "duration": 600}]}))
    err, text = await run(config, backend, "tapes_get_podcast", show_id=0)
    assert text == "Loose episodes\nepisode #8 A talk · undated · 10:00 · in progress"


async def test_get_entry_gives_the_whole_note(config, backend, fake):
    long = "word " * 200
    fake.on("GET", "calendar", r"/events/7")(lambda r, m: httpx.Response(200, json={"status": "success", "event": {
        "id": 7, "name": "Trip", "start_time": "2026-10-16 09:00", "end_time": "2026-10-16 18:00", "notes": long + "\nEnd.", "subevents": []}}))
    err, text = await run(config, backend, "calendar_get_entry", id=7)
    assert text.startswith("entry #7 Trip") and "End." in text and "…" not in text


async def test_add_books_reports_an_unreadable_file_and_carries_on(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "locked.epub").mkdir()          # a folder named like a book can't be read
    (tmp_path / "dune.epub").write_bytes(b"PK")
    _uploads(fake)
    err, text = await run(config, backend, "library_import_books", files=["*.epub"])
    assert not err and "locked.epub: couldn't read it" in text and "dune.epub: added Dune" in text


async def test_book_status_comes_back_in_the_words_the_tools_take(config, backend, fake):
    fake.on("GET", "library", r"/book_metadata/a\.epub")(lambda r, m: httpx.Response(200, json={
        "title": "A", "author": "X", "filename": "a.epub", "created_at": "2026-01-01T00:00:00", "tags": [], "status": "In Progress"}))
    fake.on("GET", "library", r"/bookmark/a\.epub")(lambda r, m: httpx.Response(200, json={"chapter_index": 2}))
    err, text = await run(config, backend, "library_get_book", filename="a.epub")
    assert "status: reading (chapter 3)" in text


DUNE = {"title": "Dune", "author": "Frank Herbert"}


@pytest.mark.parametrize("answer, says", [
    ({"status": "wanted", "can_search": True}, "Asked for Dune by Frank Herbert. The server is searching"),
    ({"status": "wanted", "can_search": False}, "no indexer to search yet"),
    ({"status": "snatched", "can_search": True}, "Already downloading: Dune by Frank Herbert"),
    ({"status": "have", "owned": {**DUNE, "filename": "dune.epub"}}, "Already on the shelves: Dune by Frank Herbert (filename=dune.epub)"),
])
async def test_download_book_says_what_the_library_did(config, backend, fake, answer, says):
    fake.on("POST", "library", r"/api/get/books/by-title")(lambda r, m: httpx.Response(200, json={**DUNE, **answer}))
    err, text = await run(config, backend, "library_download_book", books=["dune | Herbert"])
    assert not err and says in text
    assert body(fake.last()) == {"title": "dune", "author": "Herbert", "even_if_owned": False} and len(fake.requests) == 1


async def test_download_book_passes_on_the_near_misses(config, backend, fake):
    fake.on("POST", "library", r"/api/get/books/by-title")(
        lambda r, m: httpx.Response(404, json={"error": "No clear match, so nothing was asked for. Open Library has: Dune Messiah."}))
    err, text = await run(config, backend, "library_download_book", books=["Dune"])
    assert err and "Open Library has: Dune Messiah" in text


async def test_download_book_asks_for_many_and_reports_each(config, backend, fake):
    @fake.on("POST", "library", r"/api/get/books/by-title")
    def ask(request, m):
        asked = body(request)
        if asked["title"] == "Nope":
            return httpx.Response(404, json={"error": "No clear match."})
        return httpx.Response(200, json={**asked, "status": "wanted", "can_search": True})

    err, text = await run(config, backend, "library_download_book", books=["Emma | Jane Austen", "Nope", "Stand by Me"])
    lines = text.splitlines()
    assert not err and len(lines) == 3
    assert lines[0].startswith("Asked for Emma by Jane Austen.") and lines[1] == "Nope: No clear match."
    assert lines[2].startswith("Asked for Stand by Me.")


async def test_search_books_says_which_of_a_list_are_owned(config, backend, fake):
    @fake.on("GET", "library", r"/books")
    def search(request, m):
        owned = request.url.params.get("title") == "Emma"
        return httpx.Response(200, json={"matches": [{"title": "Emma", "author": "Jane Austen", "filename": "emma.epub", "score": 100}] if owned else []})

    err, text = await run(config, backend, "library_search_books", books=["Emma | Austen", "| Le Guin"])
    assert not err and text.split("\n\n") == [
        "'Emma | Austen':\nEmma · Jane Austen · filename=emma.epub · match 100", "'| Le Guin': no book in the library matches."]
    assert {tuple(r.url.params.items()) for r in fake.requests} == {(("title", "Emma"), ("author", "Austen")), (("author", "Le Guin"),)}


def _getting(fake):
    dune = {"id": 5, "kind": "book", "title": "Dune.epub", "status": "downloading", "item": {"id": 8, "label": "Dune"}}
    saga = {"id": 6, "kind": "comic", "title": "Saga 002", "status": "failed", "item": {"id": 12, "label": "Saga #2"}}
    fake.on("GET", "library", r"/api/downloads")(lambda r, m: httpx.Response(200, json={
        "active": [dune], "attention": [saga], "wanted": [{"id": 9, "title": "Emma", "author": "Jane Austen"}]}))
    fake.on("DELETE", "library", r"/api/wanted/(book|comic)/(\d+)")(lambda r, m: httpx.Response(200, json={"ok": True}))
    fake.on("GET", "library", r"/comics/api/series/3/issues")(lambda r, m: httpx.Response(200, json={
        "series": {"id": 3, "name": "Saga"}, "up_next": None, "issues": [
            {"id": 11, "number": "1", "has_file": True, "status": "downloaded", "finished": True, "page": 0},
            {"id": 12, "number": "2", "has_file": False, "status": "snatched", "finished": False, "page": 0},
            {"id": 13, "number": "3", "has_file": False, "status": "wanted", "finished": False, "page": 0},
            {"id": 14, "number": "4", "has_file": False, "status": "skipped", "finished": False, "page": 0}]}))
    fake.on("PATCH", "library", r"/comics/api/series/3")(lambda r, m: httpx.Response(200, json={"monitor": "none", "wanted": 0}))


def _changes(fake):
    return [(r.method, r.url.path) for r in fake.requests if r.method != "GET"]


async def test_stop_downloads_and_wanted_books(config, backend, fake):
    _getting(fake)
    err, text = await run(config, backend, "library_update_downloads", action="stop", download_ids=[5, 77], book_ids=[9])
    assert not err and text.splitlines() == [
        "download #5: stopped getting Dune.", "download #77: it isn't downloading or waiting for attention now.",
        "book #9: stopped looking for Emma by Jane Austen."]
    assert _changes(fake) == [("DELETE", "/api/wanted/book/8"), ("DELETE", "/api/wanted/book/9")]


async def test_stop_some_issues_or_a_whole_series(config, backend, fake):
    _getting(fake)
    err, text = await run(config, backend, "library_update_downloads", action="stop", series_id=3, issues="1-4")
    assert not err and text == "Saga (series #3): stopped getting #2, #3."
    assert _changes(fake) == [("DELETE", "/api/wanted/comic/12"), ("DELETE", "/api/wanted/comic/13")]
    fake.requests.clear()
    err, text = await run(config, backend, "library_update_downloads", action="stop", series_id=3, issues="all")
    assert not err and text == "Saga (series #3): stopped getting #2, #3; new issues won't be asked for either."
    assert _changes(fake) == [("PATCH", "/comics/api/series/3"), ("DELETE", "/api/wanted/comic/12")]


@pytest.mark.parametrize("answer, says", [
    ({"id": 10, "title": "Saga 002 (webrip)"}, "download #6: trying Saga 002 (webrip) instead (download #10)."),
    ({"found": False, "message": "Nothing else yet. It'll be looked for again."}, "download #6: Nothing else yet. It'll be looked for again."),
])
async def test_retry_a_download(config, backend, fake, answer, says):
    _getting(fake)
    fake.on("POST", "library", r"/api/downloads/6/retry")(lambda r, m: httpx.Response(200, json=answer))
    assert await run(config, backend, "library_update_downloads", action="retry", download_ids=[6]) == (False, says)


@pytest.mark.parametrize("args, why", [
    ({"action": "retry", "book_ids": [9]}, "Only downloads can be retried"), ({"action": "stop"}, "Say what to change"),
    ({"action": "stop", "series_id": 3}, "together")])
async def test_update_downloads_refuses_unclear_calls(config, backend, fake, args, why):
    err, text = await run(config, backend, "library_update_downloads", **args)
    assert err and why in text and fake.requests == []


async def test_get_series_says_whats_coming(config, backend, fake):
    _getting(fake)
    err, text = await run(config, backend, "library_get_series", series_id=3)
    assert text.splitlines()[1:] == ["issue #1 · read", "issue #2 · downloading", "issue #3 · wanted", "issue #4 · not in the library"]


async def test_list_downloads_shows_progress_wanted_and_trouble(config, backend, fake):
    fake.on("GET", "library", r"/api/downloads")(lambda r, m: httpx.Response(200, json={
        "active": [{"id": 5, "title": "Dune (epub)", "progress": 0.25, "size": 2_000_000, "status": "downloading", "error": None}],
        "wanted": [{"id": 1, "title": "Piranesi", "author": "Susanna Clarke", "searched_at": "2026-12-22T10:00:00+00:00"}],
        "wanted_comics": [{"series_id": 3, "series": "Saga (2012)", "numbers": ["1", "2"], "searched_at": None}],
        "attention": [{"id": 6, "title": "Emma (epub)", "status": "failed", "error": "Too slow"}],
        "clients": ["qBittorrent isn't answering."], "paused": False}))
    err, text = await run(config, backend, "library_list_downloads")
    assert not err and text.splitlines() == [
        "download #5: Dune (epub) · 25% · 2 MB · downloading",
        "wanted: Piranesi by Susanna Clarke (book #1) · last searched 2026-12-22",
        "wanted: Saga (2012) (series #3) #1, #2",
        "needs attention: download #6 Emma (epub) · Too slow",
        "download client: qBittorrent isn't answering.",
    ]


async def test_set_cover_sends_a_picture_from_downloads(config, backend, fake, tmp_path):
    config = replace(config, downloads_dir=str(tmp_path))
    (tmp_path / "dune.png").write_bytes(b"PNG-dune")
    fake.on("POST", "library", r"/update_cover")(lambda r, m: httpx.Response(200, json={"cover": "/c", "thumb": "/t"}))
    err, text = await run(config, backend, "library_set_cover", covers=["Dune.epub | dune.png"])
    assert not err and text == "Changed the cover of Dune.epub."
    sent = fake.last().content
    assert b"PNG-dune" in sent and b'name="filename"\r\n\r\nDune.epub' in sent
    err, text = await run(config, backend, "library_set_cover", covers=["Dune.epub | gone.png"])
    assert err and "Couldn't read" in text and len(fake.requests) == 1


async def test_set_cover_refuses_private_links_and_passes_on_the_apps_answer(config, backend, fake, tmp_path):
    err, text = await run(config, backend, "library_set_cover", covers=["Dune.epub | https://127.0.0.1/c.png"])
    assert err and "private network" in text and fake.requests == []
    (tmp_path / "page.png").write_bytes(b"<html>")
    fake.on("POST", "library", r"/update_cover")(lambda r, m: httpx.Response(400, json={"error": "That isn't a picture."}))
    err, text = await run(config, backend, "library_set_cover", covers=[f"Dune.epub | {tmp_path / 'page.png'}"])
    assert err and "That isn't a picture." in text
