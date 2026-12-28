"""Every FPL number is a mix: the board's own model, the learned model's number
for that gameweek, and the player's points per gameweek so far."""

from __future__ import annotations

from functools import partial
from unittest import mock

import pytest

from fantasy.leagues.fpl import board
from fantasy.leagues.fpl.players import FplPlayer
from test_fpl_availability import FIT, NEXT_GW, _board, _el, _out, _xpts


def _told(learned: dict[int, dict[str, float]], *els, **kw) -> dict[str, FplPlayer]:
    """The board, built with the learned model's numbers."""
    with mock.patch.object(board, "build", partial(board.build, learned=learned)):
        return _board(*els, **kw)


def test_the_learned_model_counts_half():
    alone = _board(FIT, _el(2, 2))["2"]
    level = {gw: {"2": x} for gw, x in enumerate(_xpts(alone), NEXT_GW)}
    assert _xpts(_told(level, FIT, _el(2, 2))["2"]) == pytest.approx(_xpts(alone), abs=0.02)
    high = _told({gw: {"2": x["2"] + 2} for gw, x in level.items()}, FIT, _el(2, 2))["2"]
    assert _xpts(high) == pytest.approx([x + 1 for x in _xpts(alone)], abs=0.02)
    # so does the rest of the season, which it doesn't predict match by match
    assert high.ros / alone.ros == pytest.approx(high.horizon / alone.horizon, rel=0.03)


def test_points_so_far_count_too():
    more = _board(FIT, _el(2, 2, total_points=134))["2"]
    assert more.horizon - _board(FIT, _el(2, 2))["2"].horizon == pytest.approx(6, abs=0.3)  # half of +2 a week


def test_the_learned_model_has_no_say_on_someone_coming_back():
    hurt = _out("Hamstring injury - Expected back 13 Jan", added="2026-12-14")
    zeros = {2: {16: 0, 17: 0}}
    low = {gw: {"2": 0.1} for gw in range(NEXT_GW, NEXT_GW + 6)}  # it only sees that he hasn't played
    b, told = _board(FIT, hurt, minutes=zeros), _told(low, FIT, hurt, minutes=zeros)
    assert _xpts(told["2"]) == _xpts(b["2"]) and _xpts(b["2"])[-1] > 2


def test_a_double_gameweek_is_shared_out_by_match():
    # 6 for the double, 2 for the single, then 8 over 4 units of kindness
    assert board._per_match({18: 6.0, 19: 2.0}, [18, 18, 19, 20], [0.5, 1.5, 2.0, 1.0]) == [1.5, 4.5, 2.0, 2.0]
    assert board._per_match({}, [18, 19], [1.0, 1.0]) == [None, None]
