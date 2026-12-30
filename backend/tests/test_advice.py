"""The advice log: saved until the round begins, settled on real points, and
never able to fail a sync."""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.orm import Session

from fantasy import advice as X
from fantasy import cli
from fantasy.core import migrations
from fantasy.core import models as M

NOW = datetime(2027, 1, 10, 12, tzinfo=UTC)
KEY = (2026, "fpl", 20, "lineup")


def test_a_captain_counts_twice_and_a_blank_counts_nothing() -> None:
    points = {"a": 5.0, "b": 2.0}
    assert X.Lineup(["a", "b", "gone"], "a").points(points) == 12
    assert X._gain(X.Lineup(["a"]), X.Lineup(["b"]), points) == 3


def test_fpl_lineups_are_compared_with_their_automatic_subs() -> None:
    pos = {"g": "GKP", **{f"d{i}": "DEF" for i in range(4)}, **{f"m{i}": "MID" for i in range(4)},
           **{f"f{i}": "FWD" for i in range(3)}}
    safe = [*(p for p in pos if p != "m3")]  # eleven who are sure to play, and m3 on the bench
    risky = [p for p in pos if p != "f2"]
    points = dict.fromkeys(pos, 2.0) | {"m3": 1.9, "f2": 3.0}
    advice, choice = X.Lineup(risky, bench=["f2"], pos=pos), X.Lineup(safe, bench=["m3"], pos=pos)
    assert X._gain(advice, choice, points) == -1.1  # by the starters alone
    plays = dict.fromkeys(pos, 1.0) | {"m3": 0.5}
    assert X._gain(advice, choice, points, plays) == 0.4  # f2 comes on when m3 doesn't play
    assert X._gain(advice, choice, points | {"m3": 0}, plays | {"m3": 0}) == 0  # and he didn't
    old = X.Lineup.load({"start": safe, "captain": None})  # saved before the bench was
    assert X._gain(advice, old, points, plays) == -1.1 and "bench" not in old.json()
    assert X.Lineup.load(advice.json()).bench == ["f2"]


def test_a_season_is_named_after_the_year_it_starts() -> None:
    assert X.season_of(NOW) == 2026 and X.season_of(datetime(2026, 8, 1, tzinfo=UTC)) == 2026


