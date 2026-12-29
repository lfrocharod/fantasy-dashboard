"""One-time question: does UEFA answer this app on Vercel, without a login?

One plain request to each public address the Champions League sync would read,
under the app's own name, with no cookie and no second try. After a refusal the
rest of that host is left alone. The answers go to `documents` (key `ucl.reach`),
which is claimed first, so this never runs twice. To be removed once answered.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from sqlalchemy import select, text, update

from fantasy.core import models as M
from fantasy.core.store import get_document

KEY = "ucl.reach"
HEADERS = {"User-Agent": "fantasy-dashboard/1.0"}
FEEDS = "https://gaming.uefa.com/en/uclfantasy/services/feeds"


def ask(client: httpx.Client, urls: dict[str, str]) -> dict[str, dict[str, Any]]:
    answers: dict[str, dict[str, Any]] = {}
    refused: set[str] = set()  # hosts
    for name, url in urls.items():
        host = httpx.URL(url).host
        if host in refused:
            answers[name] = {"answer": "not asked"}
            continue
        began = time.monotonic()
        try:
            r = client.get(url)
            answer: int | str = r.status_code
            if r.is_success and not _is_json(r):
                answer = "not JSON"  # a page put in the way
            size = len(r.content)
        except httpx.HTTPError as e:
            answer, size = type(e).__name__, 0
        answers[name] = {"answer": answer, "bytes": size, "seconds": round(time.monotonic() - began, 1)}
        if answer not in (200, 404):  # 404: the host answers, that file isn't there
            refused.add(host)
    return answers


def _is_json(r: httpx.Response) -> bool:
    try:
        r.json()
    except ValueError:
        return False
    return True


def once() -> str:
    """Never raises; says only what a public log may hold."""
    try:
        from fantasy.core.database import session_factory

        with session_factory()() as session:
            if get_document(session, KEY) is not None:
                return "UEFA check: done before"
            league = session.get(M.League, "ucl")
            matchday = league.current_round if league else None
            match = session.scalar(select(M.Fixture.uefa_match_id).where(M.Fixture.matchday == (matchday or 1) - 1).limit(1))
            claimed = session.execute(text(
                "insert into documents (key, payload, updated_at) values (:k, '{}', now()) "
                "on conflict (key) do nothing returning key"), {"k": KEY}).first()
            session.commit()
            if not claimed:
                return "UEFA check: running elsewhere"
        urls = {
            "config": f"{FEEDS}/config/web.json",
            "teams": f"{FEEDS}/teams/teams_90_en.json",
            "fixtures": f"{FEEDS}/fixtures/fixtures_90_en.json",
            "players": f"{FEEDS}/players/players_90_en_{matchday or 1}.json",
            "live points": f"{FEEDS}/scoring/live-players-points_90.json",
        }
        if match:
            urls["team sheets"] = f"https://match.uefa.com/v5/matches/{match}/lineups"
        with httpx.Client(headers=HEADERS, timeout=10, follow_redirects=False) as client:
            answers = ask(client, urls)
        with session_factory()() as session:
            session.execute(update(M.Document).where(M.Document.key == KEY).values(payload=answers))
            session.commit()
        return "UEFA check: " + ", ".join(f"{name} {a['answer']}" for name, a in answers.items())
    except Exception as e:  # noqa: BLE001 - the other leagues are already synced
        return f"UEFA check: failed ({type(e).__name__})"
