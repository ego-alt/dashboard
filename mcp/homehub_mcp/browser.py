"""Render a page in a headless Chromium, for links its scripts add. Everything the
browser asks for goes through a small proxy here that only connects to public addresses."""

from __future__ import annotations

import asyncio
import contextlib
import os
import pathlib
import tempfile
from urllib.parse import urlsplit

from .backend import AppError
from .fetch import public_address

DEFAULT = "~/.local/share/homehub/chrome-headless-shell/chrome-headless-shell"
SETTLE_MS = 8000
MAX_DOM = 10_000_000


def browser_path() -> str | None:
    path = pathlib.Path(os.environ.get("HOMEHUB_BROWSER") or DEFAULT).expanduser()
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


async def render(url: str) -> str:
    """The page's HTML once its scripts have run."""
    path = browser_path()
    if path is None:
        raise AppError("That page needs a browser to show its links, and there isn't one here.")
    if urlsplit(url).scheme not in ("http", "https"):
        raise AppError("Only web pages can be opened.")
    server = await asyncio.start_server(_proxy, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix="homehub-browser-", ignore_cleanup_errors=True) as profile:
            process = await asyncio.create_subprocess_exec(
                path, "--headless", "--dump-dom", f"--virtual-time-budget={SETTLE_MS}", f"--user-data-dir={profile}",
                f"--proxy-server=http://127.0.0.1:{port}", "--proxy-bypass-list=<-loopback>", "--disable-quic",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--blink-settings=imagesEnabled=false",
                "--disable-extensions", "--disable-background-networking", "--no-first-run", "--mute-audio", "--", url,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                out = await process.stdout.read(MAX_DOM) if process.stdout else b""
                while process.stdout and (more := await process.stdout.read(65536)):
                    out += more
                    if len(out) > MAX_DOM:
                        raise AppError("That page is too big to open.")
                await process.wait()
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
    finally:
        server.close()
    if not out.strip():
        raise AppError("The browser couldn't open that page.")
    return out.decode("utf-8", "replace")
