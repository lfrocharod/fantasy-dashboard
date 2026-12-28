"""Eleven start for a club, so its players' start chances must add up to that."""

from __future__ import annotations

import pytest

from fantasy.leagues.ucl.model.params import ModelParams
from fantasy.leagues.ucl.model.projections import fit_lineup
from fantasy.leagues.ucl.pipeline import _build_projections
from fantasy.leagues.ucl.types import Fixture, Player, Team

SQUAD = ["GK"] * 3 + ["DEF"] * 8 + ["MID"] * 8 + ["FWD"] * 5
TEAMS = {i: Team(uefa_team_id=i, name=f"T{i}") for i in (1, 2)}
FIXTURE = Fixture(uefa_match_id=1, matchday=7, home_team_id=1, away_team_id=2)


def _chances(confirmed: dict[int, str] | None = None, out: int = 0) -> dict[int, float]:
    players = [Player(uefa_player_id=i, name=f"P{i}", team_id=1, position=pos, price=5.0 + i % 3,  # type: ignore[arg-type]
                      minutes_prior=0.6, status_code=2 if i <= out else 0)
               for i, pos in enumerate(SQUAD, start=1)]
    built = _build_projections(players, TEAMS, [FIXTURE], {}, 7, ModelParams(sim_n=200), None, confirmed)
    return {p.player_id: p.p_start for p in built}


def test_a_clubs_start_chances_add_up_to_one_eleven() -> None:
    p = _chances()
    assert sum(p[i] for i in (1, 2, 3)) == pytest.approx(1, abs=0.01)
    assert sum(p[i] for i in range(4, 25)) == pytest.approx(10, abs=0.05)


def test_an_injured_keeper_leaves_his_place_to_the_others() -> None:
    p = _chances(out=1)
    assert p[1] == 0
    assert p[2] + p[3] == pytest.approx(1, abs=0.01)


def test_a_lineup_that_is_out_is_left_alone() -> None:
    p = _chances({i: "start" if i in (1, *range(4, 14)) else "bench" for i in range(1, 25)})
    assert (p[1], p[2], p[4], p[24]) == (0.99, 0.03, 0.99, 0.03)


def test_the_doubtful_give_way_first() -> None:
    sure, doubt, other = fit_lineup([0.97, 0.5, 0.5], 1)
    assert sure == pytest.approx(0.79, abs=0.01) and doubt == other == pytest.approx(0.105, abs=0.01)
    assert fit_lineup([0.5, 0.3], 1) == [0.5, 0.3]  # never raised
