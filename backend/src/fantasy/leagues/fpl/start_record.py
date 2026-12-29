"""How the start chances turned out, gameweek by gameweek.

Each sync keeps the chances (`starts.remember`); a gameweek's last ones are from
before its deadline. Once FPL calls the gameweek finished, they are held against
who started, and against a simple rule: the same line-up as the gameweek before.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

BANDS = (0.35, 0.65, 0.85)  # where the colours on the pages change
SURE, UNLIKELY = 0.85, 0.15  # a miss worth naming
MISSES = 5
OUTFIELD = 10


@dataclass(slots=True, frozen=True)
class Outcome:
    """A player, and the recent gameweeks he started."""

    ext_id: str
    name: str
    club: str
    keeper: bool
    started: Collection[int]


def band(p: float) -> int:
    return sum(p >= edge for edge in BANDS)


def grade(gw: int, chances: Mapping[str, float], players: Iterable[Outcome]) -> dict[str, Any] | None:
    """One gameweek's result; None if nobody started. A club without a match is left out."""
    clubs: dict[str, list[Outcome]] = {}
    for p in players:
        clubs.setdefault(p.club, []).append(p)
    bands = [[0, 0.0, 0] for _ in range(len(BANDS) + 1)]  # players, sum of chances, starters
    places = right = same = 0
    misses: list[tuple[float, dict[str, Any]]] = []
    for team in clubs.values():
        if not any(gw in p.started for p in team):
            continue
        for keeper, n in ((True, 1), (False, OUTFIELD)):
            line = sorted((p for p in team if p.keeper is keeper), key=lambda p: (-chances.get(p.ext_id, 0.0), p.ext_id))
            places += sum(gw in p.started for p in line)
            right += sum(gw in p.started for p in line[:n])
            same += sum(gw in p.started and gw - 1 in p.started for p in line)
        for p in team:
            said, did = chances.get(p.ext_id, 0.0), gw in p.started
            if said > 0:  # someone ruled out is no forecast
                b = bands[band(said)]
                b[0], b[1], b[2] = b[0] + 1, round(b[1] + said, 2), b[2] + did
            if (said >= SURE and not did) or (said <= UNLIKELY and did):
                misses.append((abs(said - did), {"name": p.name, "club": p.club, "said": said, "started": did}))
    if not places:
        return None
    misses.sort(key=lambda m: (-m[0], m[1]["name"]))
    return {"places": places, "right": right, "same": same, "bands": bands,
            "misses": [m for _, m in misses[:MISSES]]}


def update(kept: Mapping[str, Any] | None, chances: Mapping[str, Mapping[str, float]],
           finished: Collection[int], players: Iterable[Outcome]) -> dict[str, Any]:
    """The results so far, with every finished gameweek that has chances and none yet.
    When the chances started afresh, so do the results."""
    old = {gw: r for gw, r in (kept or {}).items() if gw in chances}
    players = list(players)
    for gw in chances:
        if gw not in old and int(gw) in finished and (result := grade(int(gw), chances[gw], players)):
            old[gw] = result
    return old
