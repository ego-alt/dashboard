"""Fetch a public link the model was handed, without letting it reach the home
network: every hop's address is checked, and the connection goes to that address."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from .backend import AppError
from .constants import DNS_TIMEOUT, DNS_URL, FETCH_CONNECT_TIMEOUT, FETCH_TIMEOUT, MAX_REDIRECTS, USER_AGENT

# Some VPNs answer every name with a stand-in from this range.
STAND_IN = ipaddress.ip_network("198.18.0.0/15")


@dataclass
class Fetched:
    url: str
    headers: httpx.Headers
    data: bytes


def _is_stand_in(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return ip.version == 4 and ip in STAND_IN


async def _real_addresses(host: str) -> list[str]:
    """A name's addresses from public DNS, for when a VPN hides them."""
    async with httpx.AsyncClient(timeout=DNS_TIMEOUT, trust_env=False) as client:
        try:
            response = await client.get(DNS_URL, params={"name": host, "type": "A"}, headers={"Accept": "application/dns-json"})
            answers = response.raise_for_status().json().get("Answer") or []
        except (httpx.HTTPError, ValueError):
            raise AppError(f"Couldn't look up {host}. Try again.") from None
    return [a["data"] for a in answers if a.get("type") == 1]


async def public_address(host: str, port: int = 443) -> str:
    """An address of the host's, unless any of them is private."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise AppError(f"Couldn't find {host}.") from None
    addresses = [info[4][0] for info in infos]
    if any(map(_is_stand_in, addresses)):
        addresses = await _real_addresses(host)
        if not addresses:
            raise AppError(f"Couldn't find {host}.")
    if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise AppError("That link points into a private network; only public links can be fetched.")
    return addresses[0]


async def get(url: str, *, max_bytes: int, too_big: str, schemes: tuple[str, ...] = ("https",),
              transport: httpx.AsyncBaseTransport | None = None) -> Fetched:
    """The link's contents, following redirects by hand so each hop is checked."""
    timeout = httpx.Timeout(FETCH_TIMEOUT, connect=FETCH_CONNECT_TIMEOUT)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False, transport=transport) as client:
        for _ in range(MAX_REDIRECTS):
            try:
                parts = urlsplit(url.strip())
                port = parts.port
            except ValueError:
                raise AppError("That isn't a link.") from None
            if parts.scheme not in schemes or not parts.hostname:
                raise AppError(f"Links must start with {' or '.join(s + '://' for s in schemes)}.")
            if port not in (None, 80, 443):
                raise AppError("Only links on the usual web ports can be fetched.")
            address = await public_address(parts.hostname, port or 443)
            pinned = httpx.URL(url.strip()).copy_with(host=address, username="", password="", fragment=None)
            host = httpx.URL(url.strip()).netloc.decode("ascii").rpartition("@")[2]
            try:
                async with client.stream(
                    "GET", pinned, headers={"Host": host, "User-Agent": USER_AGENT},
                    extensions={"sni_hostname": httpx.URL(url.strip()).raw_host.decode("ascii")},
                ) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if response.is_error:
                        if response.status_code == 404:
                            raise AppError("The link answered 404: that page doesn't exist. "
                                           "Trying that link again won't help.")
                        raise AppError(f"The link answered {response.status_code}.")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data += chunk
                        if len(data) > max_bytes:
                            raise AppError(too_big)
                    return Fetched(url, response.headers, bytes(data))
            except httpx.HTTPError as e:
                raise AppError(f"Couldn't fetch that link ({type(e).__name__}).") from None
    raise AppError("That link redirects too many times.")
