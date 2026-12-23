"""Looking at pictures: from a link, Downloads or a book's cover, always shrunk."""

import base64
import io
from dataclasses import replace

import httpx
import pytest
from PIL import Image

from mcp import Client

from homehub_mcp.server import build_server
from homehub_mcp.tools import general

from .test_tools import run
from .test_web import pages  # noqa: F401

pytestmark = pytest.mark.anyio


def picture(width, height, colour="red", kind="PNG"):
    out = io.BytesIO()
    Image.new("RGBA" if kind == "PNG" else "RGB", (width, height), colour).save(out, kind)
    return out.getvalue()


async def view(config, backend, **args):
    async with Client(build_server(config, backend)) as client:
        result = await client.call_tool("view_images", args)
    assert not result.is_error, result.content
    return [c.text if c.type == "text" else Image.open(io.BytesIO(base64.b64decode(c.data))) for c in result.content]


async def test_a_file_and_a_books_cover_side_by_side(config, backend, fake, tmp_path):
    (tmp_path / "new.png").write_bytes(picture(1000, 2000, (0, 0, 0, 0)))
    fake.on("GET", "library", r"/cover/a%20b.epub|/cover/a b.epub")(lambda r, m: httpx.Response(200, content=picture(300, 450, "blue", "JPEG")))
    said, new, had, old = await view(replace(config, downloads_dir=str(tmp_path)), backend, images=["new.png"], books=["a b.epub"])
    assert said == "new.png (1000×2000):" and new.size == (384, 768) and new.format == "JPEG"
    assert min(new.getpixel((5, 5))) > 250
    assert had == "The cover of a b.epub (300×450):" and old.size == (300, 450)


async def test_a_link_is_marked_as_from_outside_and_one_bad_picture_spares_the_rest(config, backend, pages, monkeypatch):  # noqa: F811
    from homehub_mcp.tools import web

    monkeypatch.setattr(general, "get", web.get)
    pages["https://a.test/c.jpg"] = httpx.Response(200, content=picture(60, 90, "red", "JPEG"))
    pages["https://a.test/page"] = httpx.Response(200, content=b"<html>")
    outside, said, shown, bad = await view(config, backend, images=["https://a.test/c.jpg", "https://a.test/page"])
    assert outside == general.OUTSIDE and said == "https://a.test/c.jpg (60×90):" and shown.size == (60, 90)
    assert bad.startswith("https://a.test/page: That isn't a picture")


async def test_refusals(config, backend, fake, tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    (tmp_path / "private.png").write_bytes(picture(10, 10))
    (folder / "sly.png").symlink_to(tmp_path / "private.png")
    config = replace(config, downloads_dir=str(folder))
    fake.on("GET", "library", r"/cover/plain.epub")(lambda r, m: httpx.Response(200, content=b"<svg xmlns='x'></svg>"))
    for args, why in [
        ({"images": [str(tmp_path / "private.png")]}, "Only pictures in the user's Downloads"), ({"images": ["../private.png"]}, "Only pictures in"),
        ({"images": ["sly.png"]}, "Only pictures in"), ({"images": ["gone.png"]}, "Couldn't read gone.png"),
        ({"images": ["https://127.0.0.1/a.png"]}, "private network"), ({"books": ["plain.epub"]}, "no cover of its own"),
        ({"books": ["none.epub"]}, "no fake route"), ({}, "Give 1 to 4"), ({"images": list("abcde")}, "Give 1 to 4"),
    ]:
        err, text = await run(config, backend, "view_images", **args)
        assert err and why in text, (args, text)
