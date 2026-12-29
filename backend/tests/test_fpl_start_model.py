"""The learned start chances: sensible on clear cases, and where the board uses them."""

from __future__ import annotations

import pytest

from fantasy.leagues.fpl import start_model as SM
from fantasy.leagues.fpl.board import _p_start, _started_last
from test_fpl_draft import _el


def chance(minutes: list[int], season: float, games: int = 15, **kw: float) -> float:
    return SM.chance(SM.features(minutes, [m >= 45 for m in minutes], season, games, **kw))  # type: ignore[arg-type]


def test_clear_cases() -> None:
    assert chance([90] * 5, 1350) > 0.93
    assert chance([0] * 5, 0) < 0.06
    # dropped once, a regular is still about even; a new starter isn't a regular yet
    assert 0.35 < chance([90, 90, 90, 90, 0], 1200) < 0.65
    assert chance([0, 0, 90, 90, 90], 270) < chance([90] * 5, 1350)


def test_a_free_place_helps_and_double_gameweeks_do_not_count_twice() -> None:
    assert chance([20, 20, 20], 400) < chance([20, 20, 20], 400, opened=1.0) < 0.5
    assert chance([180, 180, 180], 1350) == chance([90, 90, 90], 1350)


@pytest.mark.parametrize(("started", "never"), [([], 0.0), ([False] * 2, 0.0), ([False] * 3, 1.0), ([True, *[False] * 5], 1.0)])
def test_not_starting_counts_once_there_is_enough_to_go_by(started: list[bool], never: float) -> None:
    assert SM.features([0] * len(started), started, 0, 10)["no_starts"] == never


def test_the_board_uses_it_from_the_fourth_gameweek_on() -> None:
    args = dict(depth_bump=0.3, override=None, assume_fit=True, started=[True] * 3)
    el = _el(minutes=1350, starts=15, draft_rank=600)
    learned, _ = _p_start(el, 15, [90] * 3, **args)  # type: ignore[arg-type]
    assert learned == round(SM.chance(SM.features([90] * 3, [True] * 3, 1350, 15)), 3)  # no rank, no bump
    assert _p_start(el, 15, [90] * 3, **{**args, "override": 0.2})[0] == 0.2  # type: ignore[arg-type]
    early = [_p_start(_el(draft_rank=r, minutes=180, starts=2), 2, [90, 90], 0.0, None, True)[0] for r in (10, 600)]
    assert early[0] > early[1]


def test_the_last_line_up() -> None:
    assert _started_last({16: (False, 0), 17: (True, 80)}) and not _started_last({16: (True, 90), 17: (False, 0)})
    assert not _started_last({})
