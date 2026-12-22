"""A small HTML tree and a CSS-subset matcher, so a page can be inspected and targeted
without a heavy dependency: build a tree from markup, pick elements by tag, .class, #id,
[attr] or an [attr op=value] match (= ^= $= *=; comma-separated groups, space-separated
descendant chains), and read their text back out."""

from __future__ import annotations

import re
from html.parser import HTMLParser

VOID = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "col", "area", "base", "embed", "track"}
HIDDEN = {"script", "style", "noscript", "template", "head", "title", "meta", "link"}


class El:
    """One element: its tag, attributes, and child elements and text."""

    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict | None = None, parent: El | None = None) -> None:
        self.tag, self.attrs, self.children, self.parent = tag, attrs or {}, [], parent

    def text(self) -> str:
        """The element's visible text, with scripts, styles and headings' chrome left out."""
        out: list[str] = []
        for child in self.children:
            if isinstance(child, str):
                if self.tag not in HIDDEN:
                    out.append(child)
            elif child.tag not in HIDDEN:
                out.append(child.text())
        return re.sub(r"\s+", " ", "".join(out)).strip()

    def attr(self, name: str) -> str:
        return self.attrs.get(name, "")

    def classes(self) -> set[str]:
        return set(self.attr("class").split())


class _Build(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = El("#document")
        self.stack: list[El] = [self.root]

    def handle_starttag(self, tag, attrs):
        el = El(tag, {k: (v if v is not None else "") for k, v in attrs}, self.stack[-1])
        self.stack[-1].children.append(el)
        if tag not in VOID:
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(El(tag, {k: (v if v is not None else "") for k, v in attrs}, self.stack[-1]))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if data:
            self.stack[-1].children.append(data)


def parse(html: str) -> El:
    """Build a tree from markup; the returned element is the document root."""
    builder = _Build()
    builder.feed(html)
    builder.close()
    return builder.root


class _Selector:
    """A compound selector: a tag, .class, #id, [attr] or [attr op=value], in any order."""

    def __init__(self, text: str) -> None:
        self.tag = ""
        self.classes: list[str] = []
        self.ids: list[str] = []
        self.attrs: list[tuple[str, str, str | None]] = []
        i = 0
        while i < len(text):
            c = text[i]
            if c in ".#":
                j = i + 1
                while j < len(text) and text[j] not in ".#[:":
                    j += 1
                (self.classes if c == "." else self.ids).append(text[i + 1:j])
                i = j
            elif c == "[":
                j = text.index("]", i)
                m = re.match(r"([\w:.-]+)\s*([~^$*]?=)\s*(.*)", text[i + 1:j])
                if m:
                    self.attrs.append((m[1], m[2], m[3].strip().strip("\"'")))
                else:
                    self.attrs.append((text[i + 1:j].strip(), "", None))
                i = j + 1
            else:
                j = i
                while j < len(text) and text[j] not in ".#[:":
                    j += 1
                self.tag += text[i:j].lower()
                i = j

    def matches(self, el: El) -> bool:
        if self.tag and el.tag != self.tag:
            return False
        classes = el.classes()
        if any(c not in classes for c in self.classes):
            return False
        if any(v not in el.attr("id").split() for v in self.ids):
            return False
        for name, op, val in self.attrs:
            if name not in el.attrs:
                return False
            if not op:
                continue
            have = el.attr(name)
            if ((op == "=" and have != val)
                    or (op == "^=" and not have.startswith(val))
                    or (op == "$=" and not have.endswith(val))
                    or (op == "*=" and val not in have)):
                return False
        return True


def select(root: El, selector: str) -> list[El]:
    """Every element under root matching a selector list: comma-separated groups of
    space-separated compounds (a descendant chain)."""
    found: list[El] = []
    seen: set[int] = set()
    for group in selector.split(","):
        steps = [_Selector(s) for s in group.split()]
        if not steps or not steps[-1].tag and not steps[-1].classes and not steps[-1].ids and not steps[-1].attrs:
            continue
        for el in _walk(root):
            if id(el) not in seen and _matches(el, steps):
                seen.add(id(el))
                found.append(el)
    return found


def _matches(el: El, steps: list[_Selector]) -> bool:
    if not steps[-1].matches(el):
        return False
    ancestor = el.parent
    while len(steps) > 1 and ancestor is not None:
        if _matches(ancestor, steps[:-1]):
            return True
        ancestor = ancestor.parent
    return len(steps) == 1


def _walk(el: El):
    yield el
    for child in el.children:
        if isinstance(child, El):
            yield from _walk(child)