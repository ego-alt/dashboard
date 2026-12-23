"""Web search and page reading, with SearXNG, DNS and the pages faked."""

import asyncio

import httpx
import pytest

from homehub_mcp import fetch
from homehub_mcp.backend import AppError
from homehub_mcp.tools import web

from .test_tools import run

pytestmark = pytest.mark.anyio


@pytest.fixture
def pages(monkeypatch):
    """url → response; every host resolves to a public address but the .home ones."""
    served, asked = {}, []

    async def address(host, port=443):
        if host.endswith(".home"):
            raise AppError("That link points into a private network; only public links can be fetched.")
        return "93.184.215.14"

    def handler(request):
        asked.append(request)
        return served[f"{request.url.scheme}://{request.headers['host']}{request.url.raw_path.decode()}"]

    real = fetch.get
    monkeypatch.setattr(fetch, "public_address", address)
    monkeypatch.setattr(web, "get", lambda url, **kw: real(url, transport=httpx.MockTransport(handler), **kw))
    served["asked"] = asked
    return served


async def test_search_gives_titles_links_and_extracts(config, backend, fake):
    @fake.on("GET", "web", r"/search")
    def search(request, m):
        assert dict(request.url.params) == {"q": "dim sum", "format": "json", "time_range": "week"}
        assert "x-forwarded-user" not in request.headers and "x-internal-auth" not in request.headers
        return httpx.Response(200, json={"results": [
            {"title": "Best  dim sum", "url": "https://a.test/1", "content": "Try\nthis.", "publishedDate": "2026-12-20T10:00:00"},
            {"title": "Broken", "url": "http:///go/x", "content": ""}, {"title": "Two", "url": "https://b.test", "content": None}]})

    err, text = await run(config, backend, "web_search", query="dim sum", period="week")
    assert not err, text
    assert text.split("\n\n")[1:] == ["Best dim sum · 2026-12-20\nhttps://a.test/1\nTry this.", "Two\nhttps://b.test"]


async def test_search_says_whether_nothing_was_found_or_nobody_answered(config, backend, fake):
    answer = {"results": []}
    fake.on("GET", "web", r"/search")(lambda r, m: httpx.Response(200, json=answer))
    assert await run(config, backend, "web_search", query="zz") == (False, "Nothing found. Try other words.")
    answer["unresponsive_engines"] = [["yahoo", "timeout"]]
    err, text = await run(config, backend, "web_search", query="zz")
    assert err and "didn't answer" in text


async def test_page_text_keeps_the_article():
    title, text = web.page_text(
        "<html><head><title>My  page</title><style>x{}</style></head><body><nav>Menu</nav><div>Cookie notice</div>"
        "<article><h2>Tea &amp; cake</h2><p>One <b>two</b><br>three<img src=x></p><ul><li>a<li>b</ul>"
        "<script>evil()</script><p>" + "long " * 60 + "</p></article><footer>Foot</footer></body></html>")
    assert title == "My page"
    assert text.startswith("## Tea & cake\n\nOne two\nthree") and "\n- a\n- b" in text
    assert not any(x in text for x in ("Menu", "Cookie", "evil", "Foot"))


async def test_read_page_in_parts_and_after_a_redirect(config, backend, pages):
    pages["https://a.test/x?q=1"] = httpx.Response(302, headers={"location": "/y"})
    pages["https://a.test/y"] = httpx.Response(200, headers={"content-type": "text/html"}, content=("<title>T</title><p>" + "字" * 13_000).encode("big5"))
    pages["https://a.test/y"].headers["content-type"] = "text/html; charset=big5"
    err, text = await run(config, backend, "web_read_page", url="https://a.test/x?q=1")
    assert not err and text.startswith(web.OUTSIDE + "\nT\nhttps://a.test/y\nPart 1 of 2\n\n字字"), text[:200]
    sent = pages["asked"][-1]
    assert sent.url.host == "93.184.215.14" and sent.extensions["sni_hostname"] == "a.test"


