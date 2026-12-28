"""The Champions League rules by matchday, and that the advice follows them."""

from __future__ import annotations

import pytest

from fantasy.leagues.ucl import rules
from fantasy.leagues.ucl.model.optimizer import OptPlayer, build_squad, plan_transfers

MATCHDAYS = range(1, 18)


def test_every_matchday_has_one_round() -> None:
    assert [md for r in rules.ROUNDS for md in r.matchdays] == list(MATCHDAYS)
    assert (rules.LEAGUE_PHASE, rules.FINAL) == (8, 17)


def test_the_limits_grow_with_the_rounds() -> None:
    assert [rules.max_per_club(md) for md in MATCHDAYS] == [3] * 8 + [4] * 4 + [5] * 2 + [6] * 2 + [8]
    assert [rules.budget(md) for md in (1, 8, 9, 17)] == [100, 100, 105, 105]


def test_free_transfers_by_matchday() -> None:
    assert [rules.free_transfers(md) for md in MATCHDAYS] == [15] + [2] * 7 + [15, 2, 15, 3, 5, 3, 5, 3, 5]
    # one unused transfer stays, in the league phase only, and nothing is left of an unlimited matchday
    assert [rules.free_transfers(md, unused=2) for md in (2, 3, 8)] == [2, 3, 3]
    assert [rules.free_transfers(md, unused=1) for md in (8, 9, 10, 12, 14)] == [3, 15, 2, 3, 3]
    assert rules.free_transfers(5, unused=0) == rules.free_transfers(5, unused=-1) == 2


def _player(i: int, position: str, club: int, xpts: float, price: float = 5.0) -> OptPlayer:
    return OptPlayer(player_id=i, name=f"P{i}", team=f"C{club}", club_id=club, position=position,  # type: ignore[arg-type]
                     price=price, xpts=xpts)


@pytest.mark.parametrize(("matchday", "allowed"), [(8, False), (10, True)])
def test_a_fourth_player_from_a_club_waits_for_the_knockouts(matchday: int, allowed: bool) -> None:
    positions = ["GK"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3
    squad = [_player(i, p, 1 if i in (2, 3, 7) else 10 + i, 3) for i, p in enumerate(positions)]
    star = _player(99, "FWD", 1, 9)
    moves = plan_transfers(squad, [star], 0.0, matchday=matchday, free_transfers=1, max_moves=1)
    assert [m["in"]["playerId"] for m in moves] == ([99] if allowed else [])


def test_a_new_squad_fits_the_round_it_is_for() -> None:
    """Two clubs are left in the final, so it needs seven or eight players of each."""
    each = {"GK": 2, "DEF": 6, "MID": 6, "FWD": 4}
    pool = [_player(100 * club + 10 * k + i, pos, club, 9 - i + club / 10, price=7.0)
            for club in (1, 2) for k, (pos, n) in enumerate(each.items()) for i in range(n)]
    squad = build_squad(pool, matchday=rules.FINAL)
    assert len(squad) == 15 and max(sum(p.club_id == c for p in squad) for c in (1, 2)) == 8
    assert sum(p.price for p in squad) == 105
    assert build_squad(pool, matchday=8) == []  # three from each club never make a squad
