"""ESPN basketball: parsing, the calendar, projections and the lineup maths."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from fantasy.leagues.nba import analysis as A
from fantasy.leagues.nba import board
from fantasy.leagues.nba import league as L
from fantasy.leagues.nba.players import NbaPlayer


def player(pid: str, fppg: float, slots: list[str], team: int = 1, injury: str = "ACTIVE",
           pos: str = "", slot: str = "BE", proj_games: int = 70, droppable: bool = True,
           status: str = "FREEAGENT") -> NbaPlayer:
    return NbaPlayer(
        ext_id=pid, name=f"P{pid}", team=f"T{team}", pro_team_id=team, pos=pos or slots[0],
        positions=[s for s in slots if s in ("PG", "SG", "SF", "PF", "C")], slots=[*slots, "UT"],
        fppg=fppg, fppg_proj=fppg, proj_games=proj_games, fppg_now=0.0, gp_now=0,
        fppg_last=0.0, gp_last=0, fppg_l15=0.0, gp_l15=0, line={}, line_source="",
        injury=injury, pct_owned=0.0, pct_started=0.0, pct_change=0.0, status=status,
        owner_team_id=None, owner_name="", slot=slot, droppable=droppable, adp=0.0,
    )


def every_day(*teams: int, days: range = range(1, 8)) -> dict[int, dict[int, tuple[int, bool]]]:
    return {t: {d: (99, True) for d in days} for t in teams}


# ---- rules and calendar ------------------------------------------------------------------


def league_payload() -> dict:
    units = {str(mp): [mp] for mp in range(1, 20)}
    units.update({"20": [20, 21], "21": [22, 23]})
    return {
        "settings": {
            "name": "Test",
            "scoringSettings": {"scoringType": "H2H_POINTS", "scoringItems": [
                {"statId": 0, "points": 1}, {"statId": 11, "points": -2}]},
            "rosterSettings": {"lineupSlotCounts": {"0": 1, "5": 1, "11": 3, "12": 3, "13": 1},
                               "positionLimits": {"5": 4, "1": -1}},
            "scheduleSettings": {"matchupPeriodCount": 19, "matchupPeriods": units,
                                 "playoffTeamCount": 4, "playoffSeedingRule": "H2H_RECORD"},
            "acquisitionSettings": {"matchupAcquisitionLimit": -1},
            "tradeSettings": {"deadlineDate": 1803661200000},
        },
        "status": {"currentMatchupPeriod": 3, "firstScoringPeriod": 1, "finalScoringPeriod": 167},
    }


def test_parse_rules() -> None:
    r = L.parse_rules(league_payload())
    assert r.slots == {"PG": 1, "G": 1, "UT": 3} and (r.bench, r.ir) == (3, 1)
    assert r.position_limits == {"C": 4}
    assert r.scoring == {0: 1.0, 11: -2.0} and r.is_points
    assert r.reg_periods == 19 and r.playoff_periods == [20, 21]
    assert r.acquisition_limit is None  # -1 = unlimited
    assert r.trade_deadline and r.trade_deadline.startswith("2027-02-26")


def _season(*gaps: tuple[date, date]) -> dict[int, date]:
    """Game days from Tuesday 2026-10-20 to 2027-04-11, less the gaps."""
    opening = date(2026, 10, 20)
    days = {d: opening + timedelta(days=d - 1) for d in range(1, 175)}
    return {d: v for d, v in days.items() if not any(a <= v <= b for a, b in gaps)}


ALL_STAR = (date(2027, 2, 19), date(2027, 2, 24))
# longer, but only until the NBA schedules its Cup knockout games
CUP = (date(2026, 12, 4), date(2026, 12, 11))


def test_the_opening_week_ends_on_the_first_sunday() -> None:
    cal = L.build_calendar(L.parse_rules(league_payload()), _season(CUP, ALL_STAR))
    assert cal.periods[1] == (1, 6)  # Tue Oct 20 – Sun Oct 25
    assert cal.periods[2] == (7, 13) and cal.day_dates[7].weekday() == 0
    assert not cal.warnings
    assert cal.period_of(6) == 1 and cal.period_of(7) == 2 and cal.period_of(500) == 21
    assert cal.day_of(date(2026, 10, 1)) == 1  # preseason: opening night


def test_the_all_star_break_matchup_covers_two_weeks() -> None:
    """23 week units reach the final scoring day, Apr 4, only if the one
    holding the All-Star break covers two weeks, as ESPN schedules it."""
    cal = L.build_calendar(L.parse_rules(league_payload()), _season(CUP, ALL_STAR))
    first, last = cal.periods[18]
    assert (cal.day_dates[first], cal.day_dates[last]) == (date(2027, 2, 15), date(2027, 2, 28))
    assert cal.periods[17] == (112, 118)  # Feb 8–14
    assert cal.periods[20] == (140, 153) and cal.periods[21] == (154, 167)  # Mar 8–21, Mar 22–Apr 4


def test_a_calendar_that_does_not_add_up_is_flagged() -> None:
    cal = L.build_calendar(L.parse_rules(league_payload()), _season())  # no All-Star break
    assert cal.periods[1] == (1, 6) and cal.warnings


def test_pro_schedule_dates_are_eastern() -> None:
    """A 10:30pm Eastern tip is the next day in UTC; the scoring period is the
    Eastern date."""
    late = int(datetime(2026, 10, 22, 2, 30, tzinfo=UTC).timestamp() * 1000)
    sched = {"settings": {"proTeams": [
        {"id": 1, "abbrev": "aaa", "proGamesByScoringPeriod": {"2": [
            {"date": late, "homeProTeamId": 1, "awayProTeamId": 2, "scoringPeriodId": 2}]}},
        {"id": 0, "abbrev": "FA"},
    ]}}
    teams, dates = L.pro_teams(sched)
    assert set(teams) == {1} and teams[1].abbrev == "AAA"
    assert teams[1].games == {2: (2, True)} and dates[2] == date(2026, 10, 21)
    assert teams[1].tips == {2: late}  # the projection needs to know who has tipped off


# ---- projections -------------------------------------------------------------------------


def test_blend_hands_over_to_the_season_average() -> None:
    assert board.blend(40, 0, 0, 0, 0, 0, 0) == 40
    assert board.blend(40, 30, 60, 0, 0, 0, 0) == pytest.approx(38)  # 0.8 proj + 0.2 last
    at_prior = board.blend(40, 0, 0, 30, board.PRIOR_GAMES, 0, 0)
    assert at_prior == pytest.approx(35)  # equal weight at PRIOR_GAMES games
    assert board.blend(0, 0, 0, 25, 3, 0, 0) == 25  # no projection: the season so far


def test_split_recomputes_when_espn_leaves_the_average_out() -> None:
    stats = [{"id": "102027", "appliedAverage": None,
              "averageStats": {"0": 20.0, "11": 2.0, "42": 70.0}}]
    fppg, games, _ = board.split(stats, "102027", {0: 1.0, 11: -2.0})
    assert (fppg, games) == (16.0, 70)


def test_injury_tags_fade_with_the_days_ahead() -> None:
    dtd = player("1", 30, ["PG"], injury="DAY_TO_DAY")
    out = player("2", 30, ["PG"], injury="OUT")
    assert A.availability(dtd, 0) == pytest.approx(0.75)
    assert A.availability(dtd, 3) > 0.9
    assert A.availability(out, 0) == 0 and 0.3 < A.availability(out, 7) < A.availability(out, 14) < 1
    assert A.availability(player("3", 30, ["PG"]), 0) == 1


def test_nobody_is_certain_to_play_after_today() -> None:
    healthy, dtd = player("1", 30, ["PG"]), player("2", 30, ["PG"], injury="DAY_TO_DAY")
    assert A.play_chance(healthy, 0) == 1 and A.play_chance(healthy, 1) == A.play_chance(healthy, 6) == 0.9
    assert A.play_chance(dtd, 0) == pytest.approx(0.75)
    assert 0.75 < A.play_chance(dtd, 1) < A.play_chance(dtd, 6) < 0.9


# ---- the daily lineup --------------------------------------------------------------------


def test_best_lineup_reseats_to_fit_everyone() -> None:
    """A flexible player first takes PG; the PG-only player arriving next is
    seated by moving him to SG — the augmenting path."""
    flexible = player("1", 40, ["PG", "SG"])
    pg_only = player("2", 35, ["PG"])
    seats, benched = A.best_lineup([flexible, pg_only], A.game_value, ["PG", "SG"])
    assert {s.slot: s.player.ext_id for s in seats if s.player} == {"PG": "2", "SG": "1"}
    assert benched == []


def test_best_lineup_benches_the_lowest() -> None:
    ps = [player(str(i), 50 - i, ["C"]) for i in range(4)]
    seats, benched = A.best_lineup(ps, A.game_value, ["C", "UT"])
    assert sorted(s.player.ext_id for s in seats if s.player) == ["0", "1"]
    assert [p.ext_id for p in benched] == ["2", "3"]


def test_slot_list_follows_espn_order() -> None:
    assert A.slot_list({"UT": 3, "C": 1, "PG": 1, "G": 1}) == ["PG", "C", "G", "UT", "UT", "UT"]


def test_plan_days_skips_ir_and_off_days() -> None:
    games = {1: {1: (9, True), 3: (9, False)}, 2: {2: (9, True)}}
    a = player("1", 30, ["PG"], team=1)
    b = player("2", 20, ["PG"], team=2)
    hurt = player("3", 60, ["PG"], team=1, slot="IR")
    plan = A.plan_days([a, b, hurt], [1, 2, 3], games, ["PG"])
    assert [d.points for d in plan.days] == [30, 18, 27] and plan.total == 75
    assert plan.games == 3 and plan.lost == 0


def test_tonights_tipped_games_are_not_counted_twice() -> None:
    """ESPN's live matchup total already holds tonight's games once they tip
    off, so the projection of what's still to come leaves them out."""
    from fantasy.core import models as M
    from fantasy.leagues.nba import views as V

    tip = datetime(2026, 10, 21, 23, 30, tzinfo=UTC)  # 7:30pm Eastern on day 2
    mine = player("1", 40, ["PG"], team=1, slot="PG")
    theirs = player("2", 40, ["PG"], team=2, slot="PG")
    mine.owner_team_id, theirs.owner_team_id = 1, 2
    lg = V.League(
        name="", players=[mine, theirs], my_team_id=1, entries=[],
        matchups=[M.Matchup(sport="nba", round=1, home_entry="1", away_entry="2",
                            home_points=40.0, away_points=0.0, finished=False)],
        slot_counts={"PG": 1}, ir_slots=0, limits={}, periods={1: (1, 3)},
        day_dates={d: date(2026, 10, 19 + d) for d in (1, 2, 3)},
        games=every_day(1, 2, days=range(2, 4)), abbrev={}, pro_names={},
        team_names={2: "Rival"}, today=2, pinned=False, reg_periods=1, playoff_periods=[],
        playoff_teams=4, acquisitions={}, trade_deadline=None, warnings=[],
        # mine tipped at 7:30 and his 40 are in the total; theirs plays at 10:30
        tips={1: {2: int(tip.timestamp() * 1000)},
              2: {2: int((tip + timedelta(hours=3)).timestamp() * 1000)}},
    )
    score = V._score(lg, 1, now=tip + timedelta(hours=2))
    assert score is not None
    assert (score.my_remaining, score.my_proj) == (36, 76)  # tomorrow's game only
    assert (score.opp_remaining, score.opp_proj) == (76, 76)  # tonight's and tomorrow's


