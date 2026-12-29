"""Who starts in the Premier League now, for the English clubs in the Champions League.

The league form the projections go by has stood still since 1 November 2026, when its
source went quiet. For the English clubs the app has something newer of its own: with
every FPL update it stores each player's chance to start his club's next league match
if he's fit, learned from his last gameweeks (fpl/start_model.py). So nothing is
fetched here: `league_starts` finds each player in that list.

Vercel runs this with the plain package, so it does without the `jobs` extra
(rapidfuzz), which the other name matching needs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from difflib import SequenceMatcher
from typing import NamedTuple

from fantasy.core.text import normalise
from fantasy.leagues.ucl.types import Player, Team

SAME_NAME = 0.88  # of 1, for two spellings of a name
# Clubs go by their three letters, the same at UEFA and FPL. With fewer players than
# this in common it's another club with those letters.
SAME_CLUB = 8


class Row(NamedTuple):
    """A Premier League player as the FPL part has him."""

    club: str
    name: str  # in full
    shirt: str
    position: str
    starts: float


def _alike(player: Player, row: Row) -> float:
    """How sure it is that they're the same man, from 0. Two men can share a first
    name ("Gabriel"), so the whole name, the name on the shirt and the position
    break ties."""
    if (player.position == "GK") != (row.position == "GK"):
        return 0.0
    mine, full, shirt = normalise(player.name), normalise(row.name), normalise(row.shirt)
    if not mine or not full:
        return 0.0
    if mine == shirt or set(mine.split()) <= set(full.split()):
        alike = 1.0  # "Bruno Fernandes" is "Bruno Borges Fernandes"
    else:
        alike = max(SequenceMatcher(None, mine, other).ratio() for other in (full, shirt))
        if mine.split()[-1] == full.split()[-1] and mine[0] == full[0]:
            alike = max(alike, SAME_NAME)  # "Ben White" is "Benjamin White"
    if alike < SAME_NAME:
        return 0.0
    return alike + 0.05 * (mine in (full, shirt)) + 0.03 * (player.position == row.position)


def league_starts(players: Iterable[Player], teams: Mapping[int, Team], rows: Iterable[Row]) -> dict[int, float]:
    """{player: his chance to start his club's next league match, if he's fit}, for
    the clubs in `rows`. Anyone it isn't sure about is left out."""
    by_club: dict[str, list[Row]] = {}
    for r in rows:
        by_club.setdefault(r.club, []).append(r)
    pairs = []
    for p in players:
        team = teams.get(p.team_id)
        likely = [(_alike(p, r), r) for r in by_club.get(team.code if team else "", [])]
        likely = sorted((x for x in likely if x[0]), key=lambda x: -x[0])
        if likely and (len(likely) == 1 or likely[0][0] > likely[1][0]):
            pairs.append((likely[0][0], p, likely[0][1]))
    found: dict[int, tuple[int, float]] = {}
    taken: set[Row] = set()
    for _, p, r in sorted(pairs, key=lambda x: -x[0]):
        if r not in taken:
            taken.add(r)
            found[p.uefa_player_id] = p.team_id, r.starts
    known = Counter(club for club, _ in found.values())
    return {i: starts for i, (club, starts) in found.items() if known[club] >= SAME_CLUB}
