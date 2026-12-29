"""What to change between match days: the maths."""

from __future__ import annotations

import itertools
import random

import pytest

from fantasy.leagues.ucl.model import in_play as I

SHAPE = ("GK", "DEF", "DEF", "DEF", "MID", "MID", "MID", "MID", "FWD", "FWD", "FWD")
BENCH = ("GK", "DEF", "DEF", "MID")


def man(i: int, position: str, points: float, plays: float = 1.0, waiting: bool = False) -> I.Man:
    return I.Man(i, position, points, plays, waiting, order=i)


def squad(points: float = 5.0) -> tuple[list[I.Man], list[I.Man]]:
    return ([man(i, p, points) for i, p in enumerate(SHAPE)],
            [man(11 + i, p, points) for i, p in enumerate(BENCH)])


def test_automatic_subs_keep_a_legal_eleven() -> None:
    xi, bench = squad()
    # a defender out of three can only be replaced by a defender: the keeper and the midfielder stay
    assert [(a.id, b.id) for a, b in I.auto_subs(xi, bench, {1})] == [(1, 12)]
    # the first defender on the bench never played either
    assert [(a.id, b.id) for a, b in I.auto_subs(xi, bench, {1, 12})] == [(1, 13)]
    assert I.auto_subs(xi, bench, {0, 11}) == []  # both keepers


def test_what_automatic_subs_are_worth() -> None:
    xi, bench = squad()
    xi[1] = man(1, "DEF", 0.0, plays=0.0)  # never played
    assert I.auto_subs_worth(xi, bench) == 5
    xi[1] = man(1, "DEF", 3.0, plays=0.75, waiting=True)  # one time in four he won't
    assert I.auto_subs_worth(xi, bench) == pytest.approx(0.25 * 5)
    # a substitute who may not play either brings his points when he does
    bench[1], bench[2] = man(12, "DEF", 2.0, plays=0.5, waiting=True), man(13, "DEF", 0.0, plays=0.0)
    assert I.auto_subs_worth(xi, bench) == pytest.approx(0.25 * 0.5 * 4)


def test_leaves_a_good_team_alone() -> None:
    xi, bench = squad()
    bench[3] = man(14, "MID", 5.4, waiting=True)
    plan = I.best_changes(xi, bench, captain=8)
    assert plan.swaps == [] and plan.captain == 8 and plan.gain == 0


def test_same_position_first_when_pairing() -> None:
    xi, bench = squad()
    xi[4], xi[8] = man(4, "MID", 1.0), man(8, "FWD", 2.0)
    bench[1], bench[3] = man(12, "DEF", 6.0, waiting=True), man(14, "MID", 6.5, waiting=True)
    plan = I.best_changes(xi, bench, captain=9, auto_subs_on=False)
    assert [(a.id, b.id) for a, b in plan.swaps] == [(4, 14), (8, 12)]
    assert plan.gain == pytest.approx(5.5 + 4.0 + 6.5 - 5.0)  # the midfielder takes the armband too


def test_against_trying_everything() -> None:
    """The plan is never beaten by a legal set of changes, counted by hand."""
    r = random.Random(7)
    for _ in range(25):
        xi = [man(i, p, r.randint(0, 9)) if r.random() < 0.6 else man(i, p, r.uniform(1, 7), 1.0, True)
              for i, p in enumerate(SHAPE)]
        bench = [man(11 + i, p, r.uniform(1, 9), 1.0, True) for i, p in enumerate(BENCH)]
        plan = I.best_changes(xi, bench, captain=8, auto_subs_on=False)
        best = 0.0
        for n in range(5):
            for on, off in itertools.product(itertools.combinations(bench, n), itertools.combinations(xi, n)):
                team = [m for m in xi if m not in off] + list(on)
                where = [m.position for m in team]
                if (where.count("GK") != 1 or not 3 <= where.count("DEF") <= 5 or not 2 <= where.count("MID") <= 5
                        or not 1 <= where.count("FWD") <= 3):
                    continue
                for cap in (m for m in team if m.waiting or m.id == 8):
                    gain = sum(m.points for m in team) - sum(m.points for m in xi) + cap.points - xi[8].points
                    best = max(best, gain)
        # small changes are left out on purpose: half a point each, a point together
        assert plan.gain <= best + 1e-9
        assert plan.gain >= best - 0.5 * 5 - 1e-9 or best < I.WORTH_IT + 0.5 * 5