def test_tonights_advice_works_around_players_already_locked() -> None:
    """ESPN locks a slot at tip-off: a benched star whose game has started can't
    be started any more, and a starter whose game has started can't be moved."""
    from fantasy.leagues.nba import views as V

    tip = datetime(2026, 10, 21, 23, 30, tzinfo=UTC)
    star = player("1", 40, ["PG"], team=1, slot="BE")    # game under way, still benched
    locked = player("2", 20, ["PG"], team=4, slot="PG")  # game under way, in PG
    idle = player("3", 25, ["PG"], team=3, slot="UT")    # no game tonight
    late = player("4", 30, ["PG"], team=2, slot="BE")    # tips off at 10:30
    for p in (star, locked, idle, late):
        p.owner_team_id = 1
    lg = V.League(
        name="", players=[star, locked, idle, late], my_team_id=1, entries=[], matchups=[],
        slot_counts={"PG": 1, "UT": 1}, ir_slots=0, limits={}, periods={1: (1, 3)},
        day_dates={d: date(2026, 10, 19 + d) for d in (1, 2, 3)},
        games={1: {2: (9, True)}, 2: {2: (8, True)}, 4: {2: (7, False)}}, abbrev={}, pro_names={},
        team_names={}, today=2, pinned=False, reg_periods=1, playoff_periods=[], playoff_teams=4,
        acquisitions={}, trade_deadline=None, warnings=[],
        tips={1: {2: int(tip.timestamp() * 1000)}, 4: {2: int(tip.timestamp() * 1000)},
              2: {2: int((tip + timedelta(hours=3)).timestamp() * 1000)}},
    )
    start, bench = V._today_moves(lg, lg.my_roster, now=tip + timedelta(hours=1))
    assert [p.ext_id for p in start] == ["4"] and [p.ext_id for p in bench] == ["3"]
    # before any tip-off the star is the one to start
    start, _ = V._today_moves(lg, lg.my_roster, now=tip - timedelta(hours=1))
    assert [p.ext_id for p in start] == ["1", "4"]


