"""What every player made each night, to see how the advised lineup did.

ESPN's player pool, which every update reads, only carries season totals. A night's
points are what they grew by: from the last update before its first tip-off to the
first one after its last game. Nothing extra is asked for.

An update can be missed. What a player made between two totals is one night's as
long as his team played once in between. If it played twice nobody can tell, and
that night isn't known for him.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from fantasy.config import Docs
from fantasy.core.db import DB
from fantasy.leagues.nba.grading import GAME_LENGTH
from fantasy.leagues.nba.league import ProTeam
from fantasy.leagues.nba.players import NbaPlayer

KEPT = 5  # nights; each is needed once, by the update that reads its points


def next_night(pro: Mapping[int, ProTeam], now: datetime) -> int | None:
    """The night about to begin, once the one before it is over. None while games
    are on. After the season's last game: the day after."""
    tips: dict[int, list[float]] = {}
    for t in pro.values():
        for day, ms in t.tips.items():
            tips.setdefault(day, []).append(ms / 1000)
    ts, over = now.timestamp(), 0.0  # over: when the night before had finished
    for day, times in sorted(tips.items()):
        if ts < min(times):
            return day if ts >= over else None
        over = max(times) + GAME_LENGTH.total_seconds()
    return max(tips) + 1 if tips and ts >= over else None


def between(before: Mapping[str, Any], players: Sequence[NbaPlayer], pro: Mapping[int, ProTeam],
            day: int) -> dict[str, dict[str, float]]:
    """{night: {player: points}} from the totals `before` up to the night `day`."""
    grew = {p.ext_id: p.gp_now - before["totals"][p.ext_id][1] for p in players if p.ext_id in before["totals"]}
    # a team none of whose players has a game more: ESPN hasn't counted it yet
    counted = {p.pro_team_id for p in players if grew.get(p.ext_id)}
    out: dict[str, dict[str, float]] = {}
    for p in players:
        team = pro.get(p.pro_team_id)
        nights = [d for d in team.games if before["day"] <= d < day] if team else []
        if len(nights) == 1 and p.pro_team_id in counted and grew.get(p.ext_id) in (0, 1):
            made = p.total_now - before["totals"][p.ext_id][0] if grew[p.ext_id] else 0.0
            out.setdefault(str(nights[0]), {})[p.ext_id] = round(made, 1)
    return out


def run(db: DB, players: Sequence[NbaPlayer], pro: Mapping[int, ProTeam], now: datetime) -> str | None:
    """Between two nights: keep the totals, and work out the night that's over.
    Every update until the next tip-off does it again. A game can still be missing
    from the first one, and the next night is counted from the newest totals.
    Says what it did."""
    day = next_night(pro, now)
    if day is None:
        return None
    old = db.get_document(Docs.NBA_NIGHTS) or {}
    before, last = old.get("before"), old.get("last")
    if last and last["day"] != day:
        before = last if last["day"] < day else None  # a new season starts over
    found = between(before, players, pro, day) if before else {}
    points = {n: made for n, made in (old.get("points") or {}).items() if int(n) < day} | found
    new = {
        "before": before,
        "last": {"day": day, "totals": {p.ext_id: [round(p.total_now, 1), p.gp_now] for p in players}},
        "points": dict(sorted(points.items(), key=lambda x: int(x[0]))[-KEPT:]),
    }
    if new == old:
        return None
    db.put_document(Docs.NBA_NIGHTS, new)
    return f"points of {', '.join(f'day {n} ({len(made)} players)' for n, made in found.items())}" if found else None
