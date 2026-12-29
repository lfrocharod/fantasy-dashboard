"""When a season is over, what still runs, and how the next one begins."""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from fantasy import cli, daily, home, scheduled, season
from fantasy.core import models as M
from fantasy.core import notify
from fantasy.core.database import session_factory
from fantasy.core.db import DB
from fantasy.core.store import get_document, get_setting, set_setting

pytestmark = pytest.mark.db


def at(year: int, month: int, day: int) -> datetime:
    return datetime(year, month, day, 18, tzinfo=UTC)


@pytest.fixture
def db(migrated_db: str) -> Iterator[Session]:
    with session_factory()() as session:
        yield session


def espn(db: Session, sport: str, last: int, *winners: str | None, rounds_before: int = 1) -> None:
    """The last playoff round, one matchup per winner (None: undecided)."""
    if not db.query(M.Matchup).filter_by(sport=sport).count():
        db.merge(M.League(sport=sport, current_round=last, playoff_rounds=[last - 1, last]))
    db.query(M.Matchup).filter_by(sport=sport, round=last - 1).delete()
    for i in range(rounds_before):
        db.add(M.Matchup(sport=sport, round=last - 1, home_entry=str(2 * i + 1), away_entry=str(2 * i + 2),
                         winner="HOME", finished=True))
        db.flush()
    db.query(M.Matchup).filter_by(sport=sport, round=last).delete()
    for i, w in enumerate(winners):
        db.add(M.Matchup(sport=sport, round=last, home_entry=str(2 * i + 1), away_entry=str(2 * i + 2),
                         home_points=100, away_points=90.5, winner=w, finished=w is not None))
    db.commit()


def ucl(db: Session, **rounds: list[str]) -> None:
    if db.get(M.Team, 1) is None:
        db.add_all([M.Team(uefa_team_id=1, name="A"), M.Team(uefa_team_id=2, name="B")])
        db.flush()
    db.query(M.Fixture).delete()
    for md, statuses in rounds.items():
        for i, status in enumerate(statuses):
            db.add(M.Fixture(uefa_match_id=int(md[2:]) * 100 + i, matchday=int(md[2:]), home_team_id=1,
                             away_team_id=2, status=status))
    db.commit()


def fpl(db: Session, gw: int, state: str) -> None:
    db.merge(M.Document(key="fpl.live", payload={"gw": gw, "state": state}))
    db.commit()


def test_the_last_round_has_to_be_there_and_decided(db: Session) -> None:
    jan = at(2027, 1, 5)
    espn(db, "nfl", 17)  # week 16 is over, and ESPN hasn't filled in the final yet
    assert season.refresh(db, jan)["nfl"] == "active"
    espn(db, "nfl", 17, "HOME", rounds_before=2)  # half of it is missing
    assert season.refresh(db, jan)["nfl"] == "active"
    espn(db, "nfl", 17, "HOME", None)  # the last match is postponed
    assert season.refresh(db, jan)["nfl"] == "active"
    assert season.refresh(db, jan + timedelta(days=40))["nfl"] == "active"
    espn(db, "nfl", 17, "HOME", "TIE")  # a tie is a result
    assert season.refresh(db, jan)["nfl"] == "wrapup"


def test_a_result_too_early_in_the_year_is_no_end(db: Session) -> None:
    espn(db, "nfl", 17, "HOME")
    assert season.refresh(db, at(2026, 12, 28))["nfl"] == "active"


def test_a_week_of_corrections_then_it_rests(db: Session) -> None:
    espn(db, "nfl", 17, "HOME")
    assert season.refresh(db, at(2027, 1, 5))["nfl"] == "wrapup"
    espn(db, "nfl", 17, None)
    assert season.refresh(db, at(2027, 1, 6))["nfl"] == "active"  # taken back
    espn(db, "nfl", 17, "AWAY")
    season.refresh(db, at(2027, 1, 7))
    assert season.phases(db, at(2027, 1, 13))["nfl"] == "wrapup"
    assert season.phases(db, at(2027, 1, 14))["nfl"] == "paused"


