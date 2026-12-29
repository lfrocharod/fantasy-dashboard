"""How likely a fit player is to start his club's next match, learned from who did.

A logistic regression on the minutes he has had. It is small enough to keep as the
numbers below, so nothing has to be trained or loaded where the board is made.
`fantasy ml starts` fits and tests it, and prints these numbers:
docs/ml/fpl-starts.md. Injuries and doubts come on top (`board._avail`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

NEEDS = 3  # gameweeks before the season's record says enough
RUN = 5  # gameweeks looked at for "hasn't started once"

# Fitted on 2025-26 and gameweeks 4-17 of 2026-27.
WEIGHTS = {
    "last": 1.789,  # share of the last gameweek he was on the pitch, 0-1
    "last3": 1.445,  # the same, over the last three
    "season": 2.271,  # and over the season
    "no_starts": -0.579,  # not one start in the last five (at least three known)
    "keeper": -0.253,
    "opened": 0.287,  # places of the last line-up, in his position, now free
}
INTERCEPT = -2.640


def features(minutes: Sequence[int], started: Sequence[bool], season_minutes: float, games: int,
             keeper: bool = False, opened: float = 0.0) -> dict[str, float]:
    """`minutes` and `started`: the gameweeks he was available for, oldest first.
    `games`: how many he has been available for this season. `opened`: team-mates in
    his position who started the last match, each counted as far as he's out now."""
    played = [min(1.0, m / 90) for m in minutes]
    run = started[-RUN:]
    return {
        "last": played[-1] if played else 0.0,
        "last3": sum(played[-3:]) / len(played[-3:]) if played else 0.0,
        "season": min(1.0, season_minutes / (90 * max(1, games))),
        "no_starts": float(len(run) >= NEEDS and not any(run)),
        "keeper": float(keeper),
        "opened": opened,
    }


def chance(x: Mapping[str, float]) -> float:
    return 1 / (1 + math.exp(-INTERCEPT - sum(w * x[k] for k, w in WEIGHTS.items())))
