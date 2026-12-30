"""Why each Champions League player has the start chance he has, in one line.

`model/projections.compose_start` works the chance out. This names what it goes by
most: the official lineup, a flag, this season's Champions League minutes, and the
last few league matches or, for the English clubs, his chance to start the next one.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fantasy.api.schemas.ucl import PlayerRow

ENOUGH = 2  # league matches, as in compose_start


def why(p: PlayerRow, components: Mapping[str, Any] | None) -> str:
    c = components or {}
    if p.confirmed == "start":
        return "In the official lineup"
    if p.confirmed == "bench":
        return "On the bench in the official lineup"
    if p.confirmed == "out":
        return "Not in the squad for this match"
    detail = (p.status_detail or "").strip().capitalize()
    if p.status_code >= 2:
        return detail or "Not available"
    parts = [detail or "Doubtful"] if p.status_code == 1 else []
    if n := int(c.get("club_matches") or 0):
        share = float(c.get("minutes_share") or 0.0)
        matches = "the club's Champions League match" if n == 1 else f"{n} Champions League matches"
        parts.append(f"{round(share * 100)}% of the minutes in {matches}" if share > 0
                     else f"hasn't played in {matches}")
    rm = p.recent_matches or 0
    if (league := c.get("league_start")) is not None:
        parts.append(f"{round(league * 100)}% to start his club's next league match")
    elif rm >= ENOUGH and p.team_ok is not False:
        parts.append(f"started {p.recent_starts or 0} of the last {rm} league matches")
    if not parts or (p.status_code == 1 and len(parts) == 1):
        parts.append("no recent matches to go by")
    text = " · ".join(parts)
    return text[0].upper() + text[1:]
