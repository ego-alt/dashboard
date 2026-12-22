"""Render a page in a headless Chromium, for links its scripts add. Everything the
browser asks for goes through a small proxy here that only connects to public addresses."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pathlib
import tempfile
from typing import Any
from urllib.parse import urlsplit

from .backend import AppError
from .constants import BROWSER, BROWSER_DEADLINE, BROWSER_LAST_CALL, BROWSER_POLL, BROWSER_QUIET, MAX_DOM_BYTES
from .fetch import public_address


def browser_path() -> str | None:
    path = pathlib.Path(os.environ.get("HOMEHUB_BROWSER") or BROWSER).expanduser()
    return str(path) if os.access(path, os.X_OK) and path.is_file() else None


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError):
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    with contextlib.suppress(OSError):
        writer.close()


async def _proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    remote = None
    try:
        head = await reader.readuntil(b"\r\n\r\n")
        line, _, headers = head.partition(b"\r\n")
        method, target, version = line.decode("latin-1").split(" ")
        tunnel = method == "CONNECT"
        parts = urlsplit(f"//{target}" if tunnel else target)
        port = parts.port or (443 if tunnel else 80)
        if not parts.hostname or port not in (80, 443):
            raise AppError("refused")
        remote_reader, remote = await asyncio.open_connection(await public_address(parts.hostname, port), port)
        if tunnel:
            writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
        else:
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            kept = [h for h in headers.split(b"\r\n") if h and not h.lower().startswith((b"proxy-", b"connection:"))]
            remote.write(b"\r\n".join([f"{method} {path} {version}".encode("latin-1"), *kept, b"Connection: close", b"", b""]))
        await asyncio.gather(_pipe(reader, remote), _pipe(remote_reader, writer))
    except (AppError, OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        with contextlib.suppress(OSError):
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    finally:
        for w in (writer, remote):
            if w is not None:
                w.close()


class _DevTools:
    """Chrome's DevTools protocol over the pipe it opens on file descriptors 3 and 4."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.WriteTransport) -> None:
        self._reader, self._writer = reader, writer
        self._sent = 0
        self._session = ""

    async def send(self, method: str, **params: Any) -> dict:
        self._sent += 1
        number = self._sent
        message = {"id": number, "method": method, "params": params}
        if self._session:
            message["sessionId"] = self._session
        self._writer.write(json.dumps(message).encode() + b"\0")
        while True:
            try:
                answer = json.loads((await self._reader.readuntil(b"\0"))[:-1])
            except asyncio.LimitOverrunError:
                raise AppError("That page is too big to open.") from None
            except asyncio.IncompleteReadError:
                raise AppError("The browser couldn't open that page.") from None
            if answer.get("id") == number:
                if "error" in answer:
                    raise AppError("The browser couldn't open that page.")
                return answer["result"]

    async def open_tab(self) -> None:
        target = await self.send("Target.createTarget", url="about:blank")
        attached = await self.send("Target.attachToTarget", targetId=target["targetId"], flatten=True)
        self._session = attached["sessionId"]

    async def value(self, expression: str) -> Any:
        answer = await self.send("Runtime.evaluate", expression=expression, returnByValue=True)
        return answer["result"].get("value")


@contextlib.asynccontextmanager
async def _chrome(path: str, proxy_port: int, profile: str):
    """A running browser, reached over a pipe, and stopped on the way out."""
    loop = asyncio.get_running_loop()
    its_in, our_out = os.pipe()
    our_in, its_out = os.pipe()
    process = reading = writing = None
    try:
        reader = asyncio.StreamReader(limit=MAX_DOM_BYTES * 4)
        reading, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(our_in, "rb", 0))
        writing, _ = await loop.connect_write_pipe(asyncio.BaseProtocol, os.fdopen(our_out, "wb", 0))
        process = await asyncio.create_subprocess_exec(
            "/bin/sh", "-c", f'exec "$0" "$@" 3<&{its_in} 4>&{its_out}',
            path, "--headless", "--remote-debugging-pipe", f"--user-data-dir={profile}",
            f"--proxy-server=http://127.0.0.1:{proxy_port}", "--proxy-bypass-list=<-loopback>", "--disable-quic",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--blink-settings=imagesEnabled=false",
            "--disable-extensions", "--disable-background-networking", "--no-first-run", "--mute-audio",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            pass_fds=(its_in, its_out),
        )
        yield _DevTools(reader, writing)
    finally:
        os.close(its_in)
        os.close(its_out)
        for transport in (reading, writing):
            if transport is not None:
                transport.close()
        if process is not None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()


async def _settle(tab: _DevTools, url: str) -> None:
    """Open the page and wait until it has loaded and stopped growing."""
    if (await tab.send("Page.navigate", url=url)).get("errorText"):
        raise AppError("The browser couldn't open that page.")
    size, quiet = None, 0.0
    while quiet < BROWSER_QUIET:
        await asyncio.sleep(BROWSER_POLL)
        now = await tab.value("[document.readyState, document.getElementsByTagName('*').length].join()")
        quiet = quiet + BROWSER_POLL if now == size and str(now).startswith("complete") else 0.0
        size = now


async def render(url: str) -> str:
    """The page's HTML once its scripts have run, or as far as they got by the deadline."""
    path = browser_path()
    if path is None:
        raise AppError("That page needs a browser to show its links, and there isn't one here.")
    if urlsplit(url).scheme not in ("http", "https"):
        raise AppError("Only web pages can be opened.")
    server = await asyncio.start_server(_proxy, "127.0.0.1", 0)
    try:
        with tempfile.TemporaryDirectory(prefix="homehub-browser-", ignore_cleanup_errors=True) as profile:
            async with _chrome(path, server.sockets[0].getsockname()[1], profile) as tab:
                await tab.open_tab()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(_settle(tab, url), BROWSER_DEADLINE)
                try:
                    async with asyncio.timeout(BROWSER_LAST_CALL):
                        address = await tab.value("location.href")
                        html = await tab.value("document.documentElement.outerHTML")
                except TimeoutError:
                    raise AppError("That page never finished loading.") from None
    finally:
        server.close()
    if not html or not str(address).startswith("http"):
        raise AppError("The browser couldn't open that page.")
    if len(html) > MAX_DOM_BYTES:
        raise AppError("That page is too big to open.")
    return html
