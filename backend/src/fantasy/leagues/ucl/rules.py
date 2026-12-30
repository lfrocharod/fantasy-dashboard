"""UEFA's rules for the Champions League fantasy game, 2026/27, by matchday.

The league phase is matchdays 1 to 8. The knockout rounds are 9 to 17, two legs
each and then the final. The budget, the players allowed from one club and the
free transfers change along the way, so whatever builds, checks or changes a
squad asks here. From the game's own rules page, read in December 2026.
"""

from __future__ import annotations

from typing import NamedTuple

from fantasy.leagues.ucl.types import Position

SQUAD_QUOTA: dict[Position, int] = {"GK": 2, "DEF": 5, "MID": 5, "FWD": 3}
SQUAD_SIZE = 15
XI_MIN: dict[Position, int] = {"GK": 1, "DEF": 3, "MID": 2, "FWD": 1}
XI_MAX: dict[Position, int] = {"GK": 1, "DEF": 5, "MID": 5, "FWD": 3}
XI_SIZE = 11


class Round(NamedTuple):
    name: str
    matchdays: range
    per_club: int  # players a squad may have from one club


ROUNDS = (
    Round("league phase", range(1, 9), 3),
    Round("play-offs", range(9, 11), 4),
    Round("round of 16", range(11, 13), 4),
    Round("quarter-finals", range(13, 15), 5),
    Round("semi-finals", range(15, 17), 6),
    Round("final", range(17, 18), 8),
)
LEAGUE_PHASE = ROUNDS[0].matchdays[-1]
FINAL = ROUNDS[-1].matchdays[-1]

# Free transfers before each matchday. Before the league phase, the play-offs and
# the round of 16 everyone may change the whole squad, and no chip can be played.
UNLIMITED = frozenset({1, 9, 11})
FREE_TRANSFERS = 2  # in the league phase
KNOCKOUT_TRANSFERS = {10: 2, 12: 3, 13: 5, 14: 3, 15: 5, 16: 3, 17: 5}
CARRIED = 1  # unused ones that stay for the next matchday, in the league phase only
TRANSFER_COST = 4  # points off your total for each one beyond the free ones
SOME = 5  # more changes than this are a new squad, and the app shows them as one


def round_of(matchday: int) -> Round:
    return next((r for r in ROUNDS if matchday in r.matchdays), ROUNDS[-1] if matchday > FINAL else ROUNDS[0])


def max_per_club(matchday: int) -> int:
    return round_of(matchday).per_club


def budget(matchday: int) -> float:
    """What a new squad may cost, in millions. Yours can cost what it's worth
    today plus your bank, which is more once your players' prices have risen."""
    return 100.0 if matchday <= LEAGUE_PHASE else 105.0


def free_transfers(matchday: int, unused: int = 0) -> int:
    """`unused`: free transfers left over from the matchday before. After a chip
    that's none."""
    if matchday in UNLIMITED:
        return SQUAD_SIZE
    new = KNOCKOUT_TRANSFERS.get(matchday, FREE_TRANSFERS)
    follows = matchday - 1 not in UNLIMITED and matchday <= LEAGUE_PHASE
    return new + (min(CARRIED, max(0, unused)) if follows else 0)
