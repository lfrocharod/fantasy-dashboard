"""Team news from before each FPL deadline, found through Tavily's search.

FPL flags only about a third of the regular starters who then don't start. This
keeps what was written about each club before a deadline: the played gameweeks
once, to train and test on, and the next one a few times, as its deadline comes near.
`news_read` and `news_model` turn it into better start chances.

Free: Tavily gives 1,000 searches a month without a card, and one search per club
costs one. `MONTH` stops well before that. Without TAVILY_API_KEY nothing happens.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from fantasy.core.joblog import reason
from fantasy.leagues.fpl.news_read import club_words, usable

SEARCH = "https://api.tavily.com/search"
MONTH = 800  # searches; the free plan has 1,000
LOOK_BACK = timedelta(days=4)  # news older than this has reached FPL's own flags
# How long before a deadline to look. The syncs rest at night, so the last look
# for a Saturday 5:00 deadline, Mexico City time, is the evening before.
# News from the last morning was worth half as much again as news from 9 hours before
# (docs/ml/fpl-news.md), so a midday deadline gets a third look.
LOOKS = (timedelta(hours=36), timedelta(hours=9), timedelta(hours=2, minutes=30))
RESULTS = 10
OLD = timedelta(days=10)  # too old to link to
KEEP_CHARS = 1500  # of the extract of one article
OFF = "team news: off"  # what `run` says without a key
USED = "fpl.news.used"  # {month: searches}, in `documents`

# Their terms rule out automated or computer analysis, or anything but reading
SKIP = ("fantasyfootballscout.co.uk", "sportsmole.co.uk", "bbc.co.uk", "bbc.com")
FULL = {"Man City": "Manchester City", "Man Utd": "Manchester United", "Newcastle": "Newcastle United",
        "Nott'm Forest": "Nottingham Forest", "Spurs": "Tottenham Hotspur", "Wolves": "Wolverhampton Wanderers"}


class Documents(Protocol):
    def get_document(self, key: str) -> Any: ...
    def put_document(self, key: str, payload: Any) -> None: ...


Search = Callable[[dict[str, Any]], list[dict[str, Any]]]
Against = Mapping[str, Sequence[str]]  # {club: the names of the clubs it plays}


def key(gw: int) -> str:
    return f"fpl.news.{gw}"


def season_of(events: list[dict[str, Any]]) -> str:
    return min((str(e["deadline_time"])[:4] for e in events if e.get("deadline_time")), default="")


def tavily(api_key: str) -> Search:  # pragma: no cover - network
    def search(body: dict[str, Any]) -> list[dict[str, Any]]:
        r = httpx.post(SEARCH, json=body, headers={"Authorization": f"Bearer {api_key}"}, timeout=20)
        r.raise_for_status()
        return r.json().get("results") or []

    return search


def opponents(teams: Sequence[Mapping[str, Any]], matches: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    """{club: who it plays}, from a gameweek of FPL's schedule."""
    team = {t["id"]: t for t in teams}
    out: dict[str, list[str]] = {}
    for m in matches:
        h, a = team[m["team_h"]], team[m["team_a"]]
        out.setdefault(str(h["short_name"]), []).append(str(a["name"]))
        out.setdefault(str(a["short_name"]), []).append(str(h["name"]))
    return out


def published(value: object) -> datetime | None:
    """When an article came out. One with a day but no time counts from the end
    of that day: it may have been written after a deadline that afternoon."""
    s = str(value or "").strip()
    try:
        at = datetime.fromisoformat(s)
    except ValueError:
        try:
            at = parsedate_to_datetime(s)
        except ValueError:
            return None
    if len(s) == 10:
        at += timedelta(days=1)
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _articles(found: list[dict[str, Any]], deadline: datetime, since: datetime) -> list[dict[str, str]]:
    """Those from after `since` that were surely out before the deadline."""
    out = []
    for r in found:
        at = published(r.get("published_date"))
        if at and since <= at < deadline and r.get("url"):
            out.append({"url": str(r["url"]), "title": str(r.get("title") or ""), "at": at.isoformat(),
                        "text": str(r.get("content") or "")[:KEEP_CHARS]})
    return out


def _request(club: str, against: Sequence[str], deadline: datetime, since: datetime) -> dict[str, Any]:
    # without the opponent, the search finds the previous match when it was days ago
    match = " vs ".join(FULL.get(c, c) for c in (club, *against))
    return {
        "query": f"{match} team news: injuries, training, press conference, expected lineup",
        "topic": "news", "max_results": RESULTS, "include_published_date": True,
        "start_date": since.date().isoformat(),
        "end_date": (deadline + timedelta(days=1)).date().isoformat(),
        "exclude_domains": list(SKIP),
    }


