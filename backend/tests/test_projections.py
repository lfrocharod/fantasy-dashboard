from dataclasses import replace

import pytest

from fantasy.leagues.ucl.model.params import ModelParams
from fantasy.leagues.ucl.model.projections import (
    _percentile,
    compose_start,
    fitness,
    project_player,
)
from fantasy.leagues.ucl.model.team_strength import goals_a_match
from fantasy.leagues.ucl.types import Fixture, Player, PlayerStat, Season, Team

PARAMS = ModelParams()

STRONG = Team(uefa_team_id=1, name="Strong", attack_rating=1.3, defence_rating=0.8)
WEAK = Team(uefa_team_id=2, name="Weak", attack_rating=0.8, defence_rating=1.3)


def _player(pos, pid=10, form=3.0, status=0):
    return Player(uefa_player_id=pid, name="Test Player", team_id=1, position=pos,
                  price=8.0, uefa_form=form, status_code=status)


def _stat(pid=10, npxg90=0.6, xag90=0.3, minutes=1200, matches=15):
    return PlayerStat(player_id=pid, npxg90=npxg90, xag90=xag90, minutes=minutes, matches=matches)


def test_captain_is_double():
    p = project_player(_player("FWD"), _stat(), STRONG, WEAK, True, 5, PARAMS)
    assert abs(p.xpts_captain - 2 * p.xpts) <= 0.011


def test_striker_beats_benchwarmer():
    starter = project_player(_player("FWD"), _stat(minutes=1400, matches=15), STRONG, WEAK, True, 5, PARAMS)
    fringe = project_player(
        _player("FWD", pid=11), _stat(pid=11, npxg90=0.1, xag90=0.05, minutes=200, matches=12),
        STRONG, WEAK, True, 5, PARAMS,
    )
    assert starter.xpts > fringe.xpts
    assert starter.p_start > fringe.p_start


def test_confirmed_lineup_overrides_the_model():
    # a nailed-looking starter who's actually benched -> ~0, and vice versa.
    nailed = _player("FWD")
    nailed.minutes_prior = 0.97
    benched = project_player(nailed, _stat(minutes=1400, matches=16), STRONG, WEAK,
                             True, 5, PARAMS, confirmed="bench")
    assert benched.p_start < 0.1
    assert benched.components["confirmed"] == -1.0

    rotation = _player("FWD", pid=11)
    rotation.minutes_prior = 0.25
    starting = project_player(rotation, _stat(pid=11, minutes=300, matches=6), STRONG,
                              WEAK, True, 5, PARAMS, confirmed="start")
    assert starting.p_start >= 0.95
    assert starting.components["confirmed"] == 1.0
    assert starting.xpts > benched.xpts

    # not even on the bench: he can't come on either
    absent = project_player(nailed, _stat(minutes=1400, matches=16), STRONG, WEAK, True, 5, PARAMS, confirmed="out")
    assert absent.p_start == absent.xpts == absent.exp_minutes == 0 and absent.components["confirmed"] == -2.0
    # and a flag UEFA forgot to take off doesn't count once he's named
    back = project_player(_player("MID", status=2), _stat(), STRONG, WEAK, True, 5, PARAMS, confirmed="start")
    assert back.p_start >= 0.95 and back.xpts > 1


def test_a_player_who_is_out_wont_start():
    out = project_player(_player("MID", status=2), _stat(), STRONG, WEAK, True, 5, PARAMS)
    assert out.p_start == 0.0
    assert out.exp_minutes == 0.0


def _start(share=0.0, matches=0, stat=None, **status):
    p = replace(_player("MID"), minutes_prior=share, club_matches=matches, **status)
    return compose_start(p, stat, None)[0]


def test_this_seasons_minutes_decide_who_starts():
    """An ever-present has 540 minutes after six matches: that is all of them,
    not 60% of an old season's 900."""
    assert _start(1.0, 6) > 0.9
    assert _start(0.0, 6) < 0.2  # whatever he cost
    assert _start(1.0, 1) < _start(1.0, 6)  # one match says less than six
    # six matches of sitting out outweigh a full league season elsewhere
    assert _start(0.0, 6, _stat(minutes=1350, matches=15)) < 0.3


def test_before_the_first_matchday_last_seasons_minutes_still_count():
    assert _start(0.95) > _start(0.2)


def test_an_injury_costs_most_for_the_match_at_hand():
    p = _player("MID", status=1)
    p.status_detail = "injured"
    now, later = fitness(p, days_ahead=1), fitness(p, days_ahead=20)
    assert now < 0.2 < 0.5 < later < 0.65
    p.status_detail = "doubtful"
    assert now < fitness(p, days_ahead=1) < 0.6
    p.status_detail = "suspended"  # misses one match, not two
    assert (fitness(p, 1, next_match=True), fitness(p, 1, next_match=False)) == (0.0, 1.0)
    assert fitness(_player("MID")) == 1.0


