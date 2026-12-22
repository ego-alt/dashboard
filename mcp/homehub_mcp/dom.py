"""A small HTML tree and a CSS-subset matcher, so a page can be inspected without a heavy
dependency. Selectors are tags, .class, #id, [attr] and [attr op value] (= ~= ^= $= *=),
in comma-separated groups of space-separated descendant chains."""

from __future__ import annotations

import re
from collections.abc import Iterator
from html.parser import HTMLParser

from .backend import AppError

VOID = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "col", "area", "base", "embed", "track"}
HIDDEN = {"script", "style", "noscript", "template", "head", "title"}
TOKEN = re.compile(r"""
    (?P<comma>\s*,\s*) | (?P<space>\s+) | (?P<tag>\*|[\w-]+) | \.(?P<cls>[\w-]+) | \#(?P<id>[\w-]+)
    | \[\s*(?P<attr>[\w:.-]+)\s*(?:(?P<op>[~^$*]?=)\s*(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\]\s"']+))\s*)?\]
""", re.VERBOSE)

Test = tuple[str, str, str]


class El:
    """One element: its tag, attributes, and child elements and text."""

    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: El | None = None) -> None:
        self.tag, self.attrs, self.parent = tag, attrs, parent
        self.children: list[El | str] = []

    def walk(self, skip: frozenset[str] | set[str] = frozenset()) -> Iterator[El | str]:
        """Everything inside, in page order, leaving out the tags in `skip`."""
        todo = self.children[::-1]
        while todo:
            node = todo.pop()
            if isinstance(node, El):
                if node.tag in skip:
                    continue
                todo.extend(reversed(node.children))
            yield node

    def text(self) -> str:
        """The visible text inside."""
        return " ".join("".join(node for node in self.walk(HIDDEN) if isinstance(node, str)).split())

    def attr(self, name: str) -> str:
        return self.attrs.get(name, "")


class _Build(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = El("#document", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.handle_endtag("a")
        self.handle_startendtag(tag, attrs)
        if tag not in VOID:
            self.stack.append(self.stack[-1].children[-1])

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(El(tag, {k: v or "" for k, v in attrs}, self.stack[-1]))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def parse(html: str) -> El:
    """Build a tree from markup; the returned element is the document root."""
    builder = _Build()
    builder.feed(html)
    builder.close()
    return builder.root


def _parse_selector(selector: str) -> list[list[list[Test]]]:
    """Groups of descendant chains of steps, each step a list of (operator, name, value) tests."""
    selector = selector.strip()
    groups: list[list[list[Test]]] = [[[]]]
    at = 0
    while at < len(selector):
        m = TOKEN.match(selector, at)
        if not m:
            raise AppError(f"Can't read that selector from {selector[at:at + 20]!r}. "
                           "Use tags, .class, #id and [attr=value], with spaces or commas between them.")
        at = m.end()
        step = groups[-1][-1]
        if m["comma"]:
            groups.append([[]])
        elif m["space"]:
            groups[-1].append([])
        elif m["tag"]:
            step.append(("tag", "", m["tag"].lower()))
        elif m["cls"]:
            step.append(("~=", "class", m["cls"]))
        elif m["id"]:
            step.append(("=", "id", m["id"]))
        else:
            step.append((m["op"] or "has", m["attr"].lower(), m["double"] or m["single"] or m["bare"] or ""))
    return [chain for chain in groups if all(chain)]


def _passes(el: El, test: Test) -> bool:
    op, name, value = test
    if op == "tag":
        return value in ("*", el.tag)
    if name not in el.attrs:
        return False
    have = el.attrs[name]
    match op:
        case "=":
            return have == value
        case "~=":
            return value in have.split()
        case "^=":
            return have.startswith(value)
        case "$=":
            return have.endswith(value)
        case "*=":
            return value in have
    return True


def _matches(el: El, chain: list[list[Test]]) -> bool:
    *above, last = chain
    if not all(_passes(el, test) for test in last):
        return False
    parent = el.parent
    while above and parent is not None:
        if all(_passes(parent, test) for test in above[-1]):
            above.pop()
        parent = parent.parent
    return not above


def select(root: El, selector: str) -> list[El]:
    """Every element under root that matches the selector, in page order."""
    groups = _parse_selector(selector)
    return [el for el in root.walk() if isinstance(el, El) and any(_matches(el, chain) for chain in groups)]
