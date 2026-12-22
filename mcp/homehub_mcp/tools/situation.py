"""Situation (the news app): what's happening in the world now, and the daily
Dispatch issue. Read-only: both only read what Situation has already gathered."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any

from pydantic import Field

from mcp.server.mcpserver import MCPServer

from ..backend import AppError
from ..common import READ, Deps, current_user

TIERS = {"major": "MAJOR", "headline": "HEADLINE"}
ABSTRACT = 600          # characters of a paper's abstract, or a bird's or print's text


def _when(iso: str | None) -> str:
    """'11 Dec 11:26 UTC' from an ISO time; '' when there isn't one."""
    if not iso:
        return ""
    t = datetime.fromisoformat(iso)
    return f"{t.day} {t:%b %H:%M} UTC"


def _day(iso: str) -> str:
    """'Fri 25 Dec' from a date."""
    d = datetime.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b}"


def _trim(text: str | None, n: int = ABSTRACT) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


def _story(s: dict) -> str:
    lines = [f"{TIERS.get(s['tier'], s['tier'].upper())} · {s.get('place') or 'world'} · {s['headline']}"]
    detail = f"  {s['outlets']} outlets"
    if s.get("first_seen"):
        detail += f", running since {_when(s['first_seen'])}"
    lines.append(detail)
    latest = s.get("latest")
    if latest:
        lines.append(f"  latest: {latest['title']} ({latest['outlet']}, {_when(latest.get('at'))}) {latest['url']}")
    return "\n".join(lines)


def _signal(g: dict) -> str:
    size = f" M{g['magnitude']}" if g.get("magnitude") else ""
    return f"- {g['level']} {g['kind']}{size}: {g['title']} ({g.get('place') or g.get('iso') or ''}) since {_when(g.get('started'))} {g.get('url') or ''}".rstrip()


def _paper(p: dict) -> str:
    authors = p.get("authors") or []
    who = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
    lines = [f"- {p['title']} ({p['source']}, {p.get('published', '')}){' · ' + who if who else ''}", f"  {p['url']}"]
    if (p.get("free") or {}).get("url"):
        lines.append(f"  free copy: {p['free']['url']}")
    for c in p.get("commentary") or []:
        lines.append(f"  commentary: {c.get('title', '')} {c.get('url', '')}".rstrip())
    if p.get("abstract"):
        lines.append(f"  {_trim(p['abstract'])}")
    return "\n".join(lines)


def _poem(p: dict) -> str:
    head = f"{p['title']} · {p['author']} ({p['book']}, {p['form']})"
    text = "\n".join(line for line in p.get("lines") or [])
    return f"{head}\n{text}"


def _date(d: dict) -> str:
    when = _day(d["day"])
    if d.get("until") and d["until"] != d["day"]:
        when += f" to {_day(d['until'])}"
    place = f", {d['place']}" if d.get("place") else ""
    note = f" ({d['note']})" if d.get("note") else ""
    return f"- {when}: {d['kind']}, {d['title']}{place}{note}"


def _forecast(q: dict) -> str:
    lines = [f"{q['title']} (closes {_when(q.get('closes'))}, {q.get('state')})"]
    if q.get("crowd") is not None:
        lines.append(f"  Polymarket's crowd says {q['crowd']}% yes.")
    if q.get("yours") is not None:
        lines.append(f"  Your answer: {q['yours']}%.")
    if q.get("link"):
        lines.append(f"  {q['link']}")
    return "\n".join(lines)


def news(page: dict[str, Any]) -> str:
    counts = page.get("counts") or {}
    out = [
        f"Situation, updated {_when(page.get('fetched'))}: {counts.get('major', 0)} major and "
        f"{counts.get('headline', 0)} headline stories from {counts.get('watched', 0)} articles watched."
    ]
    if page.get("stories"):
        out += ["", "Stories:"] + [_story(s) for s in page["stories"]]
    if page.get("ongoing"):
        out += ["", "Ongoing situations:"]
        out += [f"- {o['topic']} ({', '.join(o.get('isos') or [])}): latest: {o.get('latest', '')}" for o in page["ongoing"]]
    if page.get("signals"):
        out += ["", "Disaster alerts (GDACS, USGS):"] + [_signal(g) for g in page["signals"]]
    if page.get("itn"):
        out += ["", "Wikipedia's In the news:"] + [f"- {_trim(i, 300)}" for i in page["itn"]]
    silent = (page.get("sources") or {}).get("silent") or []
    if silent:
        out += ["", f"Feeds not answering: {', '.join(silent)}."]
    return "\n".join(out)


