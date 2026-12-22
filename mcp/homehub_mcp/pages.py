"""A web page's bytes into its title and readable text."""

from __future__ import annotations

import re
from html.parser import HTMLParser

from .dom import VOID

SKIP = {"script", "style", "noscript", "template", "svg", "nav", "header", "footer", "aside", "form", "button", "iframe", "select"}
BLOCK = {"p", "div", "section", "article", "main", "ul", "ol", "table", "tr", "blockquote", "pre", "figure", "figcaption", "dl", "dt", "dd", "br", "hr"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


class _Text(HTMLParser):
    """The page's title and readable text; what's inside <main> or <article> is kept apart."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.all: list[str] = []
        self.main: list[str] = []
        self._open: list[str] = []

    def _add(self, text: str) -> None:
        self.all.append(text)
        if "main" in self._open or "article" in self._open:
            self.main.append(text)

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self._open.append(tag)
        if tag in HEADINGS:
            self._add("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self._add("\n- ")
        elif tag in ("td", "th"):
            self._add(" | ")
        elif tag in BLOCK:
            self._add("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in BLOCK:
            self._add("\n")

    def handle_endtag(self, tag):
        if tag in self._open:
            while self._open.pop() != tag:
                pass
        if tag in BLOCK or tag in HEADINGS:
            self._add("\n")

    def handle_data(self, data):
        if "title" in self._open and "svg" not in self._open:
            self.title += data
        elif not SKIP.intersection(self._open):
            self._add(re.sub(r"\s+", " ", data))


def _tidy(pieces: list[str]) -> str:
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in "".join(pieces).split("\n")]
    lines = ["" if line in ("-", "|") or re.fullmatch(r"#+", line) else line for line in lines]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def page_text(html: str) -> tuple[str, str]:
    """(title, text) of a page: its main part if it marks one with most of the text in it."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    whole, main = _tidy(parser.all), _tidy(parser.main)
    return " ".join(parser.title.split()), main if len(main) > max(200, len(whole) // 3) else whole


def decode(data: bytes, content_type: str) -> str:
    named = re.search(r"charset=[\"']?([\w-]+)", content_type, re.IGNORECASE)
    named = named or re.search(r"charset=[\"']?([\w-]+)", data[:4096].decode("ascii", "ignore"), re.IGNORECASE)
    try:
        return data.decode(named[1] if named else "utf-8", "replace")
    except LookupError:
        return data.decode("utf-8", "replace")
