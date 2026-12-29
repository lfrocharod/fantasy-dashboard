"""Why each player has the start chance he has, and how it moved.

The board works the chance out (`board._p_start`); this puts its main reason
in words, from the same things it looks at: FPL's flag and news, the last few
gameweeks' starts, and the team-mates in his position. The chances are kept
for every gameweek, so the page can show what changed since the last one and
they can be graded later.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fantasy.leagues.fpl.availability import OUT

LOOKBACK = 5  # gameweeks a reason looks at
MIN_TURNS = 2  # starts each of two players needs before they "take turns"


@dataclass(slots=True)
class Mate:
    """A player as far as his team-mates' places are concerned."""

    ext_id: str
    name: str
    # {gameweek: did he start}, only the gameweeks he was available for
    started: Mapping[int, bool] = field(default_factory=dict)
    out: bool = False  # not available for the next match


def _last(started: Mapping[int, bool]) -> list[bool]:
    return [started[gw] for gw in sorted(started)][-LOOKBACK:]


def shares_with(me: Mate, mates: Sequence[Mate]) -> list[Mate]:
    """Fit team-mates in his position who started exactly when he didn't, in
    each of the last few gameweeks both were available for, and more than once
    each way. It says what happened, not who is next."""
    out = []
    for m in mates:
        both = sorted(set(me.started) & set(m.started))[-LOOKBACK:]
        mine = sum(me.started[gw] for gw in both)
        if (m.ext_id != me.ext_id and not m.out and len(both) >= 2 * MIN_TURNS
                and all(me.started[gw] != m.started[gw] for gw in both)
                and MIN_TURNS <= mine <= len(both) - MIN_TURNS):
            out.append(m)
    return out


def _record(run: Sequence[bool]) -> str:
    if not run:
        return "no recent gameweeks to go by"
    n, k = len(run), sum(run)
    if n == 1:
        return "started the last gameweek" if k else "didn't start the last gameweek"
    if k == n:
        return f"started each of the last {n}"
    if k == 0:
        return f"started none of the last {n}"
    tail = "" if run[-1] else ", not the latest"
    return f"started {k} of the last {n}{tail}"


def why(el: Mapping[str, Any], me: Mate, mates: Sequence[Mate], *, missed: int = 0,
        opened_by: Sequence[Mate] = (), override: bool = False,
        lineups: tuple[int, int] = (0, 0)) -> str:
    """The main reason for his start chance in the next match, in one line.
    `missed`: gameweeks he has just sat out injured or banned. `opened_by`:
    team-mates in his position who started the last match and are out now.
    `lineups`: predicted lineups with him in, and without."""
    news = str(el.get("news") or "").strip().rstrip(".")
    status = el.get("status", "a")
    if override:
        return "your own setting"
    if status in OUT:
        return news or "not available"
    run = _last(me.started)
    parts = [news] if status == "d" and news else []
    if missed:
        parts.append(f"back after missing {'a gameweek' if missed == 1 else f'{missed} gameweeks'}")
    if shared := shares_with(me, mates):
        names = " and ".join(m.name for m in shared[:2])
        turn = "he started the latest" if run and run[-1] else "not the latest"
        parts.append(f"has taken turns with {names}: {sum(run)} of the last {len(run)}, {turn}")
    else:
        parts.append(_record(run))
    if opened_by and not (run and all(run)):
        verb = "is" if len(opened_by) == 1 else "are"
        parts.append(f"{' and '.join(m.name for m in opened_by[:2])} {verb} out")
    if n := sum(lineups):
        parts.append(f"in {lineups[0] or 'none'} of {n} predicted lineups" if n > 1 else
                     f"{'in' if lineups[0] else 'not in'} the one predicted lineup found")
    text = " · ".join(parts)
    return text[0].upper() + text[1:]


def remember(kept: Mapping[str, Mapping[str, float]] | None, gw: int,
             chances: Mapping[str, float]) -> dict[str, dict[str, float]]:
    """The stored chances, {gameweek: {player: chance}}, with this gameweek's
    refreshed. An earlier gameweek keeps its last numbers from before its
    deadline. Players with no chance are left out: missing means 0. A lower
    gameweek than the ones kept is a new season, which starts afresh."""
    old = {int(k): dict(v) for k, v in (kept or {}).items()}
    if old and gw < max(old):
        old = {}
    old[gw] = {ext: round(p, 2) for ext, p in chances.items() if p > 0}
    return {str(k): old[k] for k in sorted(old)}


def before(kept: Mapping[str, Mapping[str, float]] | None, gw: int) -> Mapping[str, float] | None:
    """The chances for the gameweek just before `gw`; None if they weren't kept."""
    return (kept or {}).get(str(gw - 1))