def dispatch(issue: dict[str, Any]) -> str:
    ed, s = issue["edition"], issue.get("sections") or {}
    out = [f"Dispatch No. {ed['number']}, {_day(ed['id'])} {ed['id'][:4]}. Issues kept: {', '.join(issue.get('editions') or [])}."]
    if s.get("papers"):
        out += ["", "Papers:"] + [_paper(p) for p in s["papers"]]
    if s.get("print"):
        p = s["print"]
        out += ["", "The print:", f"{p['title']} · {p.get('maker', '')}, {p.get('date', '')}, {p.get('technique', '')} ({p['source']}) {p['url']}"]
        if p.get("text"):
            out.append(_trim(p["text"]))
    if s.get("poem"):
        out += ["", "The poem:" if s["poem"].get("book") != "古文觀止" else "The passage:", _poem(s["poem"])]
    if s.get("bird"):
        b = s["bird"]
        out += ["", "Bird of the day:", f"{b['title']} ({b.get('zh', '')}, {b.get('latin', '')}), {b.get('status', '')}. {_trim(b.get('text'))}",
                f"Photo: {b.get('credit', '')}, {b.get('licence', '')} {b.get('photo', '')}".rstrip()]
    if s.get("dates"):
        out += ["", "Coming up:"] + [_date(d) for d in s["dates"]]
    question = (issue.get("forecast") or {}).get("question")
    if question:
        out += ["", "The forecast question:", _forecast(question)]
    failing = (issue.get("sources") or {}).get("failing") or []
    if failing:
        out += ["", f"Paper sources that didn't answer for this issue: {', '.join(failing)}."]
    return "\n".join(out)


def country(card: dict[str, Any], page: dict[str, Any]) -> str:
    code = card["iso"]
    facts = [f"{card['name']} ({code})" + (f", {card['region']}" if card.get("region") else "")]
    if card.get("capital"):
        facts.append(f"capital {card['capital']}")
    if card.get("leader"):
        facts.append(f"leader {card['leader']}")
    if card.get("population"):
        facts.append(f"population {card['population'] / 1e6:.1f} million")
    if card.get("zone"):
        facts.append(f"time zone {card['zone']}")
    out = [", ".join(facts) + "."]
    stories = [s for s in page.get("stories", []) if s.get("iso") == code]
    ongoing = [o for o in page.get("ongoing", []) if code in (o.get("isos") or [])]
    if stories:
        out += ["", "On the page now:"] + [_story(s) for s in stories]
    if ongoing:
        out += ["", "Ongoing: " + "; ".join(f"{o['topic']} (latest: {o.get('latest') or '?'})" for o in ongoing)]
    out.append("")
    out.append(f"{card.get('stories_30d', 0)} stories in the last 30 days.")
    last = card.get("last")
    if last and not stories:
        out.append(f"Latest: {last['headline']} ({_when(last.get('at'))}).")
    return "\n".join(out)


def register(server: MCPServer, deps: Deps) -> None:
    async def call(path: str, **kw):
        return await deps.backend.request("situation", "GET", path, user=current_user(), **kw)

    @server.tool(
        name="situation_news",
        annotations=READ,
        description=(
            "What's happening in the world right now, as the Situation news app sees it: the day's "
            "ranked stories (major, then headline) with where they are, how many outlets carry them "
            "and the latest report with its link; ongoing situations; any active disaster alerts; "
            "and Wikipedia's In the news. Situation reads its feeds every 15 minutes."
        ),
    )
    async def situation_news() -> str:
        return news(await call("/api/situation"))

    @server.tool(
        name="situation_dispatch",
        annotations=READ,
        description=(
            "The day's Dispatch, Situation's daily issue: research papers (with abstracts and free "
            "copies), a museum print, a classical Chinese poem or 古文觀止 passage, the bird of the "
            "day, coming dates (Hong Kong holidays, climbing World Cups, UFC cards) and the forecast "
            "question. Issues from the last seven days are kept."
        ),
    )
    async def situation_dispatch(
        date: Annotated[str, Field(description="An issue's date, YYYY-MM-DD; today's when left out.")] = "",
    ) -> str:
        if date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise AppError("date must look like 2026-12-11.")
        return dispatch(await call("/api/dispatch", params={"edition": date} if date else None))

    @server.tool(
        name="situation_country",
        annotations=READ,
        description=(
            "One country as Situation sees it: its capital, leader, population and time zone, "
            "today's stories and ongoing situations there, how many stories it had in the last "
            "30 days, and its latest headline."
        ),
    )
    async def situation_country(
        iso: Annotated[str, Field(min_length=2, max_length=2, description="ISO 3166 code, e.g. SD for Sudan, GB for the UK.")],
    ) -> str:
        code = iso.upper()
        try:
            card = await call(f"/api/country/{code}")
        except AppError:
            raise AppError(f"{code} isn't a country code Situation knows. Use the two-letter ISO code.") from None
        page = await call("/api/situation")
        return country(card, page)
