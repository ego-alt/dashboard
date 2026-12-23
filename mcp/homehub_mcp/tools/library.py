"""Library: books (EPUBs, identified by their filename) and comics (series and
their issues). Find and read about them, change your tags and reading status
many books at a time, and add books and comics from files or links."""

from __future__ import annotations

import asyncio
import glob
import os
import pathlib
import re
import unicodedata
from typing import Annotated, Literal
from urllib.parse import quote, urlparse

from pydantic import Field

from mcp.server.mcpserver import MCPServer

from ..backend import AppError
from ..common import FETCH, IDEMPOTENT, READ, WRITE, Deps, each, page_count, parse_date
from ..constants import BOOKS_AT_ONCE, BOOKS_PER_CALL, BOOKS_PER_PAGE, BOOKS_PER_SEARCH, BOOKS_PER_UPDATE, BOOKS_SUGGESTED, MAX_COVER_BYTES, MAX_FILE_BYTES, NUMBERS_SHOWN
from ..fetch import get

STATUS = {"unread": "Unread", "reading": "In Progress", "finished": "Finished"}
# The app's words back into the ones the tools take.
STATUS_NAME = {v: k for k, v in STATUS.items()}

COMIC_EXTS = (".cbz", ".cbr", ".cb7")

FilenameArg = Annotated[
    str, Field(description="The book's filename, as library_search_books or library_list_books give it.")
]


BookLines = Annotated[
    list[Annotated[str, Field(min_length=1)]],
    Field(min_length=1, max_length=BOOKS_PER_CALL, description="Each as 'Title | Author', or just 'Title'."),
]
MISSING = {"wanted": "wanted", "snatched": "downloading"}


def _pair(line: str) -> tuple[str, str]:
    """The two sides of 'this | that'; the second is '' without a bar."""
    first, _, second = line.rpartition("|") if "|" in line else (line, "", "")
    return first.strip(), second.strip()


def _f(filename: str) -> str:
    return quote(filename.strip(), safe="")


def _title(book: dict) -> str:
    return f"{book['title']} by {book['author']}" if book.get("author") else book["title"]


def _added(book: dict) -> str:
    return f" · added {book['added'][:10]}" if book.get("added") else ""


def _state(book: dict) -> str:
    when = f", last read {book['last_read'][:10]}" if book.get("last_read") else ""
    if book.get("finished"):
        return " · finished" + when
    if book.get("progress") is not None:
        return f" · reading, {round(book['progress'] * 100)}%" + when
    return ""


def _issue(i: dict) -> str:
    line = f"issue #{i['number']}" + (f" {i['title']}" if i.get("title") else "")
    if not i["has_file"]:
        return line + f" · {MISSING.get(i.get('status'), 'not in the library')}"
    if i["finished"]:
        return line + " · read"
    if i["page"]:
        return line + f" · at page {i['page'] + 1}" + (f" of {i['pages']}" if i.get("pages") else "")
    return line + " · unread"


def _numbers(numbers: list[str]) -> str:
    """'#1, #2, #3', the first ones when there are many."""
    shown = ", ".join(f"#{n}" for n in numbers[:NUMBERS_SHOWN])
    more = len(numbers) - NUMBERS_SHOWN
    return f"{shown} and {more} more" if more > 0 else shown


def _wanted_report(chosen: list[dict]) -> str:
    """What becomes of the issues someone asked for."""
    groups = {"asked for": [], "already in the library": [], "already downloading": [], "not out yet, so got when they are": []}
    for issue in chosen:
        if issue["has_file"]:
            fate = "already in the library"
        elif issue["status"] == "snatched":
            fate = "already downloading"
        else:
            fate = "asked for" if issue["released"] else "not out yet, so got when they are"
        groups[fate].append(issue["number"])
    return "; ".join(f"{fate}: {_numbers(numbers)}" for fate, numbers in groups.items() if numbers)


async def _fetch(url: str, exts: tuple[str, ...], kind: str) -> tuple[str, bytes]:
    """A file from a public https link: its file name and bytes."""
    fetched = await get(url, max_bytes=MAX_FILE_BYTES,
                        too_big=f"That file is over {MAX_FILE_BYTES // 1_000_000} MB, too big for a {kind}.")
    fallback = f"{kind}{exts[0]}"
    name = os.path.basename(urlparse(fetched.url).path) or fallback
    return (name if name.lower().endswith(exts) else fallback), fetched.data