@pytest.mark.parametrize("url", ["", "postgresql://nobody:hunter2@127.0.0.1:1/none"])
def test_no_database_is_one_line_in_the_log(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    from fantasy.core import database

    monkeypatch.setenv("DATABASE_URL", url)
    database.engine.cache_clear()
    database.session_factory.cache_clear()
    try:
        said = X.record("fpl")
    finally:
        database.engine.cache_clear()
        database.session_factory.cache_clear()
    assert said.startswith("advice not saved (") and "hunter2" not in said


@pytest.mark.parametrize("synced", [True, False])
def test_the_sync_result_never_depends_on_it(monkeypatch: pytest.MonkeyPatch, synced: bool,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    def broken(*_a: Any) -> list[X.Decision]:
        raise ValueError("a rival's name")

    monkeypatch.setitem(X.LEAGUES, "nba", broken)
    monkeypatch.setattr(cli, "_sync_nba", lambda _a: 0 if synced else 1)
    assert cli.sync_league("nba", argparse.Namespace()) is synced
    out = capsys.readouterr().out
    assert ("advice not saved" in out) is synced and "rival" not in out


# ---- on a real database ----------------------------------------------------------------------


@pytest.fixture
def session(migrated_db: str) -> Iterator[Session]:
    from fantasy.core.database import session_factory

    with session_factory()() as s:
        yield s


def _decide(rnd: int = 20, start: str = "ab", mine: str = "ac", **proj: float) -> X.Decision:
    return X.Decision(rnd, X.Lineup(list(start)), X.Lineup(list(mine)), proj or {"a": 5, "b": 4, "c": 1})


@pytest.mark.db
def test_advice_changes_until_the_round_begins_and_never_after(session: Session) -> None:
    X.save(session, "nfl", 2026, _decide())
    X.save(session, "nfl", 2026, _decide(start="bc", a=1, b=4, c=3))  # a later sync knows better
    session.commit()
    row = session.get_one(M.AdviceLog, (2026, "nfl", 20, "lineup"))
    assert row.advice["start"] == ["b", "c"] and row.predicted_gain == 3

    # it has begun: only what you fielded can still be filled in
    X.save(session, "nfl", 2026, X.Decision(20, None, X.Lineup(["a", "b"])))
    X.save(session, "nfl", 2026, X.Decision(19, None, X.Lineup(["a", "b"])))  # never advised in time
    session.commit()
    session.refresh(row)
    assert row.advice["start"] == ["b", "c"] and row.choice["start"] == ["a", "b"] and row.predicted_gain == 2
    assert session.get(M.AdviceLog, (2026, "nfl", 19, "lineup")) is None


@pytest.mark.db
def test_an_fpl_lineup_counts_as_you_set_it(session: Session) -> None:
    X.save(session, "fpl", 2026, X.Decision(20, X.Lineup(["a", "b"]), None, {"a": 5}, names={"a": "Ann"}))
    X.save(session, "fpl", 2026, X.Decision(20, None, X.Lineup(["a", "c"], bench=["b"]), names={"c": "Cy"}))
    X.save(session, "fpl", 2026, X.Decision(20, None, X.Lineup(["a", "b"], bench=["c"])))  # b came on for c
    row = session.get_one(M.AdviceLog, KEY)
    assert row.choice["start"] == ["a", "c"] and row.advice["names"] == {"a": "Ann", "c": "Cy"}


@pytest.mark.db
def test_moves_are_what_was_advised_before_your_first_one(session: Session) -> None:
    def saw(squad: str, out: str | None = "b", in_: str = "x") -> M.AdviceLog:
        X.save(session, "fpl", 2026, X.Moves(20, list(squad), None if out is None else list(out), list(in_),
                                             {"b": 1, "c": 2, "x": 4, "y": 3}, {"x": "Xi", "y": "Yo"}))
        return session.get_one(M.AdviceLog, (2026, "fpl", 20, "moves"))

    row = saw("abc")
    assert row.predicted_gain == 3 and row.advice["in"] == ["x"]
    assert saw("abc", out="c", in_="y").predicted_gain == 1  # nothing done yet: the newest advice counts
    # you bring in z for a: what's advised for that squad is about something else
    assert saw("bcz", out="b", in_="x").advice["in"] == ["y"]
    assert row.choice == {"out": ["a"], "in": ["z"]}
    assert saw("bdz", out=None).choice == {"out": ["a", "c"], "in": ["d", "z"]}  # and one more before the deadline
    X.save(session, "fpl", 2026, X.Moves(19, ["a"]))  # nothing was advised in time
    assert session.get(M.AdviceLog, (2026, "fpl", 19, "moves")) is None

    for pid, pts in {"a": 6, "c": 2, "d": 1, "y": 9, "z": 2}.items():
        session.add(M.ModelPrediction(sport="fpl", round=20, ext_id=pid, model="fpl_ep", predicted=1, actual=pts))
    session.flush()
    assert X.settle(session, "fpl", 2026, NOW) == 1
    assert row.actual_gain == (9 - 2) - (1 + 2 - 6 - 2) and row.advice["points"]["z"] == 2
    assert saw("abc").advice["in"] == ["y"]  # it's done


@pytest.mark.db
def test_no_move_is_a_choice_too(session: Session) -> None:
    X.save(session, "fpl", 2026, X.Moves(20, ["a", "b"], ["b"], ["x"], {"b": 1, "x": 3}))
    X.save(session, "fpl", 2026, X.Moves(20, ["b", "a"]))  # the deadline has passed
    assert session.get_one(M.AdviceLog, (2026, "fpl", 20, "moves")).choice == {"out": [], "in": []}


@pytest.mark.db
def test_a_round_is_settled_once_on_real_points(session: Session) -> None:
    X.save(session, "fpl", 2026, _decide())
    X.save(session, "nba", 2026, _decide())
    session.commit()
    assert X.settle(session, "fpl", 2026, NOW) == 0  # no points yet
    for pid, pts in {"a": 2, "b": 1, "c": 9}.items():
        session.add(M.ModelPrediction(sport="fpl", round=20, ext_id=pid, model="fpl_ep", predicted=1, actual=pts))
    session.commit()
    assert X.settle(session, "fpl", 2026, NOW) == 1 and X.settle(session, "nba", 2026, NOW) == 0
    session.commit()
    row = session.get_one(M.AdviceLog, KEY)
    assert row.actual_gain == -8 and row.predicted_gain == 3  # bad advice is kept as bad advice
    X.save(session, "fpl", 2026, _decide(start="ac"))
    session.commit()
    session.refresh(row)
    assert row.advice["start"] == ["a", "b"] and X.settle(session, "fpl", 2026, NOW) == 0

    # FPL never showed the lineup you had: nothing to compare, and nothing breaks
    X.save(session, "fpl", 2026, X.Decision(21, X.Lineup(["a"]), None, {"a": 5}))
    session.add(M.ModelPrediction(sport="fpl", round=21, ext_id="a", model="fpl_ep", predicted=1, actual=2))
    session.commit()
    assert X.settle(session, "fpl", 2026, NOW) == 0
    session.execute(text("update advice_log set choice = 'null'::jsonb where round = 21"))  # as it was once saved
    assert X.settle(session, "fpl", 2026, NOW) == 0


@pytest.mark.db
def test_an_fpl_gameweek_from_the_advice_to_the_minutes_played(session: Session) -> None:
    """MID4 is hurt: 3.8 points if he plays, half the time. FWD2 is good for 3."""
    who = [(f"{pos}{i}", pos) for pos, n in (("GKP", 2), ("DEF", 5), ("MID", 5), ("FWD", 3)) for i in range(n)]
    low = {"GKP1", "DEF4", "MID3"}
    for name, pos in who:
        pts = {"MID4": 1.9, "FWD2": 3.0}.get(name, 1.0 if name in low else 4.0)
        session.add(M.DraftPlayer(sport="fpl", ext_id=name, name=name, primary_pos=pos, proj_points=pts, raw={
            "owner": "7", "p_start": 0.5 if name == "MID4" else 1.0, "fit_start": 1.0,
            "gws": [{"gw": 20, "opp": "CHE (H)", "home": True, "fdr": 3, "xpts": pts}]}))
    session.add(M.Setting(key="draft.fpl.entry_id", value="7"))
    league = session.get_one(M.League, "fpl")
    league.current_round = 20
    session.commit()
    assert X.record("fpl", NOW) == "advice: 2 saved, 0 settled"  # the lineup, and to keep your squad
    row = session.get_one(M.AdviceLog, KEY)
    assert session.scalars(text("select choice is null from advice_log")).all() == [True, True]  # after the deadline
    assert "MID4" in row.advice["start"] and row.advice["bench"][0] == "FWD2" and row.advice["plays"]["MID4"] == 0.5

    # the deadline has passed: you started FWD2 and had MID4 on the bench
    mine = [n for n, _ in who if n not in {"MID4", *low}]
    order = [*mine, "GKP1", "MID4", "DEF4", "MID3"]
    session.add_all([M.LineupSlot(sport="fpl", ext_id=n, position=i, starter=n in mine, source="event/20")
                     for i, n in enumerate(order, start=1)])
    league.current_round = 21
    session.commit()
    X.record("fpl", NOW + timedelta(days=1))
    session.refresh(row)
    assert row.choice["bench"] == ["GKP1", "MID4", "DEF4", "MID3"] and row.predicted_gain == 0.4

    # MID4 plays and gets booked, which is nothing for him and nobody on for him
    for n, _ in who:
        session.add(M.ModelPrediction(sport="fpl", round=20, ext_id=n, model="fpl_ep", predicted=1,
                                      actual=0 if n == "MID4" else 2))
    session.add(M.Document(key="fpl.live", payload={
        "gw": 20, "state": "finished", "elements": {n: [0 if n == "MID4" else 2, 90, 1] for n, _ in who}}))
    session.commit()
    X.record("fpl", NOW + timedelta(days=5))
    session.refresh(row)
    assert row.settled_at is not None and row.actual_gain == -2
    moves = session.get_one(M.AdviceLog, (2026, "fpl", 20, "moves"))
    assert moves.choice == {"out": [], "in": []} and moves.actual_gain == 0


@pytest.mark.db
def test_a_line_up_after_the_suggested_transfers_isnt_compared_with_yours(session: Session) -> None:
    league = session.get_one(M.League, "ucl")
    league.current_round, league.deadline = 13, NOW + timedelta(days=2)
    session.add(M.Team(uefa_team_id=1, name="One"))
    session.flush()
    session.add_all([M.Player(uefa_player_id=i, name=f"P{i}", team_id=1, position="MID") for i in range(1, 16)])
    session.flush()
    session.add_all([M.MySquad(matchday=13, player_id=i, is_starter=i > 4, is_captain=i == 15) for i in range(1, 16)])
    doc = {"matchday": 13, "withTransfers": True, "bestXI": [{"playerId": i} for i in (99, *range(2, 12))],
           "transfers": [{"out": {"playerId": 1}, "in": {"playerId": 99, "xpts": 3.5}}]}
    session.add(M.Document(key="ucl.optimizer", payload=doc))
    session.commit()
    moves, = X.ucl(session, NOW)
    assert isinstance(moves, X.Moves) and (moves.out, moves.in_) == (["1"], ["99"])


def test_a_champions_league_matchday(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    kickoff = NOW + timedelta(days=2)
    league = session.get_one(M.League, "ucl")  # the migrations make the rows
    league.current_round, league.deadline = 7, kickoff
    session.add_all([M.Team(uefa_team_id=1, name="One"), M.Team(uefa_team_id=2, name="Two")])
    session.flush()
    session.add_all([M.Player(uefa_player_id=i, name=f"P{i}", display_name=f"P{i}", team_id=1, position="MID")
                     for i in range(1, 16)])
    session.add(M.Fixture(uefa_match_id=1, matchday=7, home_team_id=1, away_team_id=2,
                          kickoff=kickoff, status="upcoming"))
    session.flush()
    session.add_all([M.MySquad(matchday=7, player_id=i, is_starter=i > 4, is_captain=i == 15)
                     for i in range(1, 16)])
    who = [{"playerId": i, "xpts": i} for i in range(1, 16)]
    doc = {"matchday": 7, "bestXI": who[:11], "bench": who[11:],
           "transfers": [{"out": who[0], "in": {"playerId": 99, "name": "P99", "xpts": 3.5}}]}
    session.add(M.Document(key="ucl.optimizer", payload=doc))
    session.commit()

    monkeypatch.setattr(X, "_from_uefa", lambda _md: [])
    assert X.record("ucl", NOW) == "advice: 2 saved, 0 settled"
    row = session.get_one(M.AdviceLog, (2026, "ucl", 7, "lineup"))
    assert row.predicted_gain == (66 + 11) - (110 + 15)
    assert X.record("ucl", kickoff) == "advice: 0 saved, 0 settled"  # locked

    session.add_all([M.PlayerScore(player_id=i, matchday=7, points=1 if i < 5 else 0, final=True)
                     for i in range(1, 16)])
    session.get_one(M.Fixture, 1).status = "finished"
    session.commit()
    assert X.record("ucl", kickoff + timedelta(days=1)) == "advice: 0 saved, 0 settled"  # UEFA still corrects
    assert X.record("ucl", kickoff + timedelta(days=4)) == "advice: 0 saved, 0 settled"  # Two's never came in
    session.add(M.Player(uefa_player_id=99, name="P99", display_name="P99", team_id=2, position="MID"))
    session.flush()
    session.add(M.PlayerScore(player_id=99, matchday=7, points=2, final=True))
    session.commit()
    assert X.record("ucl", kickoff + timedelta(days=4)) == "advice: 0 saved, 2 settled"
    session.refresh(row)
    assert row.actual_gain == 4
    moves = session.get_one(M.AdviceLog, (2026, "ucl", 7, "moves"))
    assert moves.predicted_gain == 2.5 and moves.choice == {"out": [], "in": []} and moves.actual_gain == 2 - 1


@pytest.mark.db
def test_results_an_update_missed_come_from_uefas_own_list(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    session.add_all([M.Team(uefa_team_id=i, name=str(i)) for i in (1, 2)])
    session.flush()
    session.add_all([M.Player(uefa_player_id=i, name=f"P{i}", team_id=i, position="MID") for i in (1, 2)])
    session.add(M.Fixture(uefa_match_id=1, matchday=6, home_team_id=1, away_team_id=2,
                          kickoff=NOW - timedelta(days=9), status="finished"))
    session.flush()
    # "final" and nil for everyone at club 2: that's a result nobody fetched
    session.add_all([M.PlayerScore(player_id=i, matchday=6, points=4 if i == 1 else 0, final=True) for i in (1, 2)])
    session.flush()
    asked: list[int] = []

    def uefa(*rows: tuple[int, int, int]) -> None:
        monkeypatch.setattr(X, "_from_uefa", lambda md: [asked.append(md), *rows][1:])

    uefa((1, 1, 4), (2, 2, 0))  # UEFA doesn't have it either
    assert X._ucl_points(session, 6, NOW) is None
    uefa((1, 1, 5), (2, 2, 7))
    assert X._ucl_points(session, 6, NOW) == ({"1": 5.0, "2": 7.0}, None) and asked == [6, 6]
    session.execute(text("update player_scores set points = 3 where player_id = 2"))
    assert X._ucl_points(session, 6, NOW) == ({"1": 4.0, "2": 3.0}, None) and asked == [6, 6]  # all here


@pytest.mark.db
@pytest.mark.parametrize("sport", list(X.LEAGUES))
def test_an_empty_league_saves_nothing(migrated_db: str, sport: str) -> None:
    assert X.record(sport, NOW) == "advice: 0 saved, 0 settled"


@pytest.mark.db
def test_before_the_table_exists_a_sync_still_works(migrated_db: str) -> None:
    """The laptop can sync in the minute before the migration, or after it's undone."""
    with psycopg.connect(migrated_db, autocommit=True) as c:
        c.execute("update leagues set current_round = 20 where sport = 'fpl'")
        c.execute("insert into settings (key, value) values ('draft.fpl.entry_id', '1')")
        command.downgrade(migrations.config(), "0004_drop_legacy_settings")
        assert X.record("fpl", NOW).startswith("advice not saved (")
        assert c.execute("select current_round from leagues where sport = 'fpl'").fetchone() == (20,)


@pytest.mark.db
def test_the_migration_and_its_undo_touch_nothing_else(empty_db: str) -> None:
    command.upgrade(migrations.config(), "0004_drop_legacy_settings")

    def schema() -> list[Any]:
        with psycopg.connect(empty_db) as c:
            return c.execute("select table_name, column_name, data_type, is_nullable, column_default "
                             "from information_schema.columns where table_schema = 'public' "
                             "order by 1, 2").fetchall()

    with psycopg.connect(empty_db, autocommit=True) as c:
        c.execute("insert into settings (key, value) values ('ucl.league_id', '1')")
    before = schema()
    command.upgrade(migrations.config(), "0005_advice_log")
    assert {r[0] for r in schema()} - {r[0] for r in before} == {"advice_log"}
    assert [r for r in schema() if r[0] != "advice_log"] == before
    command.downgrade(migrations.config(), "0004_drop_legacy_settings")
    assert schema() == before
    command.upgrade(migrations.config(), "head")  # and it can go in again
    with psycopg.connect(empty_db) as c:
        assert c.execute("select value from settings").fetchall() == [("1",)]