def test_an_emptied_source_wakes_nothing(all_over: Session) -> None:
    db = all_over
    for day in (at(2027, 6, 8), at(2027, 7, 20), at(2027, 8, 20)):  # still in the first week, then in summer
        db.query(M.Matchup).delete()
        db.query(M.Fixture).delete()
        fpl(db, 1, "live")
        assert "active" not in season.refresh(db, day).values()
    ucl(db, md1=["upcoming"] * 18)
    espn(db, "nfl", 17, None)
    assert set(season.refresh(db, at(2027, 9, 1)).values()) == {"paused"}


def test_paused_and_resumed_by_hand(db: Session) -> None:
    now = at(2026, 12, 28)
    season.refresh(db, now)
    season.pause(db, "nba", now)
    assert season.phases(db, now)["nba"] == "paused" and season.by_hand(db) == {"nba"}
    season.pause(db, "ucl", now)
    with pytest.raises(ValueError, match="by hand"):  # half a season would be put away
        season.start(db, "ucl", now=now)
    db.rollback()
    assert season.refresh(db, at(2027, 1, 20))["nba"] == "paused"  # it stays so
    season.resume(db, "nba", now)
    season.resume(db, "ucl", now)
    assert season.refresh(db, now)["nba"] == "active" and season.by_hand(db) == set()

    espn(db, "nfl", 17, "HOME")  # the app was wrong, for whatever reason
    season.refresh(db, at(2027, 1, 5))
    assert season.phases(db, at(2027, 1, 13))["nfl"] == "paused"
    season.resume(db, "nfl", at(2027, 1, 13))
    assert season.refresh(db, at(2027, 1, 14))["nfl"] == "active"  # and doesn't argue with you
    assert season.refresh(db, at(2027, 1, 20))["nfl"] == "wrapup"  # for a week


def test_the_champions_league_ends_with_its_final(db: Session) -> None:
    june = at(2027, 6, 6)
    ucl(db, md7=["finished"] * 18, md8=["finished"] * 18)  # the knockout rounds aren't there yet
    assert season.refresh(db, june)["ucl"] == "active"
    ucl(db, md15=["finished"] * 2, md16=["finished"] * 2)
    assert season.refresh(db, june)["ucl"] == "active"
    ucl(db, md16=["finished"])  # one match of a matchday that isn't the final
    assert season.refresh(db, june)["ucl"] == "active"
    ucl(db, md16=["finished"] * 2, md17=["upcoming"])
    assert season.refresh(db, june)["ucl"] == "active"
    ucl(db, md16=["finished"] * 2, md17=["finished"])
    assert season.refresh(db, june)["ucl"] == "wrapup"


def test_fpl_ends_when_gameweek_38_is_final(db: Session) -> None:
    fpl(db, 37, "finished")
    assert season.refresh(db, at(2027, 5, 31))["fpl"] == "active"
    fpl(db, 38, "live")
    assert season.refresh(db, at(2027, 5, 31))["fpl"] == "active"
    fpl(db, 38, "finished")
    assert season.refresh(db, at(2027, 5, 31))["fpl"] == "wrapup"


@pytest.fixture
def all_over(db: Session) -> Session:
    espn(db, "nfl", 17, "HOME")
    espn(db, "nba", 21, "TIE")
    fpl(db, 38, "finished")
    ucl(db, md17=["finished"])
    season.refresh(db, at(2027, 6, 6))
    return db


