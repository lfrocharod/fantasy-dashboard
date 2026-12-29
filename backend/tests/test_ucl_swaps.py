"""The transfer search finds the best swaps there are: checked against trying them all."""

from __future__ import annotations

import random
from collections import Counter
from itertools import combinations, count

import pytest

from fantasy.leagues.ucl.model.optimizer import OptPlayer, plan_transfers
from fantasy.leagues.ucl.model.swaps import Market
from fantasy.leagues.ucl.model.xi import best_xi
from fantasy.leagues.ucl.rules import SQUAD_QUOTA


def _worth(squad: list[OptPlayer]) -> float:
    starters, _, _, points = best_xi(squad, lambda p: p.xpts)
    return points + max(p.xpts for p in starters)


def _by_hand(squad: list[OptPlayer], pool: list[OptPlayer], n: int, bank: float, per_club: int) -> float | None:
    found = []
    for out in combinations(squad, n):
        rest = [p for p in squad if p not in out]
        for new in combinations(pool, n):
            clubs = Counter(p.club_id for p in (*rest, *new))
            if (sorted(p.position for p in out) == sorted(p.position for p in new)
                    and sum(p.price for p in new) <= sum(p.price for p in out) + bank + 1e-9
                    and all(clubs[p.club_id] <= per_club for p in new)):
                found.append(_worth([*rest, *new]))
    return max(found, default=None)


@pytest.mark.parametrize("seed", range(12))
def test_it_finds_what_trying_everything_finds(seed: int) -> None:
    r, ids = random.Random(seed), count()

    def player(position: str, best: float) -> OptPlayer:
        return OptPlayer(next(ids), "x", "", r.randint(1, 6), position, round(r.uniform(4, 11), 1),  # type: ignore[arg-type]
                         round(r.uniform(0, best), 2))

    squad = [player(pos, 9) for pos, n in SQUAD_QUOTA.items() for _ in range(n)]
    pool = [player(r.choice(list(SQUAD_QUOTA)), 12) for _ in range(10)]
    bank = round(r.uniform(0, 2), 1)
    market = Market([*squad, *pool], lambda p: p.xpts, per_club=3)
    for n in range(3):
        found, best = market.best(squad, n, bank=bank), _by_hand(squad, pool, n, bank, 3)
        assert (found.value if found else None) == (pytest.approx(best) if best is not None else None)
        if found:  # and its transfers really give that
            assert len(found.out) == len(found.in_) == n
            assert _worth([p for p in squad if p not in found.out] + found.in_) == pytest.approx(found.value)


def _squad() -> list[OptPlayer]:
    ids = count(1)
    return [OptPlayer(i := next(ids), f"{pos}{k}", "", i, pos, 6.0, 4.0 - k / 10)
            for pos, n in SQUAD_QUOTA.items() for k in range(n)]


def test_one_transfer_can_pay_for_another() -> None:
    """The star costs more than there is, until a defender makes room for a cheaper one."""
    star = OptPlayer(91, "Star", "", 91, "FWD", 8.0, 12.0)
    cheap = OptPlayer(92, "Cheap", "", 92, "DEF", 4.0, 0.0)
    moves = plan_transfers(_squad(), [star, cheap], 0.0, matchday=5, free_transfers=2)
    assert [(m["out"]["name"], m["in"]["name"]) for m in moves] == [("DEF4", "Cheap"), ("FWD2", "Star")]
    assert [m["frees"] for m in moves] == [2.0, -2.0]
    assert moves[0]["horizonGain"] == 0 and moves[1]["horizonGain"] > 15  # he'd be captain too
    # with one free transfer the other costs 4 points, and it's still worth it
    assert [m["hitCost"] for m in plan_transfers(_squad(), [star, cheap], 0.0, matchday=5, free_transfers=1)] == [0, 4]


def test_a_transfer_has_to_be_a_clear_win() -> None:
    a_bit = OptPlayer(91, "A bit better", "", 91, "GK", 6.0, 4.2)  # 0.4 with the armband
    assert plan_transfers(_squad(), [a_bit], 0.0, matchday=5, free_transfers=2) == []
