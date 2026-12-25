"""web_fetch_file: from a link or a page to a file in the library or Downloads."""

import asyncio
import os
from dataclasses import replace

import httpx
import pytest

from homehub_mcp import browser, fetch, files
from homehub_mcp.backend import AppError
from homehub_mcp.tools import web

from .test_tools import _uploads, run
from .test_web import pages  # noqa: F401

pytestmark = pytest.mark.anyio
EPUB = b"PK\x03\x04" + b"\0" * 26 + b"mimetypeapplication/epub+zip rest"
HTML = {"content-type": "text/html; charset=utf-8"}


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    monkeypatch.setattr(web, "browser_path", lambda: None)


def page(body):
    return httpx.Response(200, headers=HTML, text=f"<!doctype html><html><body>{body}</body></html>")


async def test_from_a_page_through_a_refresh_into_the_library(config, backend, fake, pages):  # noqa: F811
    pages["https://a.test/book"] = page('<a href="/get/tea.epub">Plain</a><a href="/get/tea_large.epub">Large</a><a href="/tea.pdf">PDF</a>')
    pages["https://a.test/get/tea.epub"] = page('<meta http-equiv="refresh" content="0; url=/get/tea.epub?t=1"><a href="/other.epub">Next book</a>')
    pages["https://a.test/get/tea.epub?t=1"] = httpx.Response(200, headers={"content-type": "application/epub+zip"}, content=EPUB)
    staged = _uploads(fake)
    err, text = await run(config, backend, "web_fetch_file", url="https://a.test/book", save_to="library")
    assert not err and text.startswith("tea.epub: added"), text
    assert EPUB in staged[0]


async def test_different_files_are_listed_not_guessed(config, backend, fake, pages):  # noqa: F811
    pages["https://a.test/shelf"] = page('<a href="tea.epub">Tea</a><a href="/x?id=2" type="application/epub+zip">Cake</a><a href="/about">About</a>')
    err, text = await run(config, backend, "web_fetch_file", url="https://a.test/shelf", save_to="library")
    assert not err and "Nothing downloaded" in text and fake.requests == []
    assert "epub · Tea · https://a.test/tea.epub" in text and "epub · Cake · https://a.test/x?id=2" in text and "about" not in text


async def test_saves_to_downloads_without_overwriting(config, backend, pages, tmp_path):  # noqa: F811
    deps = replace(config, downloads_dir=str(tmp_path))
    pages["https://a.test/dl?id=9"] = httpx.Response(200, headers={
        "content-type": "application/pdf", "content-disposition": 'attachment; filename="../../tea.pdf"'}, content=b"%PDF-1.7")
    for name in ("tea.pdf", "tea (2).pdf"):
        err, text = await run(deps, backend, "web_fetch_file", url="https://a.test/dl?id=9", save_to="downloads")
        assert not err and name in text, text
        assert (tmp_path / name).read_bytes() == b"%PDF-1.7"
    assert sorted(os.listdir(tmp_path)) == ["tea (2).pdf", "tea.pdf"]


async def test_scripts_links_come_from_the_browser(config, backend, pages, tmp_path, monkeypatch):  # noqa: F811
    async def render(url):
        return '<a download="song.mp3" href="/blob/7">Get it</a>'

    monkeypatch.setattr(web, "browser_path", lambda: "/browser")
    monkeypatch.setattr(web, "render", render)
    pages["https://a.test/app"] = page("<div id=app></div>")
    pages["https://a.test/blob/7"] = httpx.Response(200, headers={"content-type": "audio/mpeg"}, content=b"ID3")
    err, text = await run(replace(config, downloads_dir=str(tmp_path)), backend, "web_fetch_file", url="https://a.test/app", save_to="downloads")
    assert not err and "7.mp3" in text, text


@pytest.mark.parametrize("url, args, why", [
    ("https://a.test/none", {"save_to": "library"}, "no epub file links"), ("https://a.test/app.dmg", {"save_to": "downloads"}, "isn't a document"),
    ("https://a.test/fake.epub", {"save_to": "library"}, "isn't a document"), ("https://a.test/x", {"save_to": "library", "file_type": "pdf"}, "EPUB books only"),
    ("https://a.test/x", {"save_to": "downloads", "file_type": "exe"}, "file_type is one of"), ("https://router.home/a.pdf", {"save_to": "downloads"}, "private network")])
async def test_refusals(config, backend, fake, pages, url, args, why):  # noqa: F811
    pages["https://a.test/none"] = page('<a href="/about">About</a>')
    pages["https://a.test/app.dmg"] = httpx.Response(200, headers={"content-type": "application/octet-stream"}, content=b"x")
    pages["https://a.test/fake.epub"] = httpx.Response(200, headers={"content-type": "application/epub+zip"}, content=b"nope")
    err, text = await run(config, backend, "web_fetch_file", url=url, **args)
    assert err and why in text, text
    assert fake.requests == []