def test_all_four_rest_and_the_check_in_goes_on(all_over: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("VERCEL_SYNC", "1"), ("VERCEL_ENV", "production"), ("HEALTHCHECK_URL", "https://c.example/x"),
                        ("NTFY_TOPIC", "t")):
        monkeypatch.setenv(name, value)
    asked: list[str] = []
    monkeypatch.setattr(httpx, "get", lambda url, **_: asked.append(url) or httpx.Response(
        200, request=httpx.Request("GET", url)))
    ran: list[str] = []
    monkeypatch.setattr(cli, "sync_league", lambda lg, _args: ran.append(lg) or True)
    monkeypatch.setattr(season, "next_seasons", lambda: "")
    monkeypatch.setattr(season, "current", lambda: season.phases(all_over, at(2027, 6, 20)))
    assert scheduled.run() == "synced" and ran == [] and asked == ["https://c.example/x"]

    monkeypatch.setenv("FANTASY_LEAGUES", "ucl,nfl")  # the home machine
    monkeypatch.setattr(cli, "_overdue", lambda leagues, _late: ran.extend(leagues) or 0)
    monkeypatch.setattr(cli, "_predict_fpl", lambda: ran.append("model") or 0)
    assert cli.main(["sync", "all"]) == 0 and ran == []

    monkeypatch.setitem(daily.LEAGUES, "fpl", lambda *_: 1 / 0)
    assert daily.send(["fpl"], at(2027, 6, 20)) == "daily message: nothing to do"

    fresh = home._freshness(all_over, alerts := [], dict.fromkeys(("UCL", "FPL", "NFL", "NBA"), True))
    assert alerts == [] and not any(f.stale for f in fresh)


