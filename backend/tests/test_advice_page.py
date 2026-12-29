"""Past advice made again from what was saved back then, and how it all reads."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from fantasy import advice as X
from fantasy import advice_page
from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core.store import put_document
from fantasy.leagues.fpl import league

NOW = datetime(2027, 1, 10, 12, tzinfo=UTC)
WHO = [(f"{pos}{i}", pos) for pos, n in (("GKP", 2), ("DEF", 5), ("MID", 5), ("FWD", 3)) for i in range(n)]


@pytest.fixture
def session(migrated_db: str) -> Iterator[Session]:
    from fantasy.core.database import session_factory

    with session_factory()() as s:
        yield s


def test_a_past_fpl_lineup_reads_as_it_was_set() -> None:
    picks = [{"element": 100 + i, "position": i} for i in range(15, 0, -1)]
    # first 113 came on for 105, then 112 for 113's place
    subs = [{"element_in": 105, "element_out": 113}, {"element_in": 104, "element_out": 112}]
    api = httpx.MockTransport(lambda r: httpx.Response(200, json={"picks": picks, "subs": subs})
                              if r.url.path.endswith("/entry/7/event/9") else httpx.Response(404))
    with httpx.Client(transport=api) as client:
        start, bench = league.fetch_set_lineup(client, "7", 9)
    assert start == ["101", "102", "103", "112", "113", *(str(i) for i in range(106, 112))]
    assert bench == ["104", "105", "114", "115"]


def _fpl_past(session: Session, *, gw: int = 9, made: datetime = NOW - timedelta(days=60)) -> None:
    session.merge(M.Setting(key="draft.fpl.entry_id", value="7"))
    for name, pos in WHO:
        session.merge(M.DraftPlayer(sport="fpl", ext_id=name, name=name.title(), primary_pos=pos))
        # MID4 and FWD2 looked best, and made the least
        session.add(M.ModelPrediction(sport="fpl", round=gw, ext_id=name, model="structural", made_at=made,
                                      predicted=5 if name in ("MID4", "FWD2") else 3, actual=1 if name in ("MID4", "FWD2") else 4))
    session.commit()


@pytest.mark.db
def test_gameweeks_from_before_the_log_are_made_again(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _fpl_past(session)
    bench = ["GKP1", "MID4", "FWD2", "DEF4"]  # what you left out
    asked: list[int] = []

    def fetch(_client: httpx.Client, me: str, gw: int) -> tuple[list[str], list[str]]:
        asked.append(gw)
        return [n for n, _ in WHO if n not in bench], bench

    monkeypatch.setattr(league, "fetch_set_lineup", fetch)
    assert X.record("fpl", NOW) == "advice: 0 saved, 0 settled, 1 rebuilt"
    row = session.get_one(M.AdviceLog, (2026, "fpl", 9, "lineup"))
    assert row.advice["rebuilt"] and {"MID4", "FWD2"} <= set(row.advice["start"]) and row.choice["bench"] == bench
    assert row.predicted_gain == 4 and row.actual_gain == -6 and row.advised_at < NOW - timedelta(days=50)
    assert X.record("fpl", NOW) == "advice: 0 saved, 0 settled" and asked == [9]  # once

    (fpl,) = advice_page.page(session).leagues
    (r,) = fpl.lineups
    assert r.rebuilt and (r.expected, r.app.points, r.gain) == (37, 38, -6)
    assert r.you and r.you.points == 44 and {p.name: p.points for p in r.app.players} == {"Mid4": 1, "Fwd2": 1}


@pytest.mark.db
def test_a_season_isnt_filled_with_the_one_before(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _fpl_past(session, made=datetime(2026, 5, 1, tzinfo=UTC))
    monkeypatch.setattr(league, "fetch_set_lineup", lambda *_a: pytest.fail("asked FPL"))
    assert X.record("fpl", NOW) == "advice: 0 saved, 0 settled"


@pytest.mark.db
def test_fpl_being_down_is_for_next_time(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _fpl_past(session)

    def down(*_a: object) -> None:
        raise httpx.ConnectError("no answer")

    monkeypatch.setattr(league, "fetch_set_lineup", down)
    assert X.record("fpl", NOW) == "advice: 0 saved, 0 settled, none rebuilt (ConnectError)"


@pytest.mark.db
def test_champions_league_matchdays_from_points_saved_in_time(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    session.add_all([M.Team(uefa_team_id=i, name=str(i)) for i in (1, 2)])
    session.flush()
    pos = ["GK"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3
    session.add_all([M.Player(uefa_player_id=i, name=f"P{i}", display_name=f"Player {i}", team_id=1 + i % 2, position=p)
                     for i, p in enumerate(pos, start=1)])
    session.flush()
    for md in (1, 2):
        kickoff = NOW - timedelta(days=60 - 20 * md)
        session.add(M.Fixture(uefa_match_id=md, matchday=md, home_team_id=1, away_team_id=2, kickoff=kickoff, status="finished"))
        for i in range(1, 16):
            session.add(M.Projection(player_id=i, matchday=md, p_start=1, exp_minutes=90, xpts=i, xpts_captain=2 * i,
                                     value=1, xpts_high=i, xpts_low=0,  # the first matchday's came too late
                                     generated_at=kickoff + timedelta(hours=1 if md == 1 else -1)))
            session.add(M.MySquad(matchday=md, player_id=i, is_starter=i in {1, *range(3, 13)}, is_captain=i == 1))
            session.add(M.PlayerScore(player_id=i, matchday=md, points=i, final=True))
    session.commit()
    assert X.record("ucl", NOW) == "advice: 0 saved, 0 settled, 1 rebuilt"
    (row,) = session.scalars(text("select round from advice_log")).all()
    assert row == 2
    (ucl,) = advice_page.page(session).leagues
    (r,) = ucl.lineups
    # the best three forwards, five midfielders and two or three of the dearer defenders, with player 15 as captain
    assert r.app.captain and r.app.captain.name == "Player 15" and r.you and r.you.captain and r.you.captain.name == "Player 1"
    assert r.you.points == sum(range(3, 13)) + 1 + 1 and r.gain == r.app.points - r.you.points


@pytest.mark.db
def test_nba_nights_have_a_date_and_wait_for_everyones_points(session: Session) -> None:
    def espn(**points: float) -> None:
        put_document(session, Docs.NBA_NIGHTS, {"points": {"70": points}})
        session.commit()

    put_document(session, Docs.NBA_LEAGUE, {"season": 2027, "dayDates": {"70": "2026-12-28", "71": "2026-12-29"}})
    for night in (70, 71):
        X.save(session, "nba", 2026, X.Decision(night, X.Lineup(["a", "b"]), X.Lineup(["a", "c"]), {"a": 30, "b": 20, "c": 10},
                                                names={"a": "Ann", "b": "Bo", "c": "Cy"}))
    espn(a=31, b=12)  # c's game isn't counted yet, which isn't a zero
    assert X.settle(session, "nba", 2026, NOW) == 0
    espn(a=31, b=12, c=0)
    assert X.settle(session, "nba", 2026, NOW) == 1
    session.commit()
    (nba,) = advice_page.page(session).leagues
    tonight, last = nba.lineups
    assert nba.league == "NBA" and [r.day and r.day.isoformat() for r in nba.lineups] == ["2026-12-29", "2026-12-28"]
    assert tonight.app.points is None and tonight.expected == 50
    assert (last.app.points, last.you and last.you.points, last.gain) == (43, 31, 12)
    assert [(p.name, p.points) for p in last.app.players] == [("Bo", 12)]

    put_document(session, Docs.NBA_LEAGUE, {"season": 2028, "dayDates": {"70": "2027-12-28"}})  # the next season's calendar
    assert [r.day for r in advice_page.page(session).leagues[0].lineups] == [None, None]


@pytest.mark.db
def test_the_page_before_and_after_the_points(session: Session) -> None:
    X.save(session, "fpl", 2026, X.Decision(20, X.Lineup(["a", "b"]), None, {"a": 5, "b": 4}, names={"a": "Ann", "b": "Bo"}))
    X.save(session, "fpl", 2026, X.Moves(20, ["a", "b"], ["b"], ["x"], {"b": 4, "x": 6}, {"b": "Bo", "x": "Xi"}))
    X.save(session, "nfl", 2026, X.Decision(9, X.Lineup(["a"]), X.Lineup(["b"]), {"a": 5}))  # never gets its points
    session.commit()
    (fpl,) = advice_page.page(session).leagues
    assert fpl.league == "FPL" and fpl.lineups[0].expected == 9 and fpl.lineups[0].you is None
    assert fpl.moves[0].expected == 2 and fpl.moves[0].app.points is None
    assert [p.name for p in fpl.moves[0].app.players] == ["Xi"] and [p.name for p in fpl.moves[0].app.out] == ["Bo"]

    X.save(session, "fpl", 2026, X.Decision(20, None, X.Lineup(["a", "c"]), names={"c": "Cy"}))
    X.save(session, "fpl", 2026, X.Moves(20, ["a", "b"]))
    for pid, pts in {"a": 2, "b": 1, "c": 9, "x": 0}.items():
        session.add(M.ModelPrediction(sport="fpl", round=20, ext_id=pid, model="fpl_ep", predicted=1, actual=pts))
    session.flush()
    assert X.settle(session, "fpl", 2026, NOW) == 2
    session.commit()
    (fpl,) = advice_page.page(session).leagues
    lineup, move = fpl.lineups[0], fpl.moves[0]
    assert (lineup.app.points, lineup.you and lineup.you.points, lineup.gain) == (3, 11, -8)
    assert [(p.name, p.points) for p in lineup.app.players] == [("Bo", 1)]
    assert (move.app.points, move.you and move.you.points, move.gain) == (-1, 0, -1)