def test_defender_gets_clean_sheet_value_vs_weak_opponent():
    strong_def = project_player(_player("DEF"), _stat(npxg90=0.1, xag90=0.1), STRONG, WEAK, True, 5, PARAMS)
    # same defender but their team is weak and the opponent strong -> lower CS value
    weak_def = project_player(_player("DEF"), _stat(npxg90=0.1, xag90=0.1), WEAK, STRONG, False, 5, PARAMS)
    assert strong_def.components["clean_sheet"] > weak_def.components["clean_sheet"]
    assert strong_def.xpts > weak_def.xpts


def test_the_price_says_what_an_attacker_scores():
    def points(pos, **kw):
        return project_player(replace(_player(pos), **kw), None, STRONG, WEAK, True, 5, PARAMS, start_chance=0.9).xpts

    assert points("FWD", price=11.0) > points("FWD", price=7.0) + 2
    assert points("DEF", price=6.5) > points("DEF", price=4.5)
    # a hot or a cold start to the season is chance: it adds nothing to the price
    assert points("MID", uefa_form=12.0) == points("MID", uefa_form=0.0)


def _parts(pos, stat=None, **season):
    p = replace(_player(pos), season=Season(**season))
    return project_player(p, stat, STRONG, WEAK, True, 5, PARAMS, start_chance=0.9).components


def test_a_players_own_attacking_numbers_count_at_every_position():
    for pos in ("DEF", "MID", "FWD"):
        usual, quiet, sharp = (_parts(pos, s) for s in (None, _stat(npxg90=0.0, xag90=0.02), _stat(npxg90=0.7, xag90=0.4)))
        for part in ("goals", "assists", "award"):
            assert quiet[part] < usual[part] < sharp[part], (pos, part)
        # his Champions League goals count too, though far less than a league season
        scorer = _parts(pos, minutes=540, goals=4, assists=2)
        assert usual["goals"] < scorer["goals"] < sharp["goals"]
        assert _parts(pos, _stat(npxg90=0.7, minutes=90))["goals"] == usual["goals"]  # one league match says nothing


def test_own_recoveries_and_saves_take_over_as_the_matches_add_up():
    for pos in ("DEF", "MID", "FWD"):
        usual, one, six = (_parts(pos, minutes=90 * n, recoveries=9 * n)["recoveries"] for n in (0, 1, 6))
        assert usual < one < six, pos
    usual, one, six = (_parts("GK", minutes=90 * n, saves=8 * n)["saves"] for n in (0, 1, 6))
    assert usual < one < six
    assert _parts("DEF", minutes=540, saves=8)["saves"] == 0.0


def test_floor_and_ceiling_hold_seven_in_ten_scores():
    fair = {points: 0.1 for points in range(10)}
    assert (_percentile(fair, 0.15), _percentile(fair, 0.85)) == pytest.approx((1.0, 8.0))
    nailed = project_player(_player("FWD"), None, STRONG, WEAK, True, 5, PARAMS, start_chance=0.95)
    doubt = project_player(_player("FWD"), None, STRONG, WEAK, True, 5, PARAMS, start_chance=0.3)
    assert doubt.xpts_low == 0 < 1.5 < nailed.xpts_low < nailed.xpts < nailed.xpts_high
    assert doubt.xpts_high > doubt.xpts


def test_goals_a_match_follow_the_season():
    def result(home, away, status="finished"):
        return Fixture(uefa_match_id=1, matchday=1, home_team_id=1, away_team_id=2, home_goals=home,
                       away_goals=away, status=status)

    assert goals_a_match([], 1.65) == 1.65
    assert goals_a_match([result(None, None, "upcoming")], 1.65) == 1.65
    assert goals_a_match([result(3, 1)] * 18, 1.6) == pytest.approx(1.8)  # one matchday counts half


def test_easier_opponent_raises_attacking_output():
    vs_weak = project_player(_player("FWD"), _stat(), STRONG, WEAK, True, 5, PARAMS)
    vs_strong = project_player(_player("FWD"), _stat(), STRONG, STRONG, True, 5, PARAMS)
    assert vs_weak.components["goals"] > vs_strong.components["goals"]


def test_value_and_ranges_are_consistent():
    p = project_player(_player("MID"), _stat(), STRONG, WEAK, True, 5, PARAMS)
    assert p.value > 0
    assert p.xpts_low <= p.xpts <= p.xpts_high
    assert {"goals", "assists", "appearance", "clean_sheet", "cs_prob"}.issubset(p.components)