@pytest.mark.parametrize("url, why", [
    ("https://router.home/", "private network"), ("https://hop.test/", "private network"), ("file:///etc/passwd", "must start with"),
    ("https://a.test:8443/", "usual web ports"), ("https://a.test/pdf", "application/pdf"), ("https://a.test/empty", "no readable text"),
    ("https://a.test/gone", "404"), ("https://[bad", "isn't a link")])
async def test_read_page_refuses(config, backend, pages, monkeypatch, url, why):
    monkeypatch.setattr(web, "browser_path", lambda: None)
    pages["https://hop.test/"] = httpx.Response(302, headers={"location": "https://router.home/admin"})
    pages["https://a.test/pdf"] = httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF")
    pages["https://a.test/empty"] = httpx.Response(200, headers={"content-type": "text/html"}, content=b"<div id=app></div>")
    pages["https://a.test/gone"] = httpx.Response(404)
    err, text = await run(config, backend, "web_read_page", url=url)
    assert err and why in text


async def test_read_page_opens_a_browser_when_scripts_write_the_page(config, backend, pages, monkeypatch):
    opened = []

    async def render(url):
        opened.append(url)
        return "<title>App</title><main><p>Written by a script, once the browser has run it.</p></main>"

    monkeypatch.setattr(web, "browser_path", lambda: "/browser")
    monkeypatch.setattr(web, "render", render)
    pages["https://a.test/app"] = httpx.Response(200, headers={"content-type": "text/html"}, text="<div id=app></div>")
    err, text = await run(config, backend, "web_read_page", url="https://a.test/app")
    assert not err and "App\nhttps://a.test/app" in text and "Written by a script" in text
    assert opened == ["https://a.test/app"]


@pytest.mark.parametrize("host", ["127.0.0.1", "192.168.1.1", "100.64.0.1", "::1", "169.254.169.254"])
async def test_private_addresses_are_refused(host):
    with pytest.raises(AppError, match="private network"):
        await fetch.public_address(host)


async def test_a_vpns_stand_in_address_is_looked_up_for_real(monkeypatch):
    real = {"site.test": ["93.184.215.14"], "sneaky.test": ["192.168.8.1"], "gone.test": []}

    async def getaddrinfo(host, port, **kw):
        return [(None, None, None, "", ("198.18.0.9", port))]

    async def lookup(host):
        return real[host]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(fetch, "_real_addresses", lookup)
    assert await fetch.public_address("site.test") == "93.184.215.14"
    with pytest.raises(AppError, match="private network"):
        await fetch.public_address("sneaky.test")
    with pytest.raises(AppError, match="Couldn't find"):
        await fetch.public_address("gone.test")


async def test_open_lists_the_links_and_controls(config, backend, pages, monkeypatch):
    monkeypatch.setattr(web, "browser_path", lambda: None)
    pages["https://a.test/book"] = httpx.Response(200, headers={"content-type": "text/html"}, text=(
        "<title>Tea</title><main><a href='/get/tea.epub' download>Download EPUB</a>"
        "<a href='/about'>About</a><input placeholder='search'></main>"))
    err, text = await run(config, backend, "web_open", url="https://a.test/book")
    assert not err, text
    assert "Tea" in text
    assert 'a "Download EPUB" → https://a.test/get/tea.epub' in text
    assert 'input "search"' in text


async def test_open_with_a_selector_looks_at_one_part(config, backend, pages, monkeypatch):
    monkeypatch.setattr(web, "browser_path", lambda: None)
    pages["https://a.test/book"] = httpx.Response(200, headers={"content-type": "text/html"}, text=(
        "<main><a href='/a.epub'>A</a></main><footer><a href='/b.pdf'>B</a></footer>"))
    err, text = await run(config, backend, "web_open", url="https://a.test/book", selector="main a[href]")
    assert not err and "a.epub" in text and "b.pdf" not in text, text


async def test_open_uses_the_browser_when_there_is_one(config, backend, monkeypatch):
    async def render(url):
        return "<title>App</title><a href='/blob/7' download>Get</a>"

    monkeypatch.setattr(web, "browser_path", lambda: "/browser")
    monkeypatch.setattr(web, "render", render)
    err, text = await run(config, backend, "web_open", url="https://a.test/app")
    assert not err and "App" in text and "https://a.test/blob/7" in text, text
