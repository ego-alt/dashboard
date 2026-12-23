"""Tools that belong to no one app: the time, and looking at pictures."""

from __future__ import annotations

import asyncio
import pathlib
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated
from urllib.parse import quote

from pydantic import Field

from mcp.server.mcpserver import Image, MCPServer

from ..backend import AppError
from ..common import OUTSIDE, READ, SEARCH, Deps
from ..constants import MAX_PICTURE_BYTES, PICTURES_PER_CALL
from ..fetch import get
from ..pictures import shrink

Names = list[Annotated[str, Field(min_length=1, max_length=2000)]]


def register(server: MCPServer, deps: Deps) -> None:
    downloads = pathlib.Path(deps.config.downloads_dir).expanduser()
    too_big = f"That picture is over {MAX_PICTURE_BYTES // 1_000_000} MB, too big to open."

    @server.tool(
        name="current_time",
        annotations=READ,
        description="The current local date, time, weekday and time zone at home.",
    )
    async def current_time() -> str:
        return f"{datetime.now(deps.home_zone):%A %Y-%m-%d %H:%M} ({deps.config.timezone})"

    async def from_link_or_file(image: str) -> bytes:
        if image.startswith(("http://", "https://")):
            return (await get(image, max_bytes=MAX_PICTURE_BYTES, too_big=too_big, schemes=("https", "http"))).data
        if not deps.local_files:
            raise AppError("Give a link to the picture: this server can't see the user's files.")
        path = (downloads / pathlib.Path(image).expanduser()).resolve()
        if not path.is_relative_to(downloads.resolve()):
            raise AppError("Only pictures in the user's Downloads folder can be opened.")
        try:
            if path.stat().st_size > MAX_PICTURE_BYTES:
                raise AppError(too_big)
            return await asyncio.to_thread(path.read_bytes)
        except OSError as e:
            raise AppError(f"Couldn't read {path.name} ({e.strerror or e}).") from None

    async def cover(filename: str) -> bytes:
        data = await deps.app("library")("GET", f"/cover/{quote(filename, safe='')}", raw=True)
        if data.lstrip()[:5].lower() in (b"<svg ", b"<?xml"):
            raise AppError("This book has no cover of its own; the library shows a plain one with its title.")
        return data

    files = " or a file in the user's Downloads folder" if deps.local_files else ""

    @server.tool(
        name="view_images",
        annotations=SEARCH,
        structured_output=False,
        description=(
            f"Look at pictures yourself, up to {PICTURES_PER_CALL} in one call, e.g. to check a cover before or after "
            f"setting it, or to compare a few. `images` are public links to pictures themselves (not the pages they're on){files}; "
            "`books` are library filenames, to see the covers they have. JPG, PNG, WebP or GIF. "
            "They're shown shrunk, each with its real size: a small one looks blurry when used large."
        ),
    )
    async def view_images(images: Names = [], books: Names = []) -> list:
        wanted: list[tuple[str, Callable[[str], Awaitable[bytes]]]] = [(i.strip(), from_link_or_file) for i in images]
        wanted += [(b.strip(), cover) for b in books]
        wanted = list(dict.fromkeys(wanted))
        if not 1 <= len(wanted) <= PICTURES_PER_CALL:
            raise AppError(f"Give 1 to {PICTURES_PER_CALL} pictures.")

        async def look(name: str, find: Callable[[str], Awaitable[bytes]]) -> list:
            label = f"The cover of {name}" if find is cover else name
            try:
                small, (width, height) = await asyncio.to_thread(shrink, await find(name))
            except AppError as e:
                return [f"{label}: {e}"]
            return [f"{label} ({width}×{height}):", Image(data=small, format="jpeg")]

        looks = await asyncio.gather(*(look(name, find) for name, find in wanted))
        if all(len(shown) == 1 for shown in looks):
            raise AppError("\n".join(shown[0] for shown in looks))
        from_web = any(name.startswith(("http://", "https://")) for name, _ in wanted)
        return ([OUTSIDE] if from_web else []) + [part for shown in looks for part in shown]
