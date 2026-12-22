"""Files on the web: find the ones a page links to, tell what a download is, and save it.

Links are found by web standards alone: a link's `download` attribute, its declared
type, its file extension, or where the page refreshes to.
Failing those, links that say they are one ("View PDF", /pdf/123) and file addresses
in the data the page's scripts carry."""

from __future__ import annotations

import os
import pathlib
import re
from dataclasses import dataclass
from email.message import Message
from urllib.parse import unquote, urljoin, urlsplit

from . import dom
from .backend import AppError
from .constants import FILE_NAME_CHARS, LINK_TEXT_CHARS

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


def _full(base: str, href: str) -> str:
    """A link's whole address, or '' if it isn't a web one."""
    try:
        url = urljoin(base, href.strip()).split("#")[0]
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
            out.setdefault(url, Link(url, kind, name[:LINK_TEXT_CHARS]))
    return out


def links(html: str, base: str, want: str = "") -> tuple[list[Link], str]:
    """(the page's file links, of one kind if asked, and the address it refreshes to or '')."""
    root = dom.parse(html)
    for el in dom.select(root, "base[href]")[:1]:
        base = urljoin(base, el.attr("href"))
    refresh = ""
    for el in dom.select(root, "meta[http-equiv]"):
        to = re.search(r"url\s*=\s*['\"]?([^'\"]+)", el.attr("content"), re.IGNORECASE)
        if to and el.attr("http-equiv").lower() == "refresh":
            refresh = _full(base, to[1])
    out: dict[str, Link] = {}
    maybe: dict[str, Link] = {}
    word = re.compile(rf"(?<![a-z0-9]){want or 'download'}(?![a-z0-9])", re.IGNORECASE)
    for a in dom.select(root, "a[href]"):
        url = _full(base, a.attr("href")) if a.attr("href") else ""
        if not url:
            continue
        marked = "download" in a.attrs
        kind = kind_of_type(a.attr("type")) or kind_of_name(a.attr("download")) or kind_of_name(url)
        said = " ".join((a.text() or a.attr("title")).split())[:LINK_TEXT_CHARS]
        if not kind and (word.search(said) or word.search(urlsplit(url)._replace(netloc="").geturl())):
            maybe.setdefault(url, Link(url, "", said))
        if kind == want if want else marked or (kind and kind not in QUIET):
            out.setdefault(url, Link(url, kind, said))
    if not out:
        scripts = "\n".join(el.text() for el in dom.select(root, "script"))
        maybe = _in_scripts(scripts, want) | maybe
    return list((out or maybe).values()), refresh


def file_name(url: str, headers, kind: str) -> str:
    """A safe name for a download: the server's, else the link's."""
    name = _sent_name(headers) or _base_name(url) or "download"
    name = re.sub(r"[\x00-\x1f/\\:]+", "_", os.path.basename(name.replace("\\", "/"))).lstrip(".")[:FILE_NAME_CHARS] or "download"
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


def same_file(found: list[Link]) -> bool:
    """Whether the links are one file's variants (a.epub, a_large.epub) rather than different files."""
    stems = sorted((_base_name(link.url).split(".")[0].lower() for link in found), key=len)
    return bool(stems[0]) and all(re.match(re.escape(stems[0]) + r"(?![a-z0-9])", s) for s in stems)


def save(folder: pathlib.Path, name: str, data: bytes) -> pathlib.Path:
    """Write a new file, numbering the name if it's taken."""
    folder.mkdir(parents=True, exist_ok=True)
    stem, ext = os.path.splitext(name)
    for n in range(1, 1000):
        path = folder / (name if n == 1 else f"{stem} ({n}){ext}")
        try:
            with path.open("xb") as f:
                f.write(data)
            return path
        except FileExistsError:
            pass
    raise AppError(f"There are too many files called {name} already.")
