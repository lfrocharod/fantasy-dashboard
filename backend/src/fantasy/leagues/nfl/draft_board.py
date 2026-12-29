"""Build the NFL draft board: ESPN projections, ADP and draft rank, with
value-based-draft (VBD) points over replacement."""

from __future__ import annotations

from fantasy.core.joblog import reason
from fantasy.leagues.draft.types import DraftRow
from fantasy.leagues.nfl import espn as espn_nfl
from fantasy.leagues.nfl.season import _bye_index, _pro_schedule

# FLEX demand roughly splits across RB/WR/TE.
_FLEX_SPLIT = {"RB": 0.5, "WR": 0.4, "TE": 0.1}


def build(year: int, roster: dict[str, int], teams: int) -> list[DraftRow]:
    espn_raw = espn_nfl.fetch_players(year)
    rows = espn_nfl.parse(espn_raw, year)
    _set_byes(rows, year)
    _compute_vbd(rows, roster, teams)
    rows.sort(key=lambda r: (-(r.vbd or 0), r.provider_rank or 9999, -(r.proj_points or 0)))
    return rows


def _set_byes(rows: list[DraftRow], year: int) -> None:
    """ESPN's player list has no bye weeks: they come from its schedule."""
    try:
        byes = _bye_index(_pro_schedule(year, list(range(1, 15))))
    except Exception as e:  # noqa: BLE001 - a board without byes still ranks
        print(f"[draft] bye weeks skipped: {reason(e)}", flush=True)
        return
    for row in rows:
        row.bye_week = byes.get("WSH" if row.team == "WAS" else row.team) or row.bye_week


def _compute_vbd(rows: list[DraftRow], roster: dict[str, int], teams: int) -> None:
    by_pos: dict[str, list[DraftRow]] = {}
    for r in rows:
        by_pos.setdefault(r.primary_pos or "?", []).append(r)
    for lst in by_pos.values():
        lst.sort(key=lambda r: -(r.proj_points or 0))

    flex_slots = roster.get("FLEX", 0) * teams
    for pos, lst in by_pos.items():
        starters = roster.get(pos, 0) * teams
        demand = starters + flex_slots * _FLEX_SPLIT.get(pos, 0.0)
        idx = max(0, min(len(lst) - 1, round(demand) - 1))
        repl = lst[idx].proj_points if lst else 0.0
        for r in lst:
            r.vbd = round((r.proj_points or 0) - repl, 1)
