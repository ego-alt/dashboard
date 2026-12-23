"""Library: books (EPUBs, identified by their filename) and comics (series and
their issues). Find and read about them, change your tags and reading status
many books at a time, and add books from files or links."""

from __future__ import annotations

import asyncio
import glob
import os
import pathlib
from typing import Annotated, Literal
from urllib.parse import quote, urlparse

from pydantic import Field

from mcp.server.mcpserver import MCPServer

from ..backend import AppError
from ..common import FETCH, IDEMPOTENT, READ, WRITE, Deps, page_count, parse_date
from ..constants import BOOKS_PER_PAGE, BOOKS_PER_UPDATE, BOOKS_SUGGESTED, MAX_COVER_BYTES, MAX_FILE_BYTES
from ..fetch import get

STATUS = {"unread": "Unread", "reading": "In Progress", "finished": "Finished"}
# The app's words back into the ones the tools take.
STATUS_NAME = {v: k for k, v in STATUS.items()}

FilenameArg = Annotated[
    str, Field(description="The book's filename, as library_search_books or library_list_books give it.")
]


def _f(filename: str) -> str:
    return quote(filename.strip(), safe="")


def _state(book: dict) -> str:
    when = f", last read {book['last_read'][:10]}" if book.get("last_read") else ""
    if book.get("finished"):
        return " · finished" + when
    if book.get("progress") is not None:
        return f" · reading, {round(book['progress'] * 100)}%" + when
    return ""


def _words(text: str) -> set[str]:
    return set("".join(c if c.isalnum() else " " for c in (text or "").lower()).split())


def _pick(results: list[dict], title: str, author: str) -> dict | None:
    """The Open Library result closest to what was asked for, or None when none
    has all the title's words (its subtitle aside) and, if given, the author's
    surname."""
    wanted = _words(title.split(":")[0]) or _words(title)
    surname = _words((author.split(",")[0].split() or [""])[-1])
    fits = [r for r in results if wanted <= _words(r.get("title")) and surname <= _words(r.get("author"))]
    return min(fits, key=lambda r: len(_words(r.get("title")) ^ _words(title)), default=None)


def _issue(i: dict) -> str:
    line = f"issue #{i['number']}" + (f" {i['title']}" if i.get("title") else "")
    if not i["has_file"]:
        return line + " · not in the library"
    if i["finished"]:
        return line + " · read"
    if i["page"]:
        return line + f" · at page {i['page'] + 1}" + (f" of {i['pages']}" if i.get("pages") else "")
    return line + " · unread"


async def _fetch(url: str) -> tuple[str, bytes]:
    """A book from a public https link: its file name and bytes."""
    book = await get(url, max_bytes=MAX_FILE_BYTES,
                     too_big=f"That file is over {MAX_FILE_BYTES // 1_000_000} MB, too big for a book.")
    name = os.path.basename(urlparse(book.url).path) or "book.epub"
    return (name if name.lower().endswith(".epub") else "book.epub"), book.data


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
            raise AppError(f"There's no issue #{key} in the library for this series (it has: {have}).")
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
    return f"{name}: added {book['title']} by {book['author']} (filename={book['filename']})."


