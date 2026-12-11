"""One live line per tile, from the apps that offer it (homestack.toml's `glance`).

Each app answers ``{"text": "..."}`` for the signed-in user, asked on the compose
network the way nginx would ask it: with ``X-Forwarded-User`` and the stack's
secret. Apps are asked at once, briefly; one that's slow or fails just shows its
description instead. Answers are kept a minute per user, as the tiles refresh.
"""
import json
import os
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

TIMEOUT = 2.0         # seconds an app has to answer
TTL = 60              # seconds an answer is kept
LONGEST = 160         # characters shown at most

_cache: dict[tuple[str, str], tuple[float, str | None]] = {}
_lock = threading.Lock()


def _ask(url: str, user: str) -> str | None:
    headers = {"X-Forwarded-User": user, "Accept": "application/json"}
    if secret := os.environ.get("INTERNAL_AUTH_SECRET", ""):
        headers["X-Internal-Auth"] = secret
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT) as res:
            text = json.loads(res.read()).get("text")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(text, str) or not text.strip():
        return None
    text = " ".join(text.split())
    return text if len(text) <= LONGEST else text[: LONGEST - 1].rstrip() + "…"


def glances(urls: dict[str, str], user: str) -> dict[str, str]:
    """slug → its line, for the apps that answered."""
    now = time.monotonic()
    out: dict[str, str] = {}
    todo: dict[str, str] = {}
    with _lock:
        for slug, url in urls.items():
            hit = _cache.get((slug, user))
            if hit and now - hit[0] < TTL:
                if hit[1]:
                    out[slug] = hit[1]
            else:
                todo[slug] = url
    if todo:
        with ThreadPoolExecutor(max_workers=len(todo)) as pool:
            answers = dict(zip(todo, pool.map(lambda url: _ask(url, user), todo.values())))
        with _lock:
            for slug, text in answers.items():
                _cache[(slug, user)] = (now, text)
                if text:
                    out[slug] = text
    return out