def test_only_the_player_who_makes_room_is_benched() -> None:
    """Most starters have no game on a quiet night. One of them makes room, in a
    slot the new starter can fill; the others can stay where they are."""
    from fantasy.leagues.nba import views as V

    centre = player("1", 30, ["C"], team=1, slot="BE")  # the only one with a game
    guard, forward = player("2", 20, ["PG"], team=2, slot="PG"), player("3", 18, ["PF"], team=2, slot="F")
    anyone = player("4", 25, ["SF"], team=2, slot="UT")
    roster = [centre, guard, forward, anyone]
    for p in roster:
        p.owner_team_id = 1

    def moves(**slots: int) -> tuple[list[str], list[str]]:
        lg = V.League(
            name="", players=roster, my_team_id=1, entries=[], matchups=[], slot_counts=slots, ir_slots=0,
            limits={}, periods={1: (1, 3)}, day_dates={d: date(2026, 10, 19 + d) for d in (1, 2, 3)},
            games={1: {2: (9, True)}}, abbrev={}, pro_names={}, team_names={}, today=2, pinned=False,
            reg_periods=1, playoff_periods=[], playoff_teams=4, acquisitions={}, trade_deadline=None, warnings=[],
        )
        start, bench = V._today_moves(lg, lg.my_roster)
        return [p.ext_id for p in start], [p.ext_id for p in bench]

    assert moves(PG=1, F=1, UT=1) == (["1"], ["4"])  # a centre fits UT, not PG or F
    assert moves(PG=1, F=1, UT=2) == (["1"], [])  # a UT slot is open