@pytest.mark.parametrize("url, args, says", [
    ("https://a.test/gone", {"save_to": "library"}, "doesn't exist"),
    ("https://a.test/notes", {"save_to": "library"}, "txt file (10 B)"),
    ("https://a.test/shelf", {"save_to": "library"}, "no epub file links")])
async def test_dead_ends_say_what_they_were_and_not_to_retry(config, backend, fake, pages, url, args, says):  # noqa: F811
    pages["https://a.test/gone"] = httpx.Response(404)
    pages["https://a.test/notes"] = httpx.Response(200, headers={"content-type": "text/plain"}, content=b"just notes")
    pages["https://a.test/shelf"] = page('<a href="/about">About</a>')
    err, text = await run(config, backend, "web_fetch_file", url=url, **args)
    assert err and says in text and "again won't help" in text, text
    assert fake.requests == []


async def test_retriable_errors_leave_retrying_open(config, backend, pages, monkeypatch):  # noqa: F811
    pages["https://a.test/oops"] = httpx.Response(500)
    err, text = await run(config, backend, "web_fetch_file", url="https://a.test/oops", save_to="library")
    assert err and "500" in text and "again won't help" not in text, text

    def refuse(request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(web, "get", lambda url, **kw: fetch.get(url, transport=httpx.MockTransport(refuse), **kw))
    err, text = await run(config, backend, "web_fetch_file", url="https://a.test/x", save_to="library")
    assert err and "Couldn't fetch" in text and "again won't help" not in text, text


async def test_links_that_only_say_they_are_files_are_a_last_resort():
    html = '<a href="/pdf/1">View PDF</a><a href="/about-pdfs">About</a><a href="/get/2">Download</a>'
    assert [x.url for x in files.links(html, "https://a.test/", "pdf")[0]] == ["https://a.test/pdf/1"]
    assert [x.url for x in files.links(html, "https://a.test/")[0]] == ["https://a.test/get/2"]
    assert [x.url for x in files.links(html + '<a href="b.pdf">B</a>', "https://a.test/", "pdf")[0]] == ["https://a.test/b.pdf"]
    assert [x.url for x in files.links('<a href="/x?as=pdf">X</a><a href="/about">About</a>', "https://pdf.test/", "pdf")[0]] == ["https://pdf.test/x?as=pdf"]


async def test_file_addresses_in_script_data_are_found():
    html = r'''<script type="application/json">{"a":"https:\/\/cdn.test\/file\/My\u002520notes.pdf?token=x\u0026id=2","b":"https:\/\/cdn.test\/face.jpg",
    "nested":"{\"u\":\"https:\\/\\/cdn.test\\/tea.epub?k=1\\u0026v=2\"}"}</script><a href="/about">About</a>'''
    pdf, epub = "https://cdn.test/file/My%20notes.pdf?token=x&id=2", "https://cdn.test/tea.epub?k=1&v=2"
    assert [(x.url, x.text) for x in files.links(html, "https://a.test/", "pdf")[0]] == [(pdf, "My notes.pdf")]
    assert [x.url for x in files.links(html, "https://a.test/")[0]] == [pdf, epub]
    assert [x.url for x in files.links(html + '<a href="b.pdf">B</a>', "https://a.test/")[0]] == ["https://a.test/b.pdf"]


async def test_names_are_safe():
    assert files.file_name("https://a.test/a%2F..%2Fb.pdf", {}, "pdf") == "b.pdf"
    assert files.file_name("https://a.test/", {}, "pdf") == "download.pdf"
    assert files.file_name("https://a.test/145.epub.images", {}, "epub") == "145.epub.images.epub"


async def test_the_browsers_proxy_refuses_the_home_network(monkeypatch):
    async def address(host, port=443):
        raise AppError("private")

    monkeypatch.setattr(browser, "public_address", address)
    server = await asyncio.start_server(browser._proxy, "127.0.0.1", 0)
    for line in (b"CONNECT router.home:443 HTTP/1.1", b"GET http://192.168.8.1/ HTTP/1.1", b"CONNECT a.test:22 HTTP/1.1", b"junk"):
        reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname()[:2])
        writer.write(line + b"\r\n\r\n")
        assert (await reader.read()).startswith(b"HTTP/1.1 403")
        writer.close()
    server.close()


@pytest.mark.skipif(not browser.browser_path(), reason="no headless browser here")
async def test_a_page_that_never_finishes_loading_is_still_read(monkeypatch):
    async def serve(reader, writer):
        path = (await reader.readuntil(b"\r\n\r\n")).split()[1]
        if path != b"http://slow.test/":
            await asyncio.sleep(60)
        body = (b"<div id=app></div><img src=/hang><script src=/hang async></script><script>setTimeout(() => {"
                b"document.getElementById('app').innerHTML = '<a href=/tea.pdf>Tea</a>'}, 300)</script>")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
        await writer.drain()

    monkeypatch.setattr(browser, "_proxy", serve)
    monkeypatch.setattr(browser, "BROWSER_DEADLINE", 3)
    html = await browser.render("http://slow.test/")
    assert [x.url for x in files.links(html, "http://slow.test/", "pdf")[0]] == ["http://slow.test/tea.pdf"]
