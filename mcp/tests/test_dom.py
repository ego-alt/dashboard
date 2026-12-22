"""The small DOM: parsing, selecting by tag, class, id and attributes, and reading text."""

import pytest

from homehub_mcp import dom
from homehub_mcp.backend import AppError

HTML = """<html><head><title>Page Title</title></head>
<body><nav><a href="/home">Home</a></nav>
<main id="content">
<h1 class="lead">Hello <b>world</b></h1>
<a class="dl" href="/get/a.epub" download>Download</a>
<a href="/files/b.pdf?format=pdf">PDF</a>
<button role="button" onclick="go()">Go</button>
<input placeholder="search">
<script>evil()</script>
</main>
<footer><a href="/about">About</a></footer>
</body></html>"""


def test_selects_by_tag_class_and_id():
    root = dom.parse(HTML)
    assert len(dom.select(root, "a")) == 4
    assert len(dom.select(root, "main a")) == 2
    assert [e.attr("class") for e in dom.select(root, ".dl")] == ["dl"]
    assert len(dom.select(root, "#content")) == 1
    assert len(dom.select(root, "nav a")) == 1


def test_attribute_presence_and_operators():
    root = dom.parse(HTML)
    assert [e.attr("href") for e in dom.select(root, "a[href$=.epub]")] == ["/get/a.epub"]
    assert len(dom.select(root, "a[href^=/files]")) == 1
    assert len(dom.select(root, "a[href*=.pdf]")) == 1
    assert len(dom.select(root, "[download]")) == 1
    assert len(dom.select(root, "[role=button]")) == 1
    assert len(dom.select(root, "[onclick]")) == 1
    assert len(dom.select(root, "a[href]")) == 4


def test_groups_and_descendant_chains_deduplicate():
    root = dom.parse(HTML)
    assert len(dom.select(root, "main a, footer a")) == 3
    assert len(dom.select(root, "body main a")) == 2


def test_text_hides_scripts_and_titles():
    text = dom.parse(HTML).text()
    assert "Hello world" in text and "Download" in text and "About" in text
    assert "Page Title" not in text and "evil" not in text


def test_quoted_values_and_words():
    root = dom.parse('<a class="big dl" aria-label="Get, file">A</a>')
    assert len(dom.select(root, 'a[aria-label="Get, file"]')) == 1
    assert len(dom.select(root, "[class~=dl]")) == 1 and not dom.select(root, "[class~=d]")


@pytest.mark.parametrize("selector", ["a:hover", "main > a", "a[href", "."])
def test_unsupported_selectors_are_refused(selector):
    with pytest.raises(AppError, match="Can't read that selector"):
        dom.select(dom.parse(HTML), selector)


def test_deep_nesting_is_fine():
    root = dom.parse("<p>x" * 3000)
    assert len(dom.select(root, "p p")) == 2999 and len(root.text()) == 3000
