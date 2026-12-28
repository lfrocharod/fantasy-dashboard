"""Use every free transfer now, or save one for the next matchday?

Usually a transfer is worth making early. But when all matches of the next
matchday start together, the teams are out before its deadline: transfers made
then go to players who start, and cover for yours who don't. One more of those
can be worth more than one now.

Both ways are played out on the same random line-ups. What you'd do once they're
known is the best answer to each, by the same search as everywhere else.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

from fantasy.leagues.ucl import rules
from fantasy.leagues.ucl.model.projections import comes_on
from fantasy.leagues.ucl.model.swaps import Market
from fantasy.leagues.ucl.types import Position

if TYPE_CHECKING:
    from fantasy.leagues.ucl.model.optimizer import OptPlayer

LINEUPS = 100  # the difference between two plans is then right to about 0.1 points
SHARES = (0.0, 0.5, 1.0)  # what the next matchday may count for when picking what to try
TRIES = 3  # for each of those
AS_A_SUB: dict[Position, float] = {"GK": 0.0, "DEF": 0.9, "MID": 1.5, "FWD": 1.6}  # points of someone who comes on


class Next(NamedTuple):
    """What to expect of a player on the next matchday."""

    xpts: float
    p_start: float


class Plan(NamedTuple):
    out: list[OptPlayer]
    in_: list[OptPlayer]
    now: float  # your best eleven and its captain on this matchday
    later: float  # and on the next one, after the transfers you'd make then
    left: int  # how many of those are free

    @property
    def both(self) -> float:
        return self.now + self.later


def compare(squad: Sequence[OptPlayer], pool: Iterable[OptPlayer], everyone: Iterable[OptPlayer],
            following: Mapping[int, Next], *, matchday: int, bank: float, free: int, lineups: int = LINEUPS,
            ) -> list[Plan]:
    """The best plans that use all `free` transfers now and those that save one,
    best first. `pool`: who's worth buying now. `everyone`: also those who may
    only start on the next matchday."""
    pool = list(pool)
    tried: dict[tuple[frozenset[int], frozenset[int]], tuple[list[OptPlayer], list[OptPlayer]]] = {}
    for n in {free, free - 1}:
        for out, in_ in _worth_trying(squad, pool, following, n, matchday, bank):
            tried[frozenset(p.player_id for p in out), frozenset(p.player_id for p in in_)] = out, in_

    today = Market([*squad, *pool], lambda p: p.xpts, per_club=rules.max_per_club(matchday))
    plans = []
    for out, in_ in tried.values():
        after = [p for p in squad if p not in out] + in_
        money = bank + sum(p.price for p in out) - sum(p.price for p in in_)
        now = today.best(after, 0, bank=money)
        if now:
            left = rules.free_transfers(matchday + 1, unused=free - len(out))
            plans.append((out, in_, now.value, after, money, left))

    known = list({p.player_id: p for p in (*everyone, *pool, *squad)}.values())
    ids = [p.player_id for p in known]
    totals = np.zeros(len(plans))
    for points in _line_ups(known, following, lineups):
        by_id = dict(zip(ids, points, strict=True))
        market = Market(known, lambda p, by_id=by_id: by_id[p.player_id],  # type: ignore[misc]
                        per_club=rules.max_per_club(matchday + 1), in_one=2)
        for i, (_, _, _, after, money, left) in enumerate(plans):
            totals[i] += max(s.value for n in range(left + 1) if (s := market.best(after, n, bank=money)))
    found = [Plan(out, in_, now, float(total) / lineups, left)
             for (out, in_, now, _, _, left), total in zip(plans, totals, strict=True)]
    return sorted(found, key=lambda p: -p.both)


def _worth_trying(squad: Sequence[OptPlayer], pool: list[OptPlayer], following: Mapping[int, Next], n: int,
                  matchday: int, bank: float) -> Iterable[tuple[list[OptPlayer], list[OptPlayer]]]:
    if n == 0:
        yield [], []
        return
    nothing = Next(0.0, 0.0)
    for share in SHARES:
        players = [*squad, *pool]
        for _ in range(TRIES):
            market = Market(players, lambda p, share=share: p.xpts + share * following.get(p.player_id, nothing).xpts,  # type: ignore[misc]
                            per_club=rules.max_per_club(matchday), in_one=2)
            found = market.best(squad, n, bank=bank)
            if found is None:
                break
            yield found.out, found.in_
            players = [p for p in players if p not in found.in_]


def _line_ups(players: Sequence[OptPlayer], following: Mapping[int, Next], n: int) -> Iterable[np.ndarray]:
    """Everyone's points in `n` possible line-ups of the next matchday."""
    start = np.array([following[p.player_id].p_start if p.player_id in following else 0.0 for p in players])
    xpts = np.array([following[p.player_id].xpts if p.player_id in following else 0.0 for p in players])
    benched = np.array([comes_on(s) * AS_A_SUB[p.position] for s, p in zip(start, players, strict=True)])
    starting = np.maximum(0.0, xpts - (1 - start) * benched) / np.maximum(start, 0.01)
    rng = np.random.default_rng(8)
    for _ in range(n):
        yield np.where(rng.random(len(players)) < start, starting, benched)