def _series_key(name: str) -> str:
    """For comparing series names: 'The Saga (2012)' == 'saga'."""
    name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    name = re.sub(r"\([^)]*\)", " ", name).lower().replace("&", " and ")
    name = re.sub(r"[^\w\s]", "", name)
    name = re.sub(r"\b(the|a|an)\b", " ", name)
    return re.sub(r"\s+", " ", name).strip()


def _matching_series(wanted: str, options: list) -> int | None:
    """The id of the series among `options` (the [id, name] pairs the library
    offers) that `wanted` names, whatever the year in its display name."""
    key = _series_key(wanted)
    if not key:
        return None
    return next((sid for sid, name in options if _series_key(name) == key), None)


def _pick_issues(issues: list[dict], spec: str) -> list[dict]:
    """Issues (in reading order) named by '1-12', '3, 5, 7' or 'all'. A range runs
    in reading order from one number to the other, so '1-3' takes in a '2.5'."""
    if spec.strip().lower() == "all":
        return issues
    index = {i["number"].lstrip("#").lower(): n for n, i in enumerate(issues)}

    def find(number: str) -> int:
        key = number.strip().lstrip("#").lower()
        if key not in index:
            have = ", ".join(i["number"] for i in issues) or "none"
            raise AppError(f"There's no issue #{key} to choose in this series (there are: {have}).")
        return index[key]

    picked: list[int] = []
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        cut = part.find("-", 1)  # past the first character, so "-1" stays a number
        if cut > 0:
            lo, hi = sorted((find(part[:cut]), find(part[cut + 1:])))
            picked += range(lo, hi + 1)
        else:
            picked.append(find(part))
    return [issues[n] for n in sorted(set(picked))]


async def add_book(call, name: str, data: bytes, title: str = "", author: str = "", tags: list[str] | None = None,
                   even_if_owned: bool = False) -> str:
    """Upload an EPUB through `call` (the library's), and say what became of it."""
    staged = await call("POST", "/upload_book", files={"file": (name, data, "application/epub+zip")})
    found = f"{staged['title'] or '?'} by {staged['author'] or '?'}"
    if staged.get("already_have") and not even_if_owned:
        await call("DELETE", f"/upload_book/{staged['upload_id']}")
        return f"{name}: skipped, {found} is already in the library."
    res = await call("POST", "/upload_book_metadata", json={
        "upload_id": staged["upload_id"], "title": title or staged["title"], "author": author or staged["author"],
        "tags": tags or [], "cover_path": staged.get("cover_path"),
    })
    book = res["book"]
    return f"{name}: added {_title(book)} (filename={book['filename']})."


async def add_comic(call, name: str, data: bytes, series: str = "", number: str = "", replace: bool = False) -> str:
    """Upload a comic through `call` (the library's), file it as an issue of the series named, the one its
    file name matches or a new local one, and say what became of it."""
    staged = await call("POST", "/api/import/stage", files={"file": (name, data)})
    row = staged["file"]
    path = f"/api/import/stage/{quote(row['path'], safe='/')}"
    try:
        filing = await _filing(call, row, staged["series"], series, number, replace)
    except AppError:
        await call("DELETE", path)
        raise
    issue = await call("POST", path, json=filing)
    return f"{name}: shelved {issue['series']} #{issue['number']} (series #{issue['series_id']})."


async def _filing(call, row: dict, options: list, series: str, number: str, replace: bool) -> dict:
    """Where a staged comic goes, as the library takes it; AppError if that can't be told or is taken."""
    number = number.strip().lstrip("#") or row["parsed"]["number"]
    if not number:
        raise AppError("Couldn't read an issue number from it. Give the number.")
    if row["series"] and not series:
        series_id = row["series"]["id"]
    elif named := series or row["parsed"]["series"]:
        series_id = _matching_series(named, options)
    else:
        raise AppError(f"{row['reason'] or 'No series could be read from it.'} Give the series name.")
    if series_id is None:
        return {"new_series": named, "number": number}
    if not replace:
        found = await call("GET", f"/comics/api/series/{series_id}/issues")
        if any(i["has_file"] and i["number"] == (number.lstrip("0") or "0") for i in found["issues"]):
            raise AppError(f"skipped, {found['series']['name']} #{number} is already in the library.")
    return {"series_id": series_id, "number": number}


