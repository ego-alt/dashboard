"""The web: search it (through the stack's SearXNG), read a page as text and download files."""

from __future__ import annotations

import asyncio
import pathlib
import re
from collections.abc import Awaitable
from typing import Annotated, Literal, TypeVar
from urllib.parse import urljoin

from pydantic import Field

from mcp.server.mcpserver import MCPServer

from .. import dom
from ..backend import AppError
from ..browser import browser_path, render
from ..common import FETCH, OUTSIDE, SEARCH, Deps, capped, page_count
from ..constants import (
    ELEMENTS_SHOWN,
    EXTRACT_CHARS,
    FETCH_FILE_TIMEOUT,
    LABEL_CHARS,
    MAX_FILE_BYTES,
    MAX_FILE_HOPS,
    MAX_PAGE_BYTES,
    MIN_PAGE_CHARS,
    OPEN_PAGE_TIMEOUT,
    PAGE_CHARS,
    READ_PAGE_TIMEOUT,
    RENDER_PAGE_TIMEOUT,
)
from ..fetch import Fetched, get
from ..files import TYPES, Link, file_name, links, same_file, save, sniff
from ..pages import decode, page_text
from .library import add_book

INTERACTIVE = "a[href], button, input, select, textarea, summary, [role=button], [onclick]"

T = TypeVar("T")


async def _within(seconds: float, work: Awaitable[T], late: str) -> T:
    """The work's result, or `late` as the error if it takes too long."""
    try:
        async with asyncio.timeout(seconds):
            return await work
    except TimeoutError:
        raise AppError(late) from None


async def _page(url: str) -> Fetched:
    return await get(url, max_bytes=MAX_PAGE_BYTES, too_big="That page is too big to read.", schemes=("https", "http"))


def _size(data: bytes) -> str:
    """How much data there is, in B, KB or MB."""
    n = len(data)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} MB"
    return f"{n / 1_000:.0f} KB" if n >= 1_000 else f"{n} B"


async def find_file(url: str, want: str) -> tuple[Fetched, str] | list[Link]:
    """The file a link leads to and its kind, or the page's file links when there's a choice to make."""
    picked = False
    for _ in range(MAX_FILE_HOPS):
        got = await get(url, max_bytes=MAX_FILE_BYTES, schemes=("https", "http"),
                        too_big=f"That file is over {MAX_FILE_BYTES // 1_000_000} MB, too big to fetch.")
        kind = sniff(got.url, got.headers, got.data)
        if kind != "page":
            if not kind:
                raise AppError("That link isn't a document, picture, audio or archive this tool saves "
                               f"({_size(got.data)}). Trying that link again won't help.")
            if want and kind != want:
                raise AppError(f"That link is a {kind} file ({_size(got.data)}), not {want}. "
                               "Trying that link again won't help.")
            return got, kind
        found, refresh = links(decode(got.data, got.headers.get("content-type", "")), got.url, want)
        if refresh and refresh != url and (picked or not found):
            url = refresh
            continue
        found = [link for link in found if link.url not in (url, got.url)]
        if not found and browser_path():
            found, _ = links(await render(got.url), got.url, want)
        if not found:
            raise AppError(f"There are no {want + ' ' if want else ''}file links on that page. "
                           "Trying that link again won't help.")
        if len(found) > 1 and not (want and same_file(found)):
            return found
        url, picked = found[0].url, True
    raise AppError("That link kept leading to other pages, never to a file.")


async def _view(url: str) -> tuple[str, str]:
    """(html, the url to resolve links against): rendered in the browser if there's one, else fetched as-is."""
    if browser_path():
        return await render(url), url
    page = await _page(url)
    return decode(page.data, page.headers.get("content-type", "")), page.url


def _describe(el: dom.El, base: str) -> str:
    """One interactive element as a line: its tag and type, its label, and the absolute link it points at."""
    label = el.text()[:LABEL_CHARS] or el.attr("placeholder") or el.attr("aria-label") or el.attr("alt") or el.attr("value")
    target = el.attr("href") or el.attr("action") or el.attr("src")
    bits = [el.tag + (f" {el.attr('type')}" if el.attr("type") else "")]
    if label:
        bits.append(f'"{label}"')
    if target:
        bits.append(f"→ {urljoin(base, target)}")
    return " ".join(bits)