def register(server: MCPServer, deps: Deps) -> None:
    downloads = os.path.expanduser(deps.config.downloads_dir)
    call = deps.app("library")

    def epubs_in_downloads() -> list[str]:
        paths = glob.glob(os.path.join(downloads, "*.epub"))
        return [os.path.basename(p) for p in sorted(paths, key=os.path.getmtime, reverse=True)]

    def local_paths(source: str) -> list[str]:
        """A path, a glob, or a bare file name looked up in Downloads."""
        path = os.path.expanduser(source)
        if not os.path.isabs(path):
            path = os.path.join(downloads, path)
        if any(c in path for c in "*?["):
            found = sorted(p for p in glob.glob(path) if p.lower().endswith(".epub"))
            if not found:
                raise AppError(f"No EPUB matches {source}.")
            return found
        if not os.path.isfile(path):
            names = epubs_in_downloads()[:BOOKS_SUGGESTED]
            hint = ("EPUBs in Downloads, newest first: " + ", ".join(names)) if names else "There are no EPUBs in Downloads."
            raise AppError(f"There's no file at {path}. {hint}")
        return [path]

    where = (
        "a path, a pattern like '*.epub', or a bare file name, looked up in the user's Downloads folder; "
        "or a public https:// link to an EPUB" if deps.local_files else "a public https:// link to an EPUB"
    )

    @server.tool(
        name="library_search_books",
        annotations=READ,
        description=(
            "Find particular books by title and/or author, e.g. to check whether the user owns one. "
            "Matches loosely (subtitles, editions, name order) and returns the closest books, best "
            "first, with their filenames. To browse by status, tag or reading dates, use "
            "library_list_books."
        ),
    )
    async def library_search_books(title: str = "", author: str = "") -> str:
        res = await call("GET", "/books", params={"title": title or None, "author": author or None})
        if not res["matches"]:
            return "No book in the library matches."
        return "\n".join(
            f"{m['title']} · {m['author']} · filename={m['filename']} · match {m['score']}"
            for m in res["matches"]
        )

    @server.tool(
        name="library_list_books",
        annotations=READ,
        description=(
            f"Browse the library {BOOKS_PER_PAGE} books a page, with each book's reading status and when the "
            "user last read it. Newest first, except 'reading' and 'finished', which go by last read. "
            "Filter by status, by one of the user's tags (exact, from library_list_tags), by words "
            "that must all appear in the title, author or a tag, and by when they last read it "
            "(days at home): 'what did I read in 2026' is status 'finished', from_date 2026-01-01, "
            "to_date 2026-12-31. To find a particular book by title, use library_search_books."
        ),
    )
    async def library_list_books(
        status: Literal["all", "unread", "reading", "finished"] = "all",
        tag: Annotated[str, Field(description="One tag, exactly, or ''.")] = "",
        query: Annotated[str, Field(description="Title, author or tag words, or ''.")] = "",
        from_date: Annotated[str, Field(description="Last read on or after, YYYY-MM-DD, or ''.")] = "",
        to_date: Annotated[str, Field(description="Last read on or before, YYYY-MM-DD, or ''.")] = "",
        page: Annotated[int, Field(ge=1)] = 1,
    ) -> str:
        for value, field in ((from_date, "from_date"), (to_date, "to_date")):
            if value:
                parse_date(value, field)
        offset = (page - 1) * BOOKS_PER_PAGE
        books, headers = await call(
            "GET", f"/load_more/{offset}",
            params={"q": query or None, "view": status, "tag": tag or None, "read_from": from_date or None,
                    "read_to": to_date or None, "tz": deps.config.timezone if (from_date or to_date) else None},
            with_headers=True,
        )
        total = int(headers.get("X-Total-Count", len(books)))
        if not books:
            return "No books." if page == 1 else f"No books on page {page} (there are {total})."
        lines = [f"{b['title']} · {b['author']} · filename={b['filename']}{_state(b)}" for b in books]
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
        return f"Saved {new['title']} by {new['author']}: status {STATUS_NAME.get(new['status'], new['status'])}, tags {', '.join(new['tags']) or 'none'}.{note}"

    picture = (
        "a public https:// link to the picture itself (not the page it's on), a path, or a bare file name in the "
        "user's Downloads folder" if deps.local_files else "a public https:// link to the picture itself, not the page it's on"
    )

    @server.tool(
        name="library_set_cover",
        annotations=FETCH,
        description=(
            f"Give a book a new cover, replacing the one it has. `image` is {picture}; JPG, PNG, WebP or GIF, "
            "ideally upright. It's saved inside the book's EPUB. Only admins can do this, and whoever added the book."
        ),
    )
    async def library_set_cover(filename: FilenameArg, image: Annotated[str, Field(min_length=1)]) -> str:
        too_big = f"That picture is over {MAX_COVER_BYTES // 1_000_000} MB, too big for a cover."
        image = image.strip()
        if image.startswith(("http://", "https://")):
            data = (await get(image, max_bytes=MAX_COVER_BYTES, too_big=too_big)).data
        elif not deps.local_files:
            raise AppError("Give a link to the picture: this server can't see the user's files.")
        else:
            path = pathlib.Path(downloads, os.path.expanduser(image))
            try:
                if path.stat().st_size > MAX_COVER_BYTES:
                    raise AppError(too_big)
                data = await asyncio.to_thread(path.read_bytes)
            except OSError as e:
                raise AppError(f"Couldn't read {path} ({e.strerror or e}).") from None
        await call("POST", "/update_cover", files={"cover": ("cover", data), "filename": (None, filename.strip())})
        return f"Changed the cover of {filename.strip()}."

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
        lines = []
        for source in files:
            try:
                if source.startswith(("http://", "https://")):
                    name, data = await _fetch(source)
                    lines.append(await add_book(call, name, data, title, author, tags, even_if_owned))
                    continue
                if not deps.local_files:
                    raise AppError("Only links can be added from here: this server can't see the user's files.")
                for path in local_paths(source):
                    try:
                        data = await asyncio.to_thread(pathlib.Path(path).read_bytes)
                    except OSError as e:
                        lines.append(f"{os.path.basename(path)}: couldn't read it ({e.strerror or e}).")
                        continue
                    lines.append(await add_book(call, os.path.basename(path), data, title, author, tags, even_if_owned))
            except AppError as e:
                lines.append(f"{source}: {e}")
        return "\n".join(lines)

    @server.tool(
        name="library_download_book",
        annotations=WRITE,
        description=(
            "Ask the home server for a book the library doesn't have. It looks the book up on "
            "Open Library, puts it on the wanted list and searches your indexers for an EPUB, "
            "grabbing the best match; the file is downloaded and imported on the home server, "
            "straight onto the shelves. If you already have the EPUB file or a link to it, use "
            "library_import_books instead. Progress shows in library_list_downloads. If the "
            "library already has it or is already downloading it, it says so instead."
        ),
    )
    async def library_download_book(
        title: Annotated[str, Field(description="The book's title.")],
        author: Annotated[str, Field(description="The author's name, or ''.")] = "",
    ) -> str:
        title = title.strip()
        if not title:
            raise AppError("Which book?")
        found = await call("GET", "/api/get/search/books", params={"q": f"{title} {author}".strip()})
        if found.get("error"):
            raise AppError(f"Open Library: {found['error']}")
        results = found.get("results") or []
        if not results:
            raise AppError(f"Open Library doesn't know a book called “{title}”.")
        pick = _pick(results, title, author)
        if pick is None:
            near = "; ".join(r["title"] + (f" by {r['author']}" if r.get("author") else "") for r in results[:BOOKS_SUGGESTED])
            raise AppError(f"No clear match, so nothing was asked for. Open Library has: {near}. Try again with one of these.")
        label = (pick.get("title") or title) + (f" by {pick['author']}" if pick.get("author") else "")
        if pick.get("status") == "have":
            return f"Already on the shelves: {label}."
        if pick.get("status") == "snatched":
            return f"Already downloading: {label}. library_list_downloads shows its progress."
        res = await call("POST", "/api/get/books", json={k: pick.get(k) for k in ("ol_key", "title", "author", "year", "cover_url")})
        try:
            grabbed = await call("POST", f"/api/wanted/book/{res['id']}/search")
        except AppError as e:
            return f"Asked for {label}, but the search didn't come back: {e}. The request is saved; library_list_downloads shows what happened to it."
        if grabbed.get("found") is False:
            return (
                f"Asked for {label}, but nothing fits yet ({grabbed.get('releases', 0)} release(s) "
                "found, none a match). It stays on the wanted list and is looked for again every few hours."
            )
        d = grabbed.get("download") or {}
        size = f" · {round(d['size'] / 1_000_000)} MB" if d.get("size") else ""
        return f"Grabbed “{d.get('title')}”{size}, downloading now. It lands on the shelves by itself; library_list_downloads shows progress."

    @server.tool(
        name="library_list_downloads",
        annotations=READ,
        description=(
            "What the home server is downloading for the library right now — books and comics, "
            "with progress — which books are still wanted, and recent downloads that failed or need "
            "attention. A finished download is already on the shelves; library_search_books finds it."
        ),
    )
    async def library_list_downloads() -> str:
        data = await call("GET", "/api/downloads")
        lines = []
        if data.get("paused"):
            lines.append("The download worker is stopped or its last run failed, so things may not be moving.")
        for d in data.get("active") or []:
            line = f"downloading: {d['title']}"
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
            lines.append(f"wanted: {w['title']}" + (f" by {w['author']}" if w.get("author") else "") + when)
        for d in data.get("attention") or []:
            lines.append(f"needs attention: {d['title']} · {d.get('error') or d['status']}")
        for problem in data.get("clients") or []:
            lines.append(f"download client: {problem}")
        return "\n".join(lines) or "Nothing downloading, nothing wanted."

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
