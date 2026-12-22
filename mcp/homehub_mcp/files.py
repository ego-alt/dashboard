"""Find the files a web page links to, by web standards alone: a link's `download`
attribute, its declared type, its file extension, or where the page refreshes to.
Failing those, links that say they are one ("View PDF", /pdf/123) and file addresses
in the data the page's scripts carry."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from email.message import Message
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit

TYPES = {
    "epub": "application/epub+zip", "pdf": "application/pdf", "mobi": "application/x-mobipocket-ebook",
    "azw3": "application/vnd.amazon.ebook", "cbz": "application/vnd.comicbook+zip", "cbr": "application/vnd.comicbook-rar",
    "txt": "text/plain", "md": "text/markdown", "rtf": "application/rtf", "csv": "text/csv", "json": "application/json",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "odt": "application/vnd.oasis.opendocument.text", "zip": "application/zip",
    "mp3": "audio/mpeg", "m4a": "audio/mp4", "m4b": "audio/x-m4b", "flac": "audio/flac", "ogg": "audio/ogg", "wav": "audio/wav",
    "mp4": "video/mp4", "jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp", "ics": "text/calendar",
}
BY_TYPE = {v: k for k, v in TYPES.items()} | {"audio/x-flac": "flac", "audio/x-wav": "wav", "audio/x-m4a": "m4a", "application/x-cbz": "cbz"}
# Pictures and data are on every page, so they only count when asked for or marked as downloads.
QUIET = {"jpg", "png", "gif", "webp", "json", "ics"}


@dataclass(frozen=True)
class Link:
    url: str
    kind: str
    text: str


def kind_of_name(name: str) -> str:
    """The kind a file name or link ends in ('' when it isn't one of ours)."""
    ext = os.path.splitext(unquote(urlsplit(name).path))[1].lstrip(".").lower()
    ext = {"jpeg": "jpg"}.get(ext, ext)
    return ext if ext in TYPES else ""


def _base_name(url: str) -> str:
    return unquote(os.path.basename(urlsplit(url).path))


def _sent_name(headers) -> str:
    """The file name the server gave, or ''."""
    message = Message()
    message["content-disposition"] = headers.get("content-disposition", "")
    return message.get_filename() or ""


def kind_of_type(content_type: str) -> str:
    return BY_TYPE.get(content_type.split(";")[0].strip().lower(), "")


class _Links(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base, self.found, self.refresh = base, [], ""
        self._open: dict | None = None
        self._script = False
        self.scripts: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        self._script = tag == "script"
        if tag == "base" and a.get("href"):
            self.base = urljoin(self.base, a["href"])
        elif tag == "meta" and a.get("http-equiv", "").lower() == "refresh":
            to = re.search(r"url\s*=\s*['\"]?([^'\"]+)", a.get("content", ""), re.IGNORECASE)
            self.refresh = self._full(to[1]) if to else self.refresh
        elif tag == "a" and a.get("href"):
            self._open = {"href": a["href"], "type": a.get("type", ""), "download": a.get("download"), "text": a.get("title", ""), "said": ""}
            self.found.append(self._open)

    def handle_endtag(self, tag):
        if tag == "a":
            self._open = None
        elif tag == "script":
            self._script = False

    def handle_data(self, data):
        if self._script:
            self.scripts.append(data)
        elif self._open is not None:
            self._open["said"] += data

    def _full(self, href: str) -> str:
        try:
            url = urljoin(self.base, href.strip()).split("#")[0]
        except ValueError:
            return ""
        return url if re.match(r"https?://[^/]", url) else ""


def _in_scripts(script: str, want: str) -> dict[str, Link]:
    """File addresses written out in a script's data, JSON escapes undone."""
    text = re.sub(r"\\+u00([0-7][0-9a-f])", lambda m: chr(int(m[1], 16)), script, flags=re.IGNORECASE)
    text = re.sub(r"\\+/", "/", text)
    out: dict[str, Link] = {}
    for url in re.findall(r"https?://[^\s\"'`<>\\]+", text):
        try:
            url = url.split("#")[0]
            kind, name = kind_of_name(url), _base_name(url)
        except ValueError:
            continue
        if kind and (kind == want if want else kind not in QUIET):
            out.setdefault(url, Link(url, kind, name[:100]))
    return out


def links(html: str, base: str, want: str = "") -> tuple[list[Link], str]:
    """(the page's file links, of one kind if asked, and the address it refreshes to or '')."""
    parser = _Links(base)
    parser.feed(html)
    parser.close()
    out: dict[str, Link] = {}
    maybe: dict[str, Link] = {}
    word = re.compile(rf"(?<![a-z0-9]){want or 'download'}(?![a-z0-9])", re.IGNORECASE)
    for a in parser.found:
        url = parser._full(a["href"])
        kind = kind_of_type(a["type"]) or kind_of_name(a["download"] or "") or kind_of_name(url)
        said = " ".join((a["said"].strip() or a["text"]).split())[:100]
        if url and not kind and (word.search(said) or word.search(urlsplit(url)._replace(netloc="").geturl())):
            maybe.setdefault(url, Link(url, "", said))
        if not url or (want and kind != want) or (not kind and a["download"] is None):
            continue
        if kind in QUIET and not want and a["download"] is None:
            continue
        out.setdefault(url, Link(url, kind, said))
    if not out:
        maybe = _in_scripts("\n".join(parser.scripts), want) | maybe
    return list((out or maybe).values()), parser.refresh


def file_name(url: str, headers, kind: str) -> str:
    """A safe name for a download: the server's, else the link's."""
    name = _sent_name(headers) or _base_name(url) or "download"
    name = re.sub(r"[\x00-\x1f/\\:]+", "_", os.path.basename(name.replace("\\", "/"))).lstrip(".")[:150] or "download"
    return name if not kind or kind_of_name(name) == kind else f"{name}.{kind}"


def sniff(url: str, headers, data: bytes) -> str:
    """What a download really is: 'page', one of TYPES, or '' for anything else."""
    declared = headers.get("content-type", "")
    start = data[:1024].lstrip().lower()
    if start.startswith((b"<!doctype html", b"<html")) or (start.startswith(b"<?xml") and b"<html" in start):
        return "page"
    if data[:4] == b"PK\x03\x04" and b"mimetypeapplication/epub+zip" in data[:200]:
        return "epub"
    if data[:5] == b"%PDF-":
        return "pdf"
    kind = kind_of_name(_sent_name(headers)) or kind_of_type(declared) or kind_of_name(url)
    if kind in ("epub", "pdf"):
        return ""
    if not kind and re.match(r"(text/html|application/xhtml)", declared):
        return "page"
    return kind