def register(server: MCPServer, deps: Deps) -> None:
    downloads = os.path.expanduser(deps.config.downloads_dir)
    call = deps.app("library")

    def files_in_downloads(exts: tuple[str, ...]) -> list[str]:
        paths = [p for p in glob.glob(os.path.join(downloads, "*")) if p.lower().endswith(exts)]
        return [os.path.basename(p) for p in sorted(paths, key=os.path.getmtime, reverse=True)]

    def local_paths(source: str, exts: tuple[str, ...], kind: str) -> list[str]:
        """A path, a glob, or a bare file name looked up in Downloads."""
        path = os.path.expanduser(source)
        if not os.path.isabs(path):
            path = os.path.join(downloads, path)
        if any(c in path for c in "*?["):
            found = sorted(p for p in glob.glob(path) if p.lower().endswith(exts))
            if not found:
                raise AppError(f"No {kind} matches {source}.")
            return found
        if not os.path.isfile(path):
            names = files_in_downloads(exts)[:BOOKS_SUGGESTED]
            hint = f"{kind}s in Downloads, newest first: " + ", ".join(names) if names else f"There are no {kind}s in Downloads."
            raise AppError(f"There's no file at {path}. {hint}")
        return [path]

    async def import_files(files: list[str], exts: tuple[str, ...], kinds: tuple[str, str], shelve) -> str:
        """Fetch or read each source, and let `shelve(name, data)` report on it.
        `kinds` names the format: for the too-big message, and for the Downloads hints."""
        fetch_kind, hint_kind = kinds
        lines = []
        for source in files:
            try:
                if source.startswith(("http://", "https://")):
                    name, data = await _fetch(source, exts, fetch_kind)
                    lines.append(await shelve(name, data))
                    continue
                if not deps.local_files:
                    raise AppError("Only links can be added from here: this server can't see the user's files.")
                for path in local_paths(source, exts, hint_kind):
                    try:
                        data = await asyncio.to_thread(pathlib.Path(path).read_bytes)
                    except OSError as e:
                        lines.append(f"{os.path.basename(path)}: couldn't read it ({e.strerror or e}).")
                        continue
                    lines.append(await shelve(os.path.basename(path), data))
            except AppError as e:
                lines.append(f"{source}: {e}")
        return "\n".join(lines)

    def where_for(example: str, thing: str) -> str:
        """Where each item in `files` may point, for the import tools' descriptions."""
        if not deps.local_files:
            return f"a public https:// link to {thing}"
        return (f"a path, a pattern like '{example}', or a bare file name, looked up in the user's "
                f"Downloads folder; or a public https:// link to {thing}")

    where = where_for("*.epub", "an EPUB")
    where_comics = where_for("*.cbz", "a comic")

    @server.tool(
        name="library_search_books",
        annotations=READ,
        description=(
            "Find particular books by title and/or author, e.g. to check which of a list the user owns. "
            "Matches loosely (subtitles, editions, name order) and returns the closest books, best "
            "first, with their filenames. To browse by status, tag or reading dates, use "
            "library_list_books."
        ),
    )
    async def library_search_books(
        books: Annotated[list[Annotated[str, Field(min_length=1)]], Field(
            min_length=1, max_length=BOOKS_PER_SEARCH, description="Each as 'Title | Author', 'Title', or '| Author'.")],
    ) -> str:
        async def search(line: str) -> str:
            title, author = _pair(line)
            res = await call("GET", "/books", params={"title": title or None, "author": author or None})
            if not res["matches"]:
                return f"'{line}': no book in the library matches."
            return "\n".join([f"'{line}':"] + [
                f"{m['title']} · {m['author']} · filename={m['filename']} · match {m['score']}" for m in res["matches"]
            ])

        return await each(books, search, BOOKS_AT_ONCE, between="\n\n")

    @server.tool(
        name="library_list_books",
        annotations=READ,
        description=(
            f"Browse the library {BOOKS_PER_PAGE} books a page, with the day each was added, its reading status and "
            "when the user last read it. Newest first, except 'reading' and 'finished', which go by last read. "
            "Filter by status, by one of the user's tags (exact, from library_list_tags), by words "
            "that must all appear in the title, author or a tag, by when they last read it and by when it was "
            "added (days at home): 'what did I read in 2026' is status 'finished', from_date 2026-01-01, "
            "to_date 2026-12-31; 'what's new this week' is added_from the first day. To find a particular book by title, use library_search_books."
        ),
    )
    async def library_list_books(
        status: Literal["all", "unread", "reading", "finished"] = "all",
        tag: Annotated[str, Field(description="One tag, exactly, or ''.")] = "",
        query: Annotated[str, Field(description="Title, author or tag words, or ''.")] = "",
        from_date: Annotated[str, Field(description="Last read on or after, YYYY-MM-DD, or ''.")] = "",
        to_date: Annotated[str, Field(description="Last read on or before, YYYY-MM-DD, or ''.")] = "",
        added_from: Annotated[str, Field(description="Added on or after, YYYY-MM-DD, or ''.")] = "",
        added_to: Annotated[str, Field(description="Added on or before, YYYY-MM-DD, or ''.")] = "",
        page: Annotated[int, Field(ge=1)] = 1,
    ) -> str:
        dates = {"from_date": from_date, "to_date": to_date, "added_from": added_from, "added_to": added_to}
        for field, value in dates.items():
            if value:
                parse_date(value, field)
        offset = (page - 1) * BOOKS_PER_PAGE
        books, headers = await call(
            "GET", f"/load_more/{offset}",
            params={"limit": BOOKS_PER_PAGE, "q": query or None, "view": status, "tag": tag or None, "read_from": from_date or None,
                    "read_to": to_date or None, "added_from": added_from or None, "added_to": added_to or None,
                    "tz": deps.config.timezone if any(dates.values()) else None},
            with_headers=True,
        )
        total = int(headers.get("X-Total-Count", len(books)))
        if not books:
            return "No books." if page == 1 else f"No books on page {page} (there are {total})."
        lines = [f"{b['title']} · {b['author']} · filename={b['filename']}{_added(b)}{_state(b)}" for b in books]
        pages = page_count(total, BOOKS_PER_PAGE)
        return f"Page {page} of {pages} ({total} book{'' if total == 1 else 's'})\n" + "\n".join(lines)

    @server.tool(
        name="library_get_book",
        annotations=READ,
        description="A book's details: title, author, the user's tags, reading status and place.",
    )
    async def library_get_book(filename: FilenameArg) -> str:
        m, b = await asyncio.gather(
            call("GET", f"/book_metadata/{_f(filename)}"), call("GET", f"/bookmark/{_f(filename)}")
        )
        lines = [
            f"{m['title']} · {m.get('author_display') or m['author']}",
            f"filename={m['filename']} · added {m['created_at'][:10]}",
            f"status: {STATUS_NAME.get(m['status'], m['status'])}" + (
                f" (chapter {b['chapter_index'] + 1})" if b.get("chapter_index") else ""
            ),
        ]
        lines.append("tags: " + (", ".join(m["tags"]) or "none"))
        return "\n".join(lines)

    @server.tool(
        name="library_update_books",
        annotations=IDEMPOTENT,
        description=(
            f"Change the user's own tags or reading status on one book or many at once (up to {BOOKS_PER_UPDATE}). "
            "Tags are added or removed, never replaced, so other tags stay (tags also say what a "
            "book is: Biography, Crime). Title and author are shared by everyone, only admins can "
            "change them, and only for one book at a time. Leave a field '' (or a tag list empty) "
            "to keep it as is."
        ),
    )
    async def library_update_books(
        filenames: Annotated[list[str], Field(min_length=1, max_length=BOOKS_PER_UPDATE, description="Filenames from library_search_books/list_books.")],
        status: Literal["", "unread", "reading", "finished"] = "",
        add_tags: list[str] = [],
        remove_tags: list[str] = [],
        title: str = "",
        author: str = "",
    ) -> str:
        if title or author:
            if len(filenames) != 1:
                raise AppError("Change a title or author one book at a time.")
            return await _retitle(filenames[0], status, add_tags, remove_tags, title, author)
        if not (status or add_tags or remove_tags):
            raise AppError("Say what to change: status, add_tags or remove_tags.")
        res = await call("POST", "/api/books/bulk", json={
            "filenames": filenames, "add_tags": add_tags, "remove_tags": remove_tags,
            "status": STATUS[status] if status else None,
        })
        did = []
        if add_tags:
            did.append("tagged " + ", ".join(add_tags))
        if remove_tags:
            did.append("untagged " + ", ".join(remove_tags))
        if status:
            did.append(f"marked {status}")
        msg = f"{len(res['updated'])} book(s) {' and '.join(did)}."
        if res["not_found"]:
            msg += " Not found: " + ", ".join(res["not_found"]) + "."
        return msg

    async def _retitle(filename, status, add_tags, remove_tags, title, author) -> str:
        cur = await call("GET", f"/book_metadata/{_f(filename)}")
        drop = {t.strip().lower() for t in remove_tags}
        tags = [t for t in cur["tags"] if t.lower() not in drop]
        for t in add_tags:
            if t.strip() and t.strip().lower() not in {x.lower() for x in tags}:
                tags.append(t.strip())
        body: dict = {"tags": tags, "title": title or cur["title"], "author": author or cur["author"]}
        if status:
            body["status"] = STATUS[status]
        await call("POST", f"/book_metadata/{_f(filename)}", json=body)
        # Shared fields are admin-only and silently kept for others: read back
        # to tell the model which happened.
        new = await call("GET", f"/book_metadata/{_f(filename)}")
        note = ""
        if (title and new["title"] != title) or (author and new["author"] != author):
            note = " (Title/author unchanged: only admins can edit them.)"
        return f"Saved {_title(new)}: status {STATUS_NAME.get(new['status'], new['status'])}, tags {', '.join(new['tags']) or 'none'}.{note}"

    picture = (
        "a public https:// link to the picture itself (not the page it's on), a path, or a bare file name in the "
        "user's Downloads folder" if deps.local_files else "a public https:// link to the picture itself, not the page it's on"
    )

    @server.tool(
        name="library_set_cover",
        annotations=FETCH,
        description=(
            f"Give books new covers, replacing the ones they have. Each picture is {picture}; JPG, PNG, WebP or GIF, "
            "ideally upright. It's saved inside the book's EPUB. Only admins can do this, and whoever added the book. "
            "Give every cover in one call; reports on each."
        ),
    )
    async def library_set_cover(
        covers: Annotated[list[Annotated[str, Field(min_length=1)]], Field(
            min_length=1, max_length=BOOKS_PER_CALL, description="Each as 'filename | picture', the book's filename first.")],
    ) -> str:
        too_big = f"That picture is over {MAX_COVER_BYTES // 1_000_000} MB, too big for a cover."

        async def picture_data(image: str) -> bytes:
            if image.startswith(("http://", "https://")):
                return (await get(image, max_bytes=MAX_COVER_BYTES, too_big=too_big)).data
            if not deps.local_files:
                raise AppError("Give a link to the picture: this server can't see the user's files.")
            path = pathlib.Path(downloads, os.path.expanduser(image))
            try:
                if path.stat().st_size > MAX_COVER_BYTES:
                    raise AppError(too_big)
                return await asyncio.to_thread(path.read_bytes)
            except OSError as e:
                raise AppError(f"Couldn't read {path} ({e.strerror or e}).") from None

        async def change(line: str) -> str:
            filename, image = _pair(line)
            if not filename or not image:
                raise AppError("Give the book's filename and its picture, as 'filename | picture'.")
            data = await picture_data(image)
            await call("POST", "/update_cover", files={"cover": ("cover", data), "filename": (None, filename)})
            return f"Changed the cover of {filename}."

        return await each(covers, change, BOOKS_AT_ONCE)

    @server.tool(
        name="library_import_books",
        annotations=FETCH,
        description=(
            f"Shelve EPUBs you already have. Each item in `files` is {where}. Only know the title? "
            "library_download_book asks the home server to find the book and shelve it itself. A book "
            "the library already has is skipped unless even_if_owned. Title, author and tags apply to "
            "every book added in this call; leave title and author '' to keep what each book's file "
            "says (give them only when adding one book). Reports what happened to each file."
        ),
    )
    async def library_import_books(
        files: Annotated[list[str], Field(min_length=1, max_length=50)],
        title: str = "",
        author: str = "",
        tags: list[str] = [],
        even_if_owned: bool = False,
    ) -> str:
        if (title or author) and len(files) != 1:
            raise AppError("Give a title or author only when adding one book.")
        return await import_files(files, (".epub",), ("book", "EPUB"),
                                  lambda name, data: add_book(call, name, data, title, author, tags, even_if_owned))

    @server.tool(
        name="library_download_book",
        annotations=WRITE,
        description=(
            "Ask the home server for books the library doesn't have, all of them in one call. It finds each on "
            "Open Library and puts it on the wanted list; the server then searches your indexers for an "
            "EPUB by itself, downloads the best match and shelves it, which takes minutes. "
            "library_list_downloads shows how it's going. If you already have the EPUB file or a "
            "link to it, use library_import_books instead. If the library already has the book it "
            "says which one; pass even_if_owned if that's a different book, or for another copy. "
            "Reports on each book."
        ),
    )
    async def library_download_book(books: BookLines, even_if_owned: bool = False) -> str:
        async def ask(line: str) -> str:
            title, author = _pair(line)
            request = {"title": title, "author": author, "even_if_owned": even_if_owned}
            answer = await call("POST", "/api/get/books/by-title", json=request)
            if answer["status"] == "have":
                owned = answer["owned"]
                return f"Already on the shelves: {_title(owned)} (filename={owned['filename']})."
            if answer["status"] == "snatched":
                return f"Already downloading: {_title(answer)}. library_list_downloads shows its progress."
            if not answer["can_search"]:
                return f"{_title(answer)} is on the wanted list, but there's no indexer to search yet: an admin adds one in the library's Settings."
            return f"Asked for {_title(answer)}. The server is searching for it now; library_list_downloads shows what it finds."

        return await each(books, ask, BOOKS_AT_ONCE)

    @server.tool(
        name="library_list_downloads",
        annotations=READ,
        description=(
            "What the home server is downloading for the library right now — books and comics, "
            "with progress — which books and issues are still wanted, and recent downloads that failed or need "
            "attention. A finished download is already on the shelves: library_search_books or "
            "library_get_series finds it. library_update_downloads stops or retries one."
        ),
    )
    async def library_list_downloads() -> str:
        data = await call("GET", "/api/downloads")
        lines = []
        if data.get("paused"):
            lines.append("The download worker is stopped or its last run failed, so things may not be moving.")
        for d in data.get("active") or []:
            line = f"download #{d['id']}: {d['title']}"
            if d.get("progress") is not None:
                line += f" · {round(d['progress'] * 100)}%"
            if d.get("size"):
                line += f" · {round(d['size'] / 1_000_000)} MB"
            line += f" · {d['status']}"
            if d.get("error"):
                line += f" · {d['error']}"
            lines.append(line)
        for w in data.get("wanted") or []:
            when = f" · last searched {w['searched_at'][:10]}" if w.get("searched_at") else ""
            lines.append(f"wanted: {_title(w)} (book #{w['id']}){when}")
        for w in data.get("wanted_comics") or []:
            when = f" · last searched {w['searched_at'][:10]}" if w.get("searched_at") else ""
            lines.append(f"wanted: {w['series']} (series #{w['series_id']}) {_numbers(w['numbers'])}{when}")
        for d in data.get("attention") or []:
            lines.append(f"needs attention: download #{d['id']} {d['title']} · {d.get('error') or d['status']}")
        for problem in data.get("clients") or []:
            lines.append(f"download client: {problem}")
        return "\n".join(lines) or "Nothing downloading, nothing wanted."

    @server.tool(
        name="library_update_downloads",
        annotations=WRITE,
        description=(
            "Stop or retry what the home server is getting for the library, by the ids library_list_downloads shows. "
            "'stop' cancels a download, and the server stops looking for that book or issue; it also takes wanted books, "
            "and issues of a comic series: '1-12', '3, 5', or 'all' to stop getting the series, new issues included. "
            "'retry' gives up on a download's file (stuck, failed or wrong) and tries another. "
            "Nothing already on the shelves is touched. Reports on each."
        ),
    )
    async def library_update_downloads(
        action: Literal["stop", "retry"],
        download_ids: Annotated[list[int], Field(max_length=50, description="Downloads, by id.")] = [],
        book_ids: Annotated[list[int], Field(max_length=50, description="Wanted books, by id; only to stop.")] = [],
        series_id: Annotated[int, Field(ge=0, description="A comic series, or 0; only to stop.")] = 0,
        issues: Annotated[str, Field(description="Which of the series' issues: '1-12', '3, 5' or 'all'.")] = "",
    ) -> str:
        if action == "retry" and (book_ids or series_id):
            raise AppError("Only downloads can be retried; wanted books and issues are looked for again by themselves.")
        if bool(series_id) != bool(issues.strip()):
            raise AppError("Give series_id and issues together.")
        if not (download_ids or book_ids or series_id):
            raise AppError("Say what to change: download_ids, book_ids, or series_id with issues.")

        listed = await call("GET", "/api/downloads")
        downloads_now = {d["id"]: d for d in [*(listed.get("active") or []), *(listed.get("attention") or [])]}
        wanted_now = {w["id"]: w for w in listed.get("wanted") or []}

        async def change_download(number: int) -> str:
            d = downloads_now.get(number)
            if d is None:
                raise AppError("it isn't downloading or waiting for attention now.")
            if action == "retry":
                tried = await call("POST", f"/api/downloads/{number}/retry")
                return f"download #{number}: " + (f"trying {tried['title']} instead (download #{tried['id']})." if tried.get("id") else tried["message"])
            if d.get("item"):
                await call("DELETE", f"/api/wanted/{d['kind']}/{d['item']['id']}")
                return f"download #{number}: stopped getting {d['item']['label']}."
            await call("POST", f"/api/downloads/{number}/cancel")
            return f"download #{number}: cancelled {d['title']}."

        async def stop_book(number: int) -> str:
            if number not in wanted_now:
                raise AppError("it isn't on the wanted list.")
            await call("DELETE", f"/api/wanted/book/{number}")
            return f"book #{number}: stopped looking for {_title(wanted_now[number])}."

        async def stop_series() -> str:
            data = await call("GET", f"/comics/api/series/{series_id}/issues")
            coming = [i for i in _pick_issues(data["issues"], issues) if not i["has_file"] and i["status"] in MISSING]
            whole = issues.strip().lower() == "all"
            if whole:
                await call("PATCH", f"/comics/api/series/{series_id}", json={"monitor": "none"})
            stopped, kept = [], []
            for issue in coming:
                if whole and issue["status"] == "wanted":
                    stopped.append(issue["number"])
                    continue
                try:
                    await call("DELETE", f"/api/wanted/comic/{issue['id']}")
                    stopped.append(issue["number"])
                except AppError as e:
                    kept.append(f"#{issue['number']}: {e}")
            said = [f"stopped getting {_numbers(stopped)}" if stopped else "none of those issues were wanted or downloading"]
            if whole:
                said.append("new issues won't be asked for either")
            return f"{data['series']['name']} (series #{series_id}): " + "; ".join(said + kept) + "."

        work = {f"download #{n}": change_download(n) for n in dict.fromkeys(download_ids)}
        work |= {f"book #{n}": stop_book(n) for n in dict.fromkeys(book_ids)}
        if series_id:
            work[f"series #{series_id}"] = stop_series()
        return await each(list(work), lambda name: work[name], 1)

    @server.tool(name="library_list_tags", annotations=READ,
                 description="All tags the user has put on books.")
    async def library_list_tags() -> str:
        tags = await call("GET", "/tags")
        return ", ".join(tags) or "No tags yet."

    @server.tool(
        name="library_list_comics",
        annotations=READ,
        description="The user's comic series with their ids, how far they've read each, and what's next.",
    )
    async def library_list_comics() -> str:
        shelf = await call("GET", "/comics/api/shelf")
        if not shelf:
            return "No comics yet."
        return "\n".join(
            f"series #{s['id']} {s['name']}" + (f" · {s['publisher']}" if s.get("publisher") else "")
            + f" · {s['issues']} issue(s) · {s['state']}: {s['line']} · next: {s['next']}"
            for s in shelf
        )

    @server.tool(
        name="library_get_series",
        annotations=READ,
        description="One comic series' issues in reading order, with which the user has read and where they are.",
    )
    async def library_get_series(series_id: Annotated[int, Field(ge=1)]) -> str:
        data = await call("GET", f"/comics/api/series/{series_id}/issues")
        head = f"series #{data['series']['id']} {data['series']['name']}"
        up_next = next((i for i in data["issues"] if i["id"] == data["up_next"] and not i["finished"]), None)
        if up_next:
            head += f" · up next: issue #{up_next['number']}"
        return head + "\n" + ("\n".join(_issue(i) for i in data["issues"]) or "No issues yet.")

    @server.tool(
        name="library_update_comics",
        annotations=IDEMPOTENT,
        description=(
            "Mark comic issues read or unread for the user. `issues` names issue numbers in one "
            "series (from library_get_series): '1-12' for a run, '3, 5, 7' for some, or 'all'."
        ),
    )
    async def library_update_comics(
        series_id: Annotated[int, Field(ge=1)],
        issues: Annotated[str, Field(min_length=1, description="'1-12', '3, 5, 7' or 'all'.")],
        state: Literal["read", "unread"] = "read",
    ) -> str:
        data = await call("GET", f"/comics/api/series/{series_id}/issues")
        have = [i for i in data["issues"] if i["has_file"]]
        chosen = _pick_issues(have, issues)
        for i in chosen:
            done = state == "read"
            page = max((i.get("pages") or 1) - 1, 0) if done else 0
            await call("PUT", f"/comics/api/issues/{i['id']}/progress", json={"page": page, "finished": done})
        numbers = ", ".join(f"#{i['number']}" for i in chosen)
        return f"Marked {len(chosen)} issue(s) of {data['series']['name']} {state}: {numbers}."

    @server.tool(
        name="library_download_comic",
        annotations=WRITE,
        description=(
            "Ask the home server for comic issues the library doesn't have. It follows the series "
            "(from ComicVine or Metron) and puts the issues on the wanted list; the server then "
            "searches your indexers by itself, downloads them and shelves them, which takes minutes. "
            "library_list_downloads shows how it's going. Several series often share a name: if it "
            "isn't clear which, nothing is followed and it lists them with ids to try again with. "
            "Single issues only, not trades or collected editions."
        ),
    )
    async def library_download_comic(
        series: Annotated[str, Field(min_length=1, description="The series' name, or an id this tool gave, like 'comicvine:49901'.")],
        issues: Annotated[str, Field(min_length=1, description=(
            "'1-12' for a run, '3, 5' for some, 'new' for those that come out from now on, or 'all' for "
            "every missing one and the new ones: a long series is a lot, so only when that's asked for."
        ))],
        year: Annotated[int, Field(ge=0, description="The year the series began, or 0.")] = 0,
    ) -> str:
        found = await call("POST", "/comics/api/series/by-name", json={"name": series, "year": year or None})
        name = f"{found['name']} (series #{found['id']})"
        monitor = {"new": "future", "all": "all"}.get(issues.strip().lower())
        if monitor:
            changed = await call("PATCH", f"/comics/api/series/{found['id']}", json={"monitor": monitor})
            which = "every missing issue" if monitor == "all" else "issues that come out from now on"
            said = f"Following {name} for {which}. Wanted now: {changed['wanted']}."
        else:
            try:
                chosen = _pick_issues(found["issues"], issues)
            except AppError as e:
                raise AppError(f"{name} is followed, but nothing was asked for. {e}") from None
            await call("POST", "/comics/api/issues/bulk", json={"ids": [i["id"] for i in chosen], "status": "wanted"})
            said = f"{name}, {_wanted_report(chosen)}."
        if not found["can_download"]:
            return f"{said} Nothing can download yet, though: an admin adds an indexer and a download client in the library's Settings."
        return f"{said} library_list_downloads shows what's found."

    @server.tool(
        name="library_import_comics",
        annotations=FETCH,
        description=(
            f"Shelve comic files you already have. Each item in `files` is {where_comics}. The series "
            "and issue number usually come from each file's name; `series` names the series they go "
            "to, an existing one of the same name or a new one the library makes for it, and `number` "
            "(one file only) says which issue it is. An issue the library already has is skipped unless "
            "replace. library_get_series shows where a file landed. "
            "library_download_comic asks the home server to find issues and download them itself. "
            "Reports what happened to each file."
        ),
    )
    async def library_import_comics(
        files: Annotated[list[str], Field(min_length=1, max_length=50)],
        series: str = "",
        number: str = "",
        replace: bool = False,
    ) -> str:
        if number and len(files) != 1:
            raise AppError("Give the issue number only when adding one comic.")
        return await import_files(files, COMIC_EXTS, ("comic", "comic"),
                                  lambda name, data: add_comic(call, name, data, series, number, replace))