def kept(db: Documents, data: Mapping[str, Any], gw: int) -> Mapping[str, Any] | None:
    """The articles kept for a gameweek of this season."""
    doc = db.get_document(key(gw))
    return doc if doc and doc.get("season") == season_of((data.get("events") or {}).get("data") or []) else None


def links(articles: list[dict[str, str]], gw: int, now: datetime, against: Sequence[str] = (),
          n: int = 5) -> list[dict[str, str]]:
    """The newest articles worth opening, one per title: title, url, site and time."""
    out: dict[str, dict[str, str]] = {}
    opponent = club_words(against) if against else None
    for a in sorted(articles, key=lambda a: a["at"], reverse=True):
        title, site = a["title"].strip(), urlsplit(a["url"]).netloc.removeprefix("www.")
        if now - datetime.fromisoformat(a["at"]) > OLD:  # last season's, say
            break
        if title and a["url"].startswith("https://") and usable(a, gw, opponent):
            out.setdefault(title.lower()[:60], {"title": title, "url": a["url"], "site": site, "at": a["at"]})
    return list(out.values())[:n]


def due(events: list[dict[str, Any]], kept: Callable[[int], Mapping[str, Any] | None],
        now: datetime) -> tuple[int, datetime] | None:
    """The gameweek to look up now: the next one if its deadline is near, or
    else the latest played one that hasn't been looked up."""
    deadlines = sorted(((int(e["id"]), datetime.fromisoformat(str(e["deadline_time"]).replace("Z", "+00:00")))
                        for e in events if e.get("deadline_time")), reverse=True)
    ahead = [(gw, at) for gw, at in deadlines if at > now]
    if ahead:
        gw, at = ahead[-1]
        looks = sum(at - now <= before for before in LOOKS)
        if looks > int((kept(gw) or {}).get("looks", 0)):
            return gw, at
    return next(((gw, at) for gw, at in deadlines if at <= now and not kept(gw)), None)


def collect(db: Documents, data: Mapping[str, Any], search: Search, now: datetime,
            pause: Callable[[float], None] = time.sleep,
            schedule: Callable[[int], Against] = lambda _gw: {}) -> str:
    """Look up one gameweek, if one is due. Returns what happened, without names."""
    events = (data.get("events") or {}).get("data") or []
    season = season_of(events)

    clubs = {str(t["short_name"]): str(t["name"]) for t in data.get("teams") or []}
    todo = due(events, lambda gw: kept(db, data, gw), now)
    if not todo or not clubs:
        return "nothing due"
    gw, deadline = todo
    month = f"{now:%Y-%m}"
    used = int((db.get_document(USED) or {}).get(month, 0))
    if used + len(clubs) > MONTH:
        return "this month's searches are used up"

    try:
        against = schedule(gw)
    except Exception:  # noqa: BLE001 - it can search without
        against = {}
    # what was written before the previous deadline is about the match before
    since = max([deadline - LOOK_BACK, *(at for at in (published(e.get("deadline_time")) for e in events)
                                         if at and at < deadline)])
    before = (kept(db, data, gw) or {}).get("clubs") or {}
    found: dict[str, list[dict[str, str]]] = {}
    failed = ""
    for short, name in clubs.items():
        used += 1
        try:
            new = _articles(search(_request(name, against.get(short, ()), deadline, since)), deadline, since)
        except Exception as e:  # noqa: BLE001 - the sync itself is done
            failed = reason(e)
            break
        known = {a["url"]: a for a in before.get(short, [])}
        found[short] = list((known | {a["url"]: a for a in new}).values())
        pause(0.2)
    db.put_document(USED, {month: used})
    if failed:
        return f"stopped after {len(found)} clubs: {failed}"
    # a played gameweek needs no second look
    looks = sum(deadline - now <= x for x in LOOKS)
    db.put_document(key(gw), {"season": season, "looks": looks, "clubs": found,
                              "against": {k: list(v) for k, v in against.items()}})
    return f"gameweek {gw}: {sum(map(len, found.values()))} articles, {used} searches this month"


def run(now: datetime | None = None) -> str:
    """For the hourly sync. Never raises, and never says what the key is."""
    api_key = os.environ.get("TAVILY_API_KEY")
    if not api_key:
        return OFF
    try:
        from fantasy.config import Env
        from fantasy.core.db import DB
        from fantasy.leagues.fpl.board import bootstrap, gameweek_matches

        db = DB(Env.load().database_url)
        try:
            data = bootstrap()
            return "team news: " + collect(db, data, tavily(api_key), now or datetime.now(UTC),
                                           schedule=lambda gw: opponents(data["teams"], gameweek_matches(gw)))
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001 - the sync itself is done
        return f"team news: failed ({type(e).__name__})"
