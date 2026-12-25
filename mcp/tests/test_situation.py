"""Situation's two read-only tools: what they ask for and how they read."""

import httpx
import pytest

from .test_tools import run

pytestmark = pytest.mark.anyio

PAGE = {
    "fetched": "2026-12-11T12:20:57+00:00",
    "counts": {"flash": 1, "priority": 0, "local": 1, "routine": 0, "watched": 880},
    "stories": [{
        "id": 1, "tier": "flash", "place": "Israel", "headline": "Eisenkot sworn in", "outlets": 14,
        "first_seen": "2026-11-28T17:38:54+00:00",
        "latest": {"title": "Netanyahu calls for protests", "outlet": "Al Jazeera", "at": "2026-12-11T11:26:09+00:00", "url": "https://example.com/a"},
    }, {
        "id": 2, "tier": "local", "place": "Hong Kong", "headline": "寒冷天氣警告生效", "outlets": 1, "latest": None,
        "sources": [{"outlet": "天文台", "url": "https://example.com/w"}],
    }],
    "ongoing": [{"topic": "Iran war", "isos": ["IR"], "latest": "Oil falls"}],
    "signals": [{"level": "Red", "kind": "EQ", "magnitude": 7.1, "title": "Earthquake", "place": "Japan", "started": "2026-12-11T01:00:00+00:00", "url": "https://example.com/q"}],
    "itn": ["Sindarov wins the World Chess Championship."],
    "sources": {"ok": 16, "total": 17, "silent": ["NPR"]},
}

ISSUE = {
    "editions": ["2026-12-10", "2026-12-11"],
    "edition": {"id": "2026-12-11", "number": 345},
    "sources": {"total": 10, "failing": ["Wikipedia"]},
    "sections": {
        "print": {"title": "Cranes", "maker": "Hokusai", "source": "Cleveland Museum of Art", "url": "https://clevelandart.org/x", "text": "word " * 400},
        "poem": {"book": "古文觀止", "title": "周鄭交質", "author": "左傳", "form": "文", "lines": ["鄭武公、莊公為平王卿士"]},
        "dates": [{"kind": "Holiday", "title": "Christmas Day", "day": "2026-12-25", "until": "2026-12-26"}],
    },
    "forecast": {"question": {"title": "Will it?", "closes": "2026-12-12T04:59:00+00:00", "state": "open", "crowd": 79, "yours": None, "link": "https://polymarket.com/e"}},
}


async def test_news_reads_stories_situations_alerts_and_quiet_feeds(config, backend, fake):
    fake.on("GET", "situation", r"/api/situation")(lambda r, m: httpx.Response(200, json=PAGE))
    err, text = await run(config, backend, "situation_news")
    assert not err
    assert "FLASH · Israel · Eisenkot sworn in" in text and "running since 28 Nov 17:38 UTC" in text
    assert "1 flash, 0 priority, 1 local, 0 routine" in text
    assert "LOCAL · Hong Kong · 寒冷天氣警告生效\n  1 outlet\n  天文台: https://example.com/w" in text
    assert "Iran war (IR)" in text and "Red EQ M7.1" in text and "Feeds not answering: NPR." in text
    assert fake.last().headers["X-Forwarded-User"]


async def test_dispatch_asks_for_a_given_day_and_trims_long_text(config, backend, fake):
    fake.on("GET", "situation", r"/api/dispatch")(lambda r, m: httpx.Response(200, json=ISSUE))
    err, text = await run(config, backend, "situation_dispatch", date="2026-12-11")
    assert not err and fake.last().url.params["edition"] == "2026-12-11"
    assert "Dispatch No. 345, Fri 11 Dec 2026" in text and "Cranes · Hokusai" in text
    assert "The passage:" in text and "Fri 25 Dec to Sat 26 Dec" in text and "79% yes" in text
    assert "…" in text and "didn't answer for this issue: Wikipedia." in text


async def test_dispatch_refuses_a_malformed_date_without_calling(config, backend, fake):
    err, text = await run(config, backend, "situation_dispatch", date="yesterday")
    assert err and "2026-12-11" in text and not fake.requests


async def test_country_gives_the_card_and_whats_on_the_page_there(config, backend, fake):
    fake.on("GET", "situation", r"/api/country/IL")(lambda r, m: httpx.Response(200, json={
        "iso": "IL", "name": "Israel", "region": "Western Asia", "capital": "Jerusalem", "leader": "Gadi Eisenkot",
        "population": 9800000, "zone": "Asia/Jerusalem", "stories_30d": 12, "last": {"headline": "x", "at": None, "id": 1}}))
    fake.on("GET", "situation", r"/api/country/XX")(lambda r, m: httpx.Response(404, json={"error": "no such country"}))
    page = {**PAGE, "stories": [{**PAGE["stories"][0], "iso": "IL"}], "ongoing": [{"topic": "Gaza", "isos": ["IL", "PS"], "latest": "Talks"}]}
    fake.on("GET", "situation", r"/api/situation")(lambda r, m: httpx.Response(200, json=page))
    err, text = await run(config, backend, "situation_country", iso="il")
    assert text.startswith("Israel (IL), Western Asia, capital Jerusalem, leader Gadi Eisenkot, population 9.8 million, time zone Asia/Jerusalem.")
    assert "Eisenkot sworn in" in text and "Ongoing: Gaza (latest: Talks)" in text and "12 stories in the last 30 days." in text
    err, text = await run(config, backend, "situation_country", iso="xx")
    assert err and "two-letter ISO code" in text
