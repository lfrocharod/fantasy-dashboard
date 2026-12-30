"""NFL values through the fantasy playoffs. Rest-of-season totals once stopped at
the regular season, so in weeks 16 and 17 every player was worth 0 and any trade
looked even."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from fantasy import home
from fantasy.leagues.nfl import season, views
from fantasy.leagues.nfl.players import NflPlayer

SLOT_COUNTS = {"0": 1, "2": 2, "4": 2, "6": 1, "23": 1}  # QB, 2 RB, 2 WR, TE, FLEX
# (id, name, ESPN position id, points a week)
PLAYERS = [(1, "Star Back", 2, 20.0), (2, "Bench Back", 2, 6.0), (3, "Third Back", 2, 12.0)]


def _build(monkeypatch: pytest.MonkeyPatch, week: int, final: str = "UNDECIDED",
           drop_weeks: tuple[int, ...] = ()) -> dict[str, float]:
    """Rest-of-season value by player from a whole board: a 15-week regular
    season with the final in week 17."""
    league = {
        "status": {"currentMatchupPeriod": week},
        "settings": {"scheduleSettings": {"matchupPeriodCount": 15, "playoffTeamCount": 4},
                     "rosterSettings": {"lineupSlotCounts": SLOT_COUNTS}},
        "teams": [{"id": 1, "roster": {"entries": []}}, {"id": 2, "roster": {"entries": []}}],
        "schedule": [{"matchupPeriodId": 17, "winner": final,
                      "home": {"teamId": 1}, "away": {"teamId": 2}}],
    }

    def stats(points: float) -> list[dict[str, Any]]:
        base = {"seasonId": 2026, "statSourceId": 1}
        weekly = [{**base, "statSplitTypeId": 1, "scoringPeriodId": w, "appliedTotal": points}
                  for w in range(1, 19) if w not in drop_weeks]
        return [*weekly, {**base, "statSplitTypeId": 0, "scoringPeriodId": 0, "appliedTotal": points * 17}]

    players = [{"player": {"id": i, "fullName": n, "defaultPositionId": pos, "proTeamId": 1,
                           "injuryStatus": "ACTIVE", "stats": stats(pts)}} for i, n, pos, pts in PLAYERS]
    monkeypatch.setattr(season, "fetch_league", lambda *a: league)
    monkeypatch.setattr(season.espn_nfl, "fetch_players", lambda *a, **k: players)
    monkeypatch.setattr(season, "_pro_schedule", lambda *a, **k: {})
    for source, name in ((season.nflverse, "fetch_usage"), (season.nflverse, "fetch_expected")):
        monkeypatch.setattr(source, name, lambda *a, **k: {})
    rows, _ = season.build(2026, "1", "", "", 1)
    return {r.name: r.raw["rosProj"] for r in rows}


@pytest.mark.parametrize(("week", "weeks_left"), [(15, 3), (16, 2), (17, 1)])
def test_value_counts_through_the_final(monkeypatch: pytest.MonkeyPatch, week: int, weeks_left: int) -> None:
    ros = _build(monkeypatch, week)
    assert ros["Star Back"] == 20 * weeks_left
    assert ros["Bench Back"] == 6 * weeks_left


def test_value_without_every_weekly_projection(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _build(monkeypatch, 16, drop_weeks=(17,))["Star Back"] == pytest.approx(40)


@pytest.mark.parametrize(("week", "final"), [(17, "HOME"), (18, "HOME"), (18, "UNDECIDED")])
def test_no_value_once_the_final_is_played(monkeypatch: pytest.MonkeyPatch, week: int, final: str) -> None:
    assert set(_build(monkeypatch, week, final).values()) == {0}


def _player(pid: str, week: float, weeks_left: int, team: int | None = None, pos: str = "RB") -> NflPlayer:
    p = NflPlayer.from_row(SimpleNamespace(
        ext_id=pid, name=pid, primary_pos=pos, team="ATL", proj_points=week, vbd=0,
        ecr_rank=None, ecr_tier=None,
        raw={"weekProj": week, "rosProj": week * weeks_left, "ownerTeamId": team,
             "ownerName": f"T{team}" if team else "", "pctStarted": 90, "slot": pos,
             "matchups": [{"week": 1, "opp": "NO", "home": True, "fdr": 3}]},
    ))
    return p


def _league(monkeypatch: pytest.MonkeyPatch, week: int, finished: bool = False) -> views.League:
    left = 0 if finished else max(0, 18 - week)
    mine = [_player("star", 20, left, 1), _player("solid", 13, left, 1), _player("third", 11, left, 1)]
    theirs = [_player("scrub", 6, left, 2), _player("starter", 14, left, 2), _player("same", 13.4, left, 2)]
    lg = views.League(
        players=[*mine, *theirs], my_team_id=1, my_roster=mine, week=week,
        slots={"RB": 3}, seeding_rule="H2H_RECORD", reg_weeks=15, playoff_weeks=[16, 17], playoff_teams=4,
        matchups=[SimpleNamespace(round=17, home_entry="1", away_entry="2", home_name="", away_name="",
                                  home_points=None, away_points=None, winner="HOME" if finished else None,
                                  finished=finished)],  # type: ignore[list-item]
        entries=[],
    )
    monkeypatch.setattr(views, "load", lambda _s: lg)
    return lg


@pytest.mark.parametrize("week", [8, 15, 16, 17])
def test_a_star_for_a_bench_player_is_a_bad_trade(monkeypatch: pytest.MonkeyPatch, week: int) -> None:
    _league(monkeypatch, week)
    ev = views.evaluate_trade(None, ["star"], ["scrub"])  # type: ignore[arg-type]
    assert "pass" in ev.verdict and "lose" in ev.verdict


@pytest.mark.parametrize("week", [8, 16, 17])
def test_the_same_trade_reads_the_same_all_season(monkeypatch: pytest.MonkeyPatch, week: int) -> None:
    _league(monkeypatch, week)
    good = views.evaluate_trade(None, ["third"], ["starter"])  # type: ignore[arg-type]
    even = views.evaluate_trade(None, ["solid"], ["same"])  # type: ignore[arg-type]
    assert good.verdict.startswith("Better for you")  # +3 a week, and the rival loses 3
    assert not even.verdict.startswith(("Better", "Clear", "Long-term", "You lose"))


def _set(lg: views.League, **slot: str) -> None:
    for p in lg.players:
        p.slot = slot.get(p.name, p.slot)


def test_home_finds_a_mistake_in_the_lineup_you_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """It used to compare the best lineup with itself."""
    lg = _league(monkeypatch, 8)
    lg.slots = {"RB": 2}

    def issues() -> int:
        return home._nfl(None, []).lineup_issues  # type: ignore[arg-type]

    _set(lg, star="RB", solid="RB", third="BE")
    assert issues() == 0
    _set(lg, star="BE", third="RB")
    assert issues() == 1  # 20 points on the bench
    _set(lg, star="RB", solid="BE", third="RB")
    assert issues() == 0  # 2 points: too close to call a mistake
    lg.my_roster[2].injury = "OUT"
    assert issues() == 1
    lg.my_roster[2].game_state = "post"
    assert issues() == 0  # he has played: too late to change


def test_a_lineup_keeps_whoever_has_played(monkeypatch: pytest.MonkeyPatch) -> None:
    lg = _league(monkeypatch, 8)
    lg.slots = {"RB": 2}
    _set(lg, star="BE", solid="BE", third="RB")
    star, solid, third = lg.my_roster
    third.game_state = "in"
    lineup = views.recommended(lg)
    assert [s.player.name for s in lineup.starters if s.player] == ["third", "star"] and lineup.bench == [solid]
    star.game_state = "post"  # on the bench, so his points are gone
    assert [s.player.name for s in views.recommended(lg).starters if s.player] == ["third", "solid"]


def test_every_page_has_the_same_win_chance(monkeypatch: pytest.MonkeyPatch) -> None:
    lg = _league(monkeypatch, 17)
    for mine, theirs, low, high in ((None, None, 51, 99), (3.0, 60.0, 1, 40), (90.0, 0.0, 95, 100)):
        lg.matchups[0].home_points, lg.matchups[0].away_points = mine, theirs
        chances = {home._nfl(None, []).win_pct, views.overview(None).win_pct,  # type: ignore[arg-type]
                   views.optimizer_page(None).win_pct}  # type: ignore[arg-type]
        assert len(chances) == 1 and low <= chances.pop() <= high


def test_season_over(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not _league(monkeypatch, 17).season_over
    assert _league(monkeypatch, 18).season_over
    assert _league(monkeypatch, 17, finished=True).season_over
    ev = views.evaluate_trade(None, ["star"], ["scrub"])  # type: ignore[arg-type]
    assert ev.verdict.startswith("The season is over")
    assert views.trade_lab(None, None).ideas == []  # type: ignore[arg-type]
    page = views.overview(None)  # type: ignore[arg-type]
    assert page.season_over and page.checklist == []
    alerts: list[Any] = []
    card = home._nfl(None, alerts)  # type: ignore[arg-type]
    assert card.season_over and card.top_claim is None and alerts == []


def test_a_trade_counts_only_what_it_adds_to_the_lineup(monkeypatch: pytest.MonkeyPatch) -> None:
    lg = _league(monkeypatch, 8)  # ten weeks left
    lg.slots = {"RB": 2}
    # a better third back still sits behind the same two starters, bar one point a week
    ev = views.evaluate_trade(None, ["third"], ["starter"])  # type: ignore[arg-type]
    assert (ev.me_week, ev.me_ros) == (1.0, 10) and ev.verdict.startswith("Marginal")
    # two for one: the weaker of the two never starts
    ev = views.evaluate_trade(None, ["star"], ["starter", "scrub"])  # type: ignore[arg-type]
    assert ev.me_ros == -60 and "pass" in ev.verdict and "drop 1" in ev.warnings[0]
    # the rival gives a starter and moves a bench back up
    assert views.evaluate_trade(None, ["third"], ["same"]).them_ros == -24  # type: ignore[arg-type]


def test_no_trades_after_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    assert season.parse_league({"settings": {"tradeSettings": {"deadlineDate": 1795024800000}}})[
        "trade_deadline"] == "2026-11-18T18:00:00+00:00"
    assert season.parse_league({})["trade_deadline"] == ""

    lg = _league(monkeypatch, 8)
    asked: list[int] = []
    monkeypatch.setattr(views.A, "nfl_trade_ideas", lambda *_: asked.append(1) or [])
    lg.trade_deadline = datetime.now(UTC) + timedelta(days=1)
    assert views.trade_lab(None, None).closed == "" and asked == [1]  # type: ignore[arg-type]
    lg.trade_deadline = datetime(2026, 11, 18, 18, tzinfo=UTC)
    page = views.trade_lab(None, None)  # type: ignore[arg-type]
    assert "deadline was November 18" in page.closed and asked == [1]
    assert "November 18" in views.evaluate_trade(None, ["star"], ["scrub"]).verdict  # type: ignore[arg-type]
    # nor in the playoffs of a league without a deadline
    lg.trade_deadline, lg.week = None, 16
    assert views.trade_lab(None, None).closed == "" and asked == [1]  # type: ignore[arg-type]
