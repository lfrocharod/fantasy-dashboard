"""Confirmed starting XIs for the matchday, from UEFA's own match centre.

uefa.com publishes each side's starting XI and bench about an hour before
kick-off, under the same match and player ids UEFA Fantasy uses. Only the odd
player has another id there, and is found by his name. Once a lineup is out it's
ground truth: the projection model defers to it completely (a nailed 95%-start
player who's on the bench is a 0, not a 0.95).

`fetch_confirmed_xi` returns the published team sheets, and `roles` turns them into
`{uefa_player_id: "start" | "bench" | "out"}`. "out" is everyone else at a club
whose lineup is out: he isn't in the squad for this match, so he can't even come
on. Players in matches whose lineups aren't out yet are simply absent (the model
keeps its own number for them).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from fantasy.leagues.ucl.client import HEADERS
from fantasy.leagues.ucl.types import Official, Player

MATCH_API = "https://match.uefa.com/v5/matches"
# `lineupStatus` before a team sheet is out; anything else names the real XI
_NOT_OUT = frozenset({"", "NOT_AVAILABLE"})


@dataclass(frozen=True, slots=True)
class Sheet:
    """One side's team sheet."""

    club: int
    named: dict[int, tuple[str, Official]]  # {player id: (name, "start" | "bench")}


def parse_lineups(data: dict[str, Any]) -> list[Sheet]:
    """The team sheets of one match, none while they aren't out. A side without a
    full XI is skipped."""
    if str(data.get("lineupStatus") or "") in _NOT_OUT:
        return []
    out: list[Sheet] = []
    for side in ("homeTeam", "awayTeam"):
        team = data.get(side) or {}
        field = team.get("field") or []
        if len(field) < 11:
            continue
        named: dict[int, tuple[str, Official]] = {}
        sides: tuple[tuple[list[Any], Official], ...] = ((field, "start"), (team.get("bench") or [], "bench"))
        for rows, role in sides:
            for row in rows:
                player = row.get("player") or {}
                if (pid := str(player.get("id") or "")).isdigit():
                    named[int(pid)] = (str(player.get("internationalName") or ""), role)
        club = str((team.get("team") or {}).get("id") or "")
        out.append(Sheet(int(club) if club.isdigit() else 0, named))
    return out


def roles(sheets: Iterable[Sheet], players: Sequence[Player]) -> dict[int, Official]:
    """What the team sheets say of each player, under UEFA Fantasy's ids. Whoever
    isn't named is "out", but only once all eleven starters are known: otherwise he
    could be the one who's missing."""
    out: dict[int, Official] = {}
    for sheet in sheets:
        club = {p.uefa_player_id: p for p in players if p.team_id == sheet.club}
        got: dict[int, Official] = {i: role for i, (_, role) in sheet.named.items() if i in club or not club}
        by_name = {_plain(p.name): i for i, p in club.items() if i not in got}
        for i, (name, role) in sheet.named.items():
            if i not in got and (known := by_name.get(_plain(name))):
                got[known] = role
        if sum(role == "start" for role in got.values()) == 11:
            got = {**dict.fromkeys(club, "out"), **got}  # type: ignore[dict-item]
        out |= got
    return out


def _plain(name: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).casefold().strip()


def fetch_confirmed_xi(
    fixtures: Iterable[Any],
    *,
    client: httpx.Client | None = None,
    log: Callable[[str], None] = print,
) -> list[Sheet]:
    """`fixtures`: the matchday's Fixture rows still to finish (their
    `uefa_match_id` is uefa.com's match id)."""
    c = client or httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True)
    out: list[Sheet] = []
    try:
        for f in fixtures:
            try:
                r = c.get(f"{MATCH_API}/{f.uefa_match_id}/lineups")
                if r.status_code in (401, 403, 429):
                    log(f"  confirmed XI: refused ({r.status_code}), so the rest isn't asked for")
                    break
                r.raise_for_status()
                got = parse_lineups(r.json())
            except (httpx.HTTPError, ValueError) as e:
                log(f"  confirmed XI: match {f.uefa_match_id} unavailable ({type(e).__name__})")
                continue
            out += got
    finally:
        if client is None:
            c.close()
    log(f"  confirmed XI: {len(out)} team sheets out")
    return out


def within_matchday_window(fixtures, *, hours_before: float = 26.0, hours_after: float = 3.5) -> bool:
    """Only worth asking while a fixture is imminent or live."""
    now = datetime.now(UTC)
    for f in fixtures:
        ko = f.kickoff
        if not ko:
            continue
        if ko.tzinfo is None:
            ko = ko.replace(tzinfo=UTC)
        h = (ko - now).total_seconds() / 3600.0
        if -hours_after <= h <= hours_before:
            return True
    return False
