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
    assert cli._sync_league("nba", argparse.Namespace()) is synced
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
    X.save(session, "fpl", 2026, _decide())
    X.save(session, "fpl", 2026, _decide(start="bc", a=1, b=4, c=3))  # a later sync knows better
    session.commit()
    row = session.get_one(M.AdviceLog, KEY)
    assert row.advice["start"] == ["b", "c"] and row.predicted_gain == 3

    # it has begun: only what you fielded can still be filled in
    X.save(session, "fpl", 2026, X.Decision(20, None, X.Lineup(["a", "b"])))
    X.save(session, "fpl", 2026, X.Decision(19, None, X.Lineup(["a", "b"])))  # never advised in time
    session.commit()
    session.refresh(row)
    assert row.advice["start"] == ["b", "c"] and row.choice["start"] == ["a", "b"] and row.predicted_gain == 2
    assert session.get(M.AdviceLog, (2026, "fpl", 19, "lineup")) is None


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


@pytest.mark.db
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
    doc = {"matchday": 7, "bestXI": who[:11], "bench": who[11:], "captains": {"safePick": {"playerId": 11}}}
    session.add(M.Document(key="ucl.optimizer", payload=doc))
    session.commit()

    assert X.record("ucl", NOW) == "advice: 1 saved, 0 settled"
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
    assert X.record("ucl", kickoff + timedelta(days=4)) == "advice: 0 saved, 1 settled"
    session.refresh(row)
    assert row.actual_gain == 4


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