def test_the_wrap_up_updates_once_a_day(all_over: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    ages: list[float] = []
    monkeypatch.setenv("VERCEL_SYNC", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setattr(cli, "sync_league", lambda _lg, args: ages.append(args.min_age) or True)
    monkeypatch.setattr(season, "current", lambda: dict.fromkeys(season.LEAGUES, "wrapup"))
    scheduled.run()
    assert ages == [23.0] * 3
    for hours, wanted in ((3.0, False), (24.0, True), (None, True)):
        monkeypatch.setattr(season, "age", lambda _lg, h=hours: h)
        assert cli._season_wants("ucl", "wrapup") is wanted


def test_it_asks_once_a_week_and_tells_once(all_over: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, int]] = []
    told: list[str] = []
    answers: dict[str, Any] = dict.fromkeys(season.LEAGUES, False)

    def ask(_s: Session, lg: str, year: int, _over: object) -> bool:
        asked.append((lg, year))
        if isinstance(answers[lg], Exception):
            raise answers[lg]
        return answers[lg]

    monkeypatch.setattr(season, "OPEN", dict.fromkeys(season.LEAGUES, ask))
    monkeypatch.setenv("NTFY_TOPIC", "t")
    monkeypatch.setattr(notify, "notify", lambda title, *_a, **_k: told.append(title) or True)
    assert season.look_ahead(all_over, at(2027, 6, 8)) == "next seasons: nothing to ask"  # still the wrap-up
    season.look_ahead(all_over, at(2027, 7, 1))
    season.look_ahead(all_over, at(2027, 7, 7))
    assert sorted(asked) == [("fpl", 2027), ("nba", 2027), ("nfl", 2027), ("ucl", 2027)] and told == []
    answers["fpl"], answers["nba"] = True, httpx.ConnectError("league/424242")
    said = season.look_ahead(all_over, at(2027, 7, 8))
    assert "fpl open" in said and "nba no answer (ConnectError)" in said and "424242" not in said
    season.look_ahead(all_over, at(2027, 7, 15))
    assert told == ["Fantasy: the new FPL season is open"] and asked.count(("fpl", 2027)) == 2
    phases = season.phases(all_over, at(2027, 7, 15))
    assert phases == {"ucl": "paused", "fpl": "next", "nfl": "paused", "nba": "paused"}  # not renewed: it waits


def test_a_new_season_starts_clean_and_keeps_the_old_one(all_over: Session, migrated_db: str) -> None:
    db, now = all_over, at(2027, 9, 1)
    for sport in ("nfl", "fpl"):
        db.add(M.ModelPrediction(sport=sport, round=1, ext_id="7", model="shown", predicted=5, actual=6))
        db.add(M.DraftPlayer(sport=sport, ext_id="7", name="Last Year"))
    set_setting(db, "draft.nfl.league_id", "12")
    set_setting(db, "draft.nfl.year", "2026")
    db.commit()
    with pytest.raises(ValueError, match="hasn't opened"):
        season.start(db, "nfl", now=now)
    db.rollback()
    doc = get_document(db, season.KEY)
    db.merge(M.Document(key=season.KEY, payload={**doc, "nfl": {**doc["nfl"], "next": "2027-08-20"}}))
    db.commit()

    assert season.start(db, "nfl", now=now) == 2027
    count = lambda model: db.scalar(select(func.count()).select_from(model).where(model.sport == "nfl"))  # noqa: E731
    assert [count(m) for m in (M.DraftPlayer, M.ModelPrediction, M.Matchup, M.League)] == [0, 0, 0, 0]
    raw = DB(migrated_db)  # it has no data yet, and the next sync must not take it for a league nobody uses
    try:
        args = argparse.Namespace(min_age=0.5)
        assert not cli._filled_in(raw, "nfl", args, held=True) and cli._filled_in(raw, "nba", args, held=True)
    finally:
        raw.close()
    assert get_setting(db, "draft.nfl.year") == "2027" and get_setting(db, "draft.nfl.league_id") == "12"
    kept = get_document(db, "archive.nfl.2026.model_predictions")
    assert [(r["ext_id"], r["actual"]) for r in kept] == [("7", 6)]
    assert db.scalar(select(func.count()).select_from(M.DraftPlayer)) == 1  # FPL's is untouched
    assert season.refresh(db, now)["nfl"] == "active"
    with pytest.raises(ValueError, match="isn't over"):
        season.start(db, "nfl", now=now)
    db.rollback()

    with pytest.raises(ValueError, match="both numbers"):
        season.start(db, "fpl", "", "", now)
    db.rollback()
    season.start(db, "fpl", "34", "56", now)
    assert get_document(db, "fpl.live") is None and get_document(db, "archive.fpl.2026.fpl.live")["gw"] == 38
    assert get_setting(db, "draft.fpl.entry_id") == "56"

    db.execute(text("drop table set_piece_roles"))  # a table that is no longer needed may go
    season.start(db, "ucl", now=now)
    assert db.scalar(select(func.count()).select_from(M.Fixture)) == 0
    assert season.year_setting("nba", 2027) == 2028


def test_how_it_ended(db: Session) -> None:
    espn(db, "nfl", 17, "HOME")
    db.add(M.LeagueEntry(sport="nfl", entry_id="2", name="Me", is_mine=True))
    db.commit()
    assert season.result(db, "nfl") == "You lost your last matchup 90.5–100.0."
    assert [season.ordinal(n) for n in (1, 2, 3, 4, 11, 22)] == ["1st", "2nd", "3rd", "4th", "11th", "22nd"]


def test_a_database_that_does_not_answer_stops_no_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(season, "refresh", lambda *_: 1 / 0)
    assert set(season.current().values()) == {"active"}


def test_every_page_opens_before_during_and_after(migrated_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """On the demo's data: running, finished, waiting, and started without data."""
    from fastapi.testclient import TestClient

    from fantasy.api.deps import require_user
    from fantasy.api.main import app
    from fantasy.demo.seed import seed

    seed(migrated_db)
    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: None)
    client = TestClient(app)
    pages = [path for path, how in app.openapi()["paths"].items() if "get" in how and "{" not in path
             and path.split("/")[2] in ("ucl", "fpl", "nfl", "nba", "home", "freshness", "settings")]
    assert len(pages) > 20

    def opens(when: str) -> None:
        for path in pages:
            assert client.get(path).status_code in (200, 422), f"{path} {when}"

    opens("while it runs")
    with session_factory()() as db:
        for league in db.query(M.League).all():
            league.current_round = max(league.playoff_rounds or [38 if league.sport == "fpl" else 17])
        db.query(M.Matchup).update({"finished": True})
        db.query(M.Fixture).update({"status": "finished"})
        db.commit()
        opens("after the last round")
        for sport in season.LEAGUES:
            season.pause(db, sport)
        opens("while paused")
        doc = get_document(db, season.KEY)
        db.merge(M.Document(key=season.KEY, payload={lg: {**e, "next": "2027-08-01"} for lg, e in doc.items()}))
        db.commit()
        opens("while the next one waits")
        for sport in season.LEAGUES:
            season.start(db, sport, "1", "2")
        opens("just started")