def register(server: MCPServer, deps: Deps) -> None:
    @server.tool(
        name="web_search",
        annotations=SEARCH,
        description=(
            "Search the web. Each result has a title, link and short extract; web_read_page gives a "
            "result's full text. Search in the language the answer is likely written in. Never put "
            "anything private of the user's in a search."
        ),
    )
    async def web_search(
        query: Annotated[str, Field(min_length=1, max_length=300)],
        limit: Annotated[int, Field(ge=1, le=15)] = 6,
        period: Annotated[
            Literal["any", "day", "week", "month"], Field(description="Only pages from the last day, week or month.")
        ] = "any",
    ) -> str:
        params = {"q": query, "format": "json", "time_range": None if period == "any" else period}
        data = await deps.app("web")("GET", "/search", params=params)
        results = [r for r in data.get("results") or [] if re.match(r"https?://[^/]", str(r.get("url", "")))]
        if not results:
            if data.get("unresponsive_engines"):
                raise AppError("The search engines didn't answer. Try again in a few minutes.")
            return "Nothing found. Try other words."
        lines = [OUTSIDE]
        for r in results[:limit]:
            when = f" · {str(r['publishedDate'])[:10]}" if r.get("publishedDate") else ""
            extract = " ".join(str(r.get("content") or "").split())[:EXTRACT_CHARS]
            lines.append(f"{' '.join(str(r.get('title') or '').split())}{when}\n{r['url']}" + (f"\n{extract}" if extract else ""))
        return "\n\n".join(lines)

    @server.tool(
        name="web_read_page",
        annotations=SEARCH,
        description=(
            "Read a web page as plain text, from a link web_search gave or the user sent. Long pages "
            "come in parts. A page that's empty until its scripts run is opened in a browser. Can't sign in or read PDFs. "
            "For a page's links and controls, use web_open."
        ),
    )
    async def web_read_page(
        url: Annotated[str, Field(min_length=1, max_length=2000)],
        part: Annotated[int, Field(ge=1)] = 1,
    ) -> str:
        late = "That page took too long to answer."
        page = await _within(READ_PAGE_TIMEOUT, _page(url), late)
        kind = page.headers.get("content-type", "")
        if kind and not re.match(r"(text/|application/(xhtml|json|xml))", kind):
            raise AppError(f"That link is a file ({kind.split(';')[0]}), not a page to read.")
        text = decode(page.data, kind)
        title = ""
        if "html" in kind or not kind:
            title, text = await asyncio.to_thread(page_text, text)
            if len(text) < MIN_PAGE_CHARS and browser_path():
                title, text = await asyncio.to_thread(page_text, await _within(RENDER_PAGE_TIMEOUT, render(page.url), late))
        if len(text) < MIN_PAGE_CHARS:
            raise AppError("There's no readable text on that page. Try another result.")
        parts = page_count(len(text), PAGE_CHARS)
        if part > parts:
            raise AppError(f"That page has only {parts} part(s).")
        head = f"{title or 'Untitled'}\n{page.url}" + (f"\nPart {part} of {parts}" if parts > 1 else "")
        return f"{OUTSIDE}\n{head}\n\n{text[(part - 1) * PAGE_CHARS:part * PAGE_CHARS]}"

    @server.tool(
        name="web_open",
        annotations=SEARCH,
        description=(
            "Open a web page in a browser and report its title, text, and the links and controls on it — to "
            "find a link or a button on it; web_read_page is better for reading. Give a selector (such as 'main a[href]' or "
            "'a.download') to list just those elements."
        ),
    )
    async def web_open(
        url: Annotated[str, Field(min_length=1, max_length=2000)],
        selector: Annotated[str, Field(description="A CSS-like selector such as 'main a[href]' or '.download'; '' for the page's links and controls.")] = "",
    ) -> str:
        html, base = await _within(OPEN_PAGE_TIMEOUT, _view(url), "Opening that page took too long.")
        picked = selector.strip()
        title, text = await asyncio.to_thread(page_text, html)
        els = await asyncio.to_thread(lambda: dom.select(dom.parse(html), picked or INTERACTIVE))
        lines = [OUTSIDE, f"{title or 'Untitled'}\n{base}"]
        if text:
            lines.append(text[:PAGE_CHARS])
        lines.append(f"{len(els)} element(s)" + (f" matching {picked!r}" if picked else " interactive") + ":")
        lines.append(capped([_describe(el, base) for el in els], ELEMENTS_SHOWN))
        return "\n".join(lines)

    @server.tool(
        name="web_fetch_file",
        annotations=FETCH,
        description=(
            "Download a file from the web, given its link or the page that offers it. On a page it finds "
            "the file links itself, opening it in a browser if need be. If the page offers different files it "
            "downloads none and lists them: call again with the right link. `save_to` 'library' adds an EPUB to the "
            "user's books; 'downloads' saves any document, picture, audio or archive to their Downloads folder. "
            "Can't sign in, pay or solve CAPTCHAs."
        ),
    )
    async def web_fetch_file(
        url: Annotated[str, Field(min_length=1, max_length=2000)],
        save_to: Literal["library", "downloads"],
        file_type: Annotated[str, Field(description="The kind wanted, such as epub, pdf or mp3; '' for any.")] = "",
    ) -> str:
        want = file_type.strip().lstrip(".").lower() or ("epub" if save_to == "library" else "")
        if want and want not in TYPES:
            raise AppError(f"file_type is one of: {', '.join(TYPES)}.")
        if save_to == "library" and want != "epub":
            raise AppError("The library takes EPUB books only; use save_to 'downloads' for other files.")
        if save_to == "downloads" and not deps.local_files:
            raise AppError("There's no Downloads folder here; only save_to 'library' works.")
        found = await _within(FETCH_FILE_TIMEOUT, find_file(url, want), "That took too long, so nothing was saved.")
        if isinstance(found, list):
            lines = [f"{link.kind or 'perhaps a file'} · {link.text or '(no text)'} · {link.url}" for link in found]
            return "\n".join([OUTSIDE, "Nothing downloaded: the page offers several files. Call again with one of these links.", capped(lines, ELEMENTS_SHOWN)])
        file, kind = found
        name = file_name(file.url, file.headers, kind)
        if save_to == "library":
            return await add_book(deps.app("library"), name, file.data)
        folder = pathlib.Path(deps.config.downloads_dir).expanduser()
        path = await asyncio.to_thread(save, folder, name, file.data)
        return f"Saved {path} ({len(file.data) / 1_000_000:.1f} MB)."
