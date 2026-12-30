"""The Champions League squad kept by the app, and when that league is updated."""

from __future__ import annotations

import json
import random
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from fantasy import home, season
from fantasy.config import Keys
from fantasy.core import models as M
from fantasy.core.database import session_factory
from fantasy.core.store import get_setting, put_document, set_setting
from fantasy.leagues.ucl import pipeline
from fantasy.leagues.ucl import team as T
from fantasy.leagues.ucl.model import optimizer, xi
from fantasy.leagues.ucl.timing import CLOSE, NEAR, QUIET, every

# ids: goalkeepers 1-2, defenders 11-15, midfielders 21-25, forwards 31-33; the same +100 are free
MINE = [1, 2, 11, 12, 13, 14, 15, 21, 22, 23, 24, 25, 31, 32, 33]
XI = [1, 11, 12, 13, 14, 21, 22, 23, 24, 31, 32]
BENCH = [2, 15, 25, 33]


def position(i: int) -> str:
    return ("GK", "DEF", "MID", "FWD")[i % 100 // 10]


@pytest.fixture
def db(migrated_db: str) -> Iterator[Session]:
    with session_factory()() as s:
        s.add_all(M.Team(uefa_team_id=i, name=f"Club {i}") for i in range(1, 9))
        s.flush()
        s.add_all(M.Player(uefa_player_id=i + free, name=f"P{i + free}", team_id=n % 8 + 1, position=position(i),
                           price=5.0 + (free > 0)) for n, i in enumerate(MINE) for free in (0, 100))
        s.flush()
        s.add_all(M.MySquad(matchday=7, player_id=i, is_starter=i in XI, is_captain=i == 31,
                            bench_order=0 if i in XI else 12 + BENCH.index(i)) for i in MINE)
        s.merge(M.League(sport="ucl", current_round=7))
        set_setting(s, T.BANK, "2.5")
        s.commit()
        yield s


def ids(team: T.Team) -> set[int]:
    return {p.player_id for p in team.picks}


def next_matchday(db: Session, md: int) -> None:
    db.get(M.League, "ucl").current_round = md  # type: ignore[union-attr]
    db.commit()


def test_a_transfer_and_its_undo(db: Session) -> None:
    before = T.load(db, 7)
    after = T.transfer(db, [15, 21], [115, 121])
    assert ids(after) == ids(before) - {15, 21} | {115, 121} and after.bank == 0.5
    new = {p.player_id: p for p in after.picks}
    assert new[121].is_starter and new[115].bench_order == 13  # each in the other's place
    assert T.undoable(db) == "P115, P121 for P15, P21"
    with pytest.raises(T.TeamError, match=r"P15 isn't in your squad. Did you confirm this already\?"):
        T.transfer(db, [15], [111])  # the second tap
    db.rollback()
    assert T.undo(db) == before
    with pytest.raises(T.TeamError, match="no change"):
        T.undo(db)


@pytest.mark.parametrize(("out", "in_", "why"), [
    ([11], [121], "same position"),
    ([11], [12], "already"),
    ([11, 12, 13], [111, 112, 113], r"€0.5m more than you have"),
    ([31], [131], "Choose the new one"),
    ([11], [999], "this season's game"),
    ([11, 11], [111, 112], "one player out"),
])
def test_an_impossible_transfer_is_refused(db: Session, out: list[int], in_: list[int], why: str) -> None:
    before = T.load(db, 7)
    with pytest.raises(T.TeamError, match=why):
        T.transfer(db, out, in_)
    db.rollback()
    assert T.load(db, 7) == before and T.undoable(db) is None


def test_three_a_club_in_the_league_phase_only(db: Session) -> None:
    for i in (1, 11, 21, 122):
        db.get(M.Player, i).team_id = 8  # type: ignore[union-attr]
    for i in (13, 24):
        db.get(M.Player, i).team_id = 1  # type: ignore[union-attr]
    db.commit()
    with pytest.raises(T.TeamError, match="4 players from Club 8, and 3 are allowed"):
        T.transfer(db, [22], [122])
    db.rollback()
    next_matchday(db, 10)
    T.carry_over(db)
    assert 122 in ids(T.transfer(db, [22], [122]))


def test_line_up_and_what_changed_in_play(db: Session) -> None:
    team = T.set_lineup(db, [*XI[:-1], 33], [2, 15, 32, 25], 21)
    order = {p.player_id: p.bench_order for p in team.picks if not p.is_starter}
    assert order == {2: 12, 15: 13, 32: 14, 25: 15} and [p.player_id for p in team.picks if p.is_captain] == [21]
    assert not T.sheet(db, 7).changed

    T.set_lineup(db, [*XI[:-1], 32], [2, 15, 33, 25], 21, in_play=True)
    team = T.set_lineup(db, [*XI[:-2], 32, 25], [2, 15, 33, 31], 22, in_play=True)  # and a day later
    sheet = T.sheet(db, 7)
    assert (sheet.in_play_subs, sheet.captain_moved) == (2, True)
    T.undo(db)
    assert T.sheet(db, 7).in_play_subs == 1 and not T.sheet(db, 7).captain_moved

    for starters, bench, captain, why in (
        ([2, *XI[:-1]], [15, 25, 33, 32], 21, "1 goalkeeper at most, this one has 2"),
        (XI, BENCH, 33, "captain has to be"),
        (XI, [2, 15, 25, 31], 21, "have to be your squad"),
        ([1, 11, 12, 21, 22, 23, 24, 25, 31, 32, 33], [2, 13, 14, 15], 21, "at least 3 defenders, this one has 2"),
    ):
        with pytest.raises(T.TeamError, match=why):
            T.set_lineup(db, starters, bench, captain)
        db.rollback()


def test_corrections_count_from_the_squad_you_had(db: Session) -> None:
    T.correct(db, bank=1.0, free_transfers=2)
    told = json.loads(get_setting(db, Keys.FREE_TRANSFERS) or "")
    assert told == {"matchday": 7, "left": 2, "squad": MINE}
    after = T.transfer(db, [15], [115])
    assert after.bank == 0
    assert optimizer.transfers_left({7: ids(after)}, 7, told=(7, 2, told["squad"])) == (1, True)
    T.undo(db)
    T.undo(db)
    assert T.load(db, 7).bank == 2.5 and not get_setting(db, Keys.FREE_TRANSFERS)
    with pytest.raises(T.TeamError, match="Nothing"):
        T.correct(db)


def test_the_squad_is_carried_over(db: Session) -> None:
    assert T.carry_over(db) is None  # it's there
    T.transfer(db, [15], [115])
    next_matchday(db, 9)  # one went by without an update
    assert ids(T.planned(db, 9)) == ids(T.load(db, 7)) and not T.load(db, 9).picks
    assert T.carry_over(db) == 7 and T.carry_over(db) is None
    assert ids(T.load(db, 8)) == ids(T.load(db, 9)) == ids(T.load(db, 7))
    with pytest.raises(T.TeamError, match="no change"):  # matchday 7 is history
        T.undo(db)


def test_limitless_goes_back_and_is_played_once(db: Session) -> None:
    next_matchday(db, 8)
    T.carry_over(db)
    T.transfer(db, [11, 12, 13], [111, 112, 113], chip="limitless")  # more than the bank has
    T.transfer(db, [14], [114])  # still the same chip
    next_matchday(db, 10)
    assert T.carry_over(db) == 8
    team = T.load(db, 10)
    assert ids(team) == set(MINE) and team.bank == 7.5  # and UEFA's 5 million after the league phase
    with pytest.raises(T.TeamError, match="Limitless on matchday 8 already"):
        T.transfer(db, [14], [114], chip="limitless")
    db.rollback()
    next_matchday(db, 11)
    T.carry_over(db)
    with pytest.raises(T.TeamError, match="unlimited"):
        T.transfer(db, [14], [114], chip="wildcard")


def test_five_million_more_after_the_league_phase_and_only_once(db: Session) -> None:
    next_matchday(db, 8)
    T.carry_over(db)
    assert (T.load(db, 8).bank, T.planned(db, 9).bank) == (2.5, 7.5)
    next_matchday(db, 9)
    T.carry_over(db)
    assert (T.load(db, 9).bank, T.load(db, 8).bank, T.planned(db, 10).bank) == (7.5, 2.5, 7.5)
    T.settle(db, 8, [15], [115], prices={})  # told after the draw: both squads change
    assert (T.load(db, 8).bank, T.load(db, 9).bank) == (1.5, 6.5) and 115 in ids(T.load(db, 9))
    assert T.transfer(db, [21], [121]).bank == 5.5
    T.undo(db)
    T.undo(db)
    assert (T.load(db, 8).bank, T.load(db, 9).bank) == (2.5, 7.5)
    next_matchday(db, 10)
    T.carry_over(db)
    assert T.load(db, 10).bank == 7.5


def test_whether_you_picked_the_new_squad(db: Session) -> None:
    next_matchday(db, 9)
    T.carry_over(db)
    T.set_lineup(db, XI, BENCH, 32)
    assert not T.rebuilt(db, 9)
    T.enter(db, [i + 100 if i in (15, 21) else i for i in MINE], 32)
    assert T.rebuilt(db, 9) and not T.rebuilt(db, 10)
    T.undo(db)
    assert not T.rebuilt(db, 9)


def test_a_locked_squad_stays_and_the_next_one_changes(db: Session) -> None:
    db.add(M.Fixture(uefa_match_id=1, matchday=7, home_team_id=1, away_team_id=2, status="live",
                     kickoff=datetime.now(UTC) - timedelta(hours=1)))
    db.commit()
    assert T.transfer(db, [21], [121], late=True).matchday == 7  # made before the deadline
    after = T.transfer(db, [15], [115])
    assert after.matchday == 8 and ids(after) == set(MINE) - {15, 21} | {115, 121}
    assert ids(T.load(db, 7)) == set(MINE) - {21} | {121}
    with pytest.raises(T.TeamError, match="transfers for matchday 8 already"):
        T.transfer(db, [14], [114], late=True)
    db.rollback()
    T.undo(db)
    assert ids(T.planned(db, 8)) == ids(T.load(db, 7))
    next_matchday(db, 8)
    assert T.carry_over(db) is None and T.load(db, 8).picks  # the undo left it as it was


def test_what_is_left_and_the_first_confirmation(db: Session) -> None:
    db.add_all(M.MySquad(matchday=6, player_id=i, is_starter=i in XI) for i in [*MINE[2:], 101, 102])
    db.commit()
    assert T.free_transfers(db, 7) == (0, False)  # both keepers are new, and you haven't said so
    T.correct(db, free_transfers=1, chips={"wildcard": 3, "limitless": None}, confirm=True)
    assert T.confirmed(db) and T.chips(db) == {"wildcard": 3} and T.free_transfers(db, 7) == (1, True)
    T.transfer(db, [15], [115])
    assert T.free_transfers(db, 7) == (0, True)
    T.undo(db)
    T.undo(db)
    assert not T.confirmed(db) and T.chips(db) == {}
    for chips, why in (({"wildcard": 9}, "that matchday"), ({"wildcard": 3, "limitless": 3}, "one chip")):
        with pytest.raises(T.TeamError, match=why):
            T.correct(db, chips=chips)  # type: ignore[arg-type]
        db.rollback()


def test_a_squad_from_nothing(db: Session) -> None:
    db.query(M.MySquad).delete()
    db.commit()
    with pytest.raises(T.TeamError, match="15 different players"):
        T.enter(db, MINE[1:], 31)
    db.rollback()
    team = T.enter(db, MINE, 33)
    assert ids(team) == set(MINE) and team.bank == 25  # 100 to spend, 15 at 5.0
    assert [p.player_id for p in team.picks if p.is_captain and p.is_starter] == [33]
    assert sorted(p.bench_order for p in team.picks if not p.is_starter) == [12, 13, 14, 15]
    again = T.enter(db, [*MINE[:-1], 133], 31)
    assert again.bank == 24
    T.undo(db)
    T.undo(db)
    assert T.load(db, 7).picks == ()


def test_the_addresses(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from fantasy.api.deps import require_user
    from fantasy.api.routers.ucl_team import router

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    planned: list[int] = []
    monkeypatch.setattr(pipeline, "replan", lambda: planned.append(1))
    body = {"out": [15], "in": [115]}
    assert client.post("/api/ucl/team/transfer", json=body).status_code == 401
    app.dependency_overrides[require_user] = lambda: None
    page = client.post("/api/ucl/team/transfer", json=body).json()
    assert page["undo"] == "P115 for P15" and page["bank"] == 1.5 and len(page["squad"]) == 15
    assert page["matchday"] == 7 and page["playing"] is None and not page["confirmed"]
    again = client.post("/api/ucl/team/transfer", json=body)
    assert again.status_code == 409 and "confirm this already" in again.json()["detail"]
    lineup = {"starters": XI, "bench": [2, 115, 25, 33], "captain": 21}
    assert client.post("/api/ucl/team/lineup", json=lineup).json()["undo"] == "line-up"
    assert client.post("/api/ucl/team/correct", json={"bank": 3}).json()["bank"] == 3
    for _ in range(3):
        page = client.post("/api/ucl/team/undo").json()
    assert page == client.get("/api/ucl/team").json() and page["bank"] == 2.5 and page["undo"] is None
    assert len(planned) == 6  # the advice follows each change, and not the refused one
    market = client.get("/api/ucl/team/market").json()
    assert len(market) == 30 and market[0]["price"] == 6.0
    monkeypatch.setenv("DEMO_MODE", "1")
    assert client.post("/api/ucl/team/undo").status_code == 403


def test_the_best_eleven_is_the_solver_s() -> None:
    rng = random.Random(7)
    for _ in range(25):
        squad = [optimizer.OptPlayer(i, f"P{i}", "", i, position(i), 5.0, rng.uniform(0, 9)) for i in MINE]  # type: ignore[arg-type]
        ours, theirs = xi.best_xi(squad, lambda p: p.xpts), optimizer.best_xi(squad, max_per_club=15)
        assert ours[:3] == theirs[:3] and ours[3] == pytest.approx(theirs[3])
    assert xi.best_xi(squad[2:], lambda p: p.xpts)[0] == []  # no goalkeeper


def test_when_it_is_updated() -> None:
    deadline = datetime(2027, 1, 20, 17, 30, tzinfo=UTC)
    kickoffs = [deadline + timedelta(minutes=15), deadline + timedelta(hours=26, minutes=30)]

    def at(**after: float) -> timedelta:
        return every(deadline + timedelta(**after), deadline, kickoffs)

    assert at(hours=-25) == QUIET and at(hours=-23) == NEAR
    assert at(minutes=-91) == NEAR and at(minutes=-89) == CLOSE  # the team sheets
    assert at(hours=2) == CLOSE and at(hours=10) == NEAR  # a match, and the night between match days
    assert at(hours=25, minutes=5) == NEAR and at(hours=25, minutes=15) == CLOSE  # the second day's team sheets
    assert at(hours=27) == CLOSE and at(hours=30) == QUIET
    assert every(deadline, None, []) == QUIET


def test_home_says_when_updates_are_daily(db: Session) -> None:
    deadline = datetime(2027, 1, 19, 17, 30, tzinfo=UTC)
    db.get(M.League, "ucl").deadline = deadline  # type: ignore[union-attr]
    db.commit()

    def says(phase: season.Phase = "active", by_hand: bool = False, sport: str = "ucl", **before: float) -> str | None:
        return home._pace(db, sport, phase, by_hand, deadline - timedelta(**before))

    assert says(days=20) == "updates daily until January 18"
    assert says(hours=23) is None and says(sport="nba", days=20) is None
    assert says(days=-9) == "updates daily"  # the next matchday isn't there yet
    put_document(db, season.KEY, {"nfl": {"season": 2026, "over": "2027-01-05"}})
    assert says("wrapup", sport="nfl") == "updates daily until January 12"
    assert says("paused") == "no updates until the next season"
    assert says("paused", by_hand=True) == "no updates until you resume it in Settings"