def test_pickups_leave_out_games_already_under_way(monkeypatch: pytest.MonkeyPatch) -> None:
    """A free agent whose game has tipped off can't score for you tonight, and
    one who plays later needs a slot that no locked starter is holding."""
    from fantasy.leagues.nba import views as V

    now = datetime(2026, 10, 22, 0, 30, tzinfo=UTC)
    began = int((now - timedelta(hours=1)).timestamp() * 1000)
    later = int((now + timedelta(hours=2)).timestamp() * 1000)
    starter = player("1", 40, ["PG"], team=1, slot="PG")  # playing now, holds PG
    weak = player("2", 5, ["SG"], team=9, slot="BE")  # no games
    for p in (starter, weak):
        p.owner_team_id, p.status = 1, "ONTEAM"
    started = player("8", 30, ["SG"], team=2)  # tipped off; plays tomorrow too
    late = player("9", 25, ["PG"], team=3)  # tips later, a point guard only
    late.slots = ["PG"]

    def league(today_slots: dict[str, int]) -> V.League:
        return V.League(
            name="", players=[starter, weak, started, late], my_team_id=1, entries=[], matchups=[],
            slot_counts=today_slots, ir_slots=0, limits={}, periods={1: (1, 3)},
            day_dates={d: date(2026, 10, 19 + d) for d in (1, 2, 3)},
            games={1: {2: (9, True)}, 2: {2: (8, True), 3: (8, True)}, 3: {2: (7, False)}},
            abbrev={}, pro_names={}, team_names={}, today=2, pinned=False, reg_periods=1,
            playoff_periods=[], playoff_teams=4, acquisitions={}, trade_deadline=None, warnings=[],
            tips={1: {2: began}, 2: {2: began}, 3: {2: later}},
        )

    class Clock(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
            return now

    monkeypatch.setattr(V, "datetime", Clock)
    lg = league({"PG": 1, "SG": 1})
    got = {s.add.ext_id: (round(s.gain), s.games) for s in lg.streams()}
    assert got == {"8": (27, 1)}  # tomorrow only; the late guard has no slot
    assert V.out(started, lg).games_left == 1 and V.out(started, lg).week_points == 27
    got = {s.add.ext_id: round(s.gain) for s in league({"PG": 2, "SG": 1}).streams()}
    assert got["9"] == 25  # with a second PG slot he can still play tonight


def test_win_prob() -> None:
    plan = A.plan_days([player("1", 30, ["PG"])], [1, 2], every_day(1), ["PG"])
    assert A.win_prob(0, plan, 0, plan) == 50
    assert 70 < A.win_prob(40, plan, 0, plan) < A.win_prob(60, plan, 0, plan) < 99
    empty = A.WeekPlan([])
    assert A.win_prob(10, empty, 5, empty) == 100


# ---- streaming, trades, the playoff race ---------------------------------------------------


def test_streams_fill_empty_days_and_respect_position_limits() -> None:
    games = {1: {1: (9, True)}, 2: {d: (9, True) for d in range(1, 8)}, 3: {d: (9, True) for d in range(1, 8)}}
    roster = [player("1", 30, ["PG"], team=1, slot="PG"), player("2", 10, ["C"], team=1, pos="C")]
    fa = [player("9", 20, ["SG"], team=2), player("8", 25, ["C"], team=3, pos="C")]
    days = list(range(1, 8))
    out = A.streams(roster, fa, days, games, ["PG", "SG", "C"],
                    lambda p: A.ros_value(p, days, games), limits={"C": 1})
    assert out and out[0].add.ext_id in ("8", "9") and out[0].drop.ext_id == "2"
    assert out[0].gain > 100 and out[0].games == 7
    capped = A.streams(roster, [fa[1]], days, games, ["PG", "SG", "C"],
                       lambda p: 0.0, limits={"C": 0})
    assert capped == []  # can't take a centre past the limit


def week(*days: int) -> dict[int, tuple[int, bool]]:
    return {d: (99, True) for d in days}


def test_a_pickup_plan_uses_one_spot_twice() -> None:
    games = {1: week(1, 3, 5, 7), 2: week(1, 3), 3: week(4, 6), 4: week(2)}
    roster = [player("1", 30, ["PG"], team=1), player("2", 10, ["SG"], team=4)]
    early, late = player("8", 20, ["SG"], team=2), player("9", 22, ["SG"], team=3)
    days = list(range(1, 8))

    def plan(n: int, **kw: Any) -> tuple[list[tuple[int, str, str]], float]:
        picks, after = A.pickup_plan(roster, [early, late], days, games, ["PG", "SG"], lambda p: 0.0, n, **kw)
        return [(p.day, p.add.ext_id, p.drop.ext_id) for p in picks], after.total

    before = A.plan_days(roster, days, games, ["PG", "SG"]).total
    picks, points = plan(7)
    # player 2's only game is on day 2: both free agents play in his spot, one after the other
    assert picks[-1][1:] == ("9", "8") and picks[0][1:] == ("8", "2") and picks[-1][0] == 4
    assert points > before + 60
    one, less = plan(1)
    assert len(one) == 1 and before < less < points
    assert plan(0) == ([], before)
    # his game has begun: he can't be dropped until tomorrow
    assert all(day > 1 for day, _, drop in plan(7, locked={"2"})[0] if drop == "2")


def test_a_pickup_plan_keeps_players_worth_more_later() -> None:
    games = {1: week(1), 2: week(1, 3, 5, 7)}
    days = list(range(1, 8))
    roster, free = [player("1", 30, ["PG"], team=1)], [player("9", 20, ["PG"], team=2)]
    later = {"1": 920.0, "9": 850.0}

    def moves(worth: dict[str, float]) -> int:
        return len(A.pickup_plan(roster, free, days, games, ["PG"], lambda p: worth[p.ext_id], 7)[0])

    assert moves(later) == 0  # 60 points better this week, 70 worse after it
    assert moves({**later, "1": 860.0}) == 1
    full = [*roster, player("2", 5, ["C"], pos="C")]
    big = [player("8", 40, ["C"], team=2, pos="C")]
    assert A.pickup_plan(full, big, days, games, ["PG", "C"], lambda p: 0.0, 7, {"C": 0})[0] == []


def test_trade_moves_and_verdict() -> None:
    games = every_day(1, 2, days=range(1, 100))
    mine = [player(str(i), 30 - i, ["PG"], team=1) for i in range(5)]
    star = player("50", 45, ["PG"], team=2)
    days = list(range(1, 100))
    ev = A.evaluate_trade(mine, mine[3:], [star], [player("90", 18, ["SG"], team=2)],
                          [1, 2], days, [], games, ["PG", "UT"])
    assert ev.roster_moves == ["add P90 with the open spot"]
    assert ev.my_ros > 0
    assert "propose" in ev.verdict or "counter" in ev.verdict


def test_a_trade_counts_only_the_games_your_lineup_starts() -> None:
    """A second centre behind a better one, with no other slot to fill, adds
    nothing, however good his season; the guard you'd give up is missed."""
    games = every_day(1, 2, days=range(1, 71))
    days = list(range(1, 71))
    centre, guard = player("1", 50, ["C"], pos="C"), player("2", 20, ["PG"])
    bench = player("3", 5, ["PG"])
    second = player("9", 45, ["C"], team=2, pos="C")
    for p in (centre, guard, bench, second):
        p.slots = [p.pos]
    mine = [centre, guard, bench]
    ev = A.evaluate_trade(mine, [guard], [second], [], [1], days, [], games, ["C", "PG"])
    assert ev.my_ros < 0 and "pass" in ev.verdict  # his total alone would say +1,500
    assert A.trade_ideas([*mine, player("4", 60, ["C"])], {2: [second]}, days, games, ["C", "PG"]) == []


def test_trade_ideas_go_by_what_the_other_manager_sees() -> None:
    """Ten games in, he looks at this season's averages. Someone you hope to get
    cheaply after a slow start still counts at his preseason number."""
    games, days = every_day(1, 2, days=range(1, 71)), list(range(1, 71))
    slumping, theirs = player("1", 24, ["PG"]), player("9", 32, ["PG"], team=2)
    slumping.fppg_proj, theirs.fppg_proj = 32, 30
    mine = [player("7", 50, ["C"], pos="C"), player("8", 45, ["C"], pos="C"), slumping]

    def ideas(played: int) -> list[tuple[str, str]]:
        for p, now in ((slumping, 24.0), (theirs, 33.0)):
            p.gp_now, p.fppg_now = played, now
        return [(i.give.ext_id, i.get.ext_id) for i in A.trade_ideas(mine, {2: [theirs]}, days, games, ["PG", "C"])]

    assert ideas(3) == [("1", "9")]  # too early to tell: preseason numbers, 32 for 30
    assert ideas(30) == []  # nobody gives 33 a game for 24
    theirs.fppg_now, theirs.fppg_proj = 24.0, 38.0
    assert A.their_value(theirs, days, games) == 24 * 70
    assert A.their_value(theirs, days, games, asked=True) == 38 * 70


def test_an_uneven_trade_drops_and_adds_by_lineup() -> None:
    games = every_day(1, 2, days=range(1, 71))
    days = list(range(1, 71))
    star, guard, spare = player("1", 40, ["C"], pos="C"), player("2", 12, ["PG"]), player("3", 15, ["C"], pos="C")
    a, b = player("8", 30, ["SG"], team=2), player("9", 28, ["SF"], team=2)
    hurt = player("4", 1, ["C"], pos="C", slot="IR", injury="OUT")
    for p in (star, guard, spare, a, b, hurt):
        p.slots = [p.pos]
    slots = ["C", "PG", "SG", "SF"]
    two = A.evaluate_trade([star, guard, spare, hurt], [star], [a, b], [], [1], days, [], games, slots)
    # the only point guard is worth less a game than the spare centre, but
    # with the star gone both start, so the lesser of the two goes; never IR
    assert two.roster_moves == ["drop P2 to make room"]
    one = A.evaluate_trade([star, a, b], [a, b], [guard], [player("7", 14, ["SG"]), player("6", 20, ["C"], pos="C")],
                           [1], days, [], games, ["C", "PG", "SG"])
    assert one.roster_moves == ["add P7 with the open spot"]  # the better centre would sit


def test_sim_playoffs_shares_add_up() -> None:
    standings = [A.Standing(t, 0, 0, 0, 0.0) for t in range(1, 7)]
    remaining = [(1, 1, 2), (1, 3, 4), (1, 5, 6), (2, 1, 3), (2, 2, 5), (2, 4, 6)]
    strength = {(t, mp): (1000.0 + 50 * t, 90.0**2) for t in range(1, 7) for mp in (1, 2)}
    odds = A.sim_playoffs(standings, remaining, strength, playoff_teams=4, strength_sd=0.05, sims=2000)
    assert sum(o.playoff_pct for o in odds) == pytest.approx(400, abs=1)
    assert sum(o.top_seed_pct for o in odds) == pytest.approx(100, abs=1)
    by = {o.team_id: o for o in odds}
    assert by[6].playoff_pct > by[1].playoff_pct  # the stronger team, more often


def test_pickup_cap_scales_with_game_days() -> None:
    """A per-game-day limit gives seven pickups in an ordinary week, more in the
    long opening matchup, fewer around the All-Star break; a per-matchup limit
    is flat."""
    assert A.pickup_cap(1, True, 7) == 7
    assert A.pickup_cap(1, True, 13) == 13
    assert A.pickup_cap(1, True, 4) == 4
    assert A.pickup_cap(7, False, 4) == 7
    assert A.pickup_cap(None, True, 7) is None
