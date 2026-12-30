"""The daily phone message: once a day, only with something to do, and a second
time only when a starter is ruled out later."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text

from fantasy import daily, home
from fantasy.core import notify
from fantasy.daily import Line
from fantasy.leagues.fpl import views as fpl_views
from fantasy.leagues.nba import views as nba_views
from fantasy.leagues.ucl import views as ucl_views
from test_home_waivers import SQUAD, _fpl
from test_nba import player

Phone = tuple[list[tuple[str, str]], list[Line]]


def at(day: int, hour: int, minute: int = 17) -> datetime:
    """A clock time in Mexico City, in January 2027."""
    return datetime(2027, 1, day, hour, minute, tzinfo=daily.ZONE).astimezone(UTC)


@pytest.fixture
def phone(migrated_db: str, monkeypatch: pytest.MonkeyPatch) -> Phone:
    """What has arrived on the phone, and what there is to do."""
    sent: list[tuple[str, str]] = []
    todo: list[Line] = []
    monkeypatch.setenv("NTFY_TOPIC", "a-topic")
    monkeypatch.setattr(notify, "notify", lambda title, text, **_: sent.append((title, text)) or True)
    monkeypatch.setattr(daily, "LEAGUES", {"fpl": lambda *_: [], "nba": lambda *_: list(todo)})
    return sent, todo


@pytest.mark.db
def test_one_message_a_day_and_none_without_something_to_do(phone: Phone) -> None:
    sent, todo = phone
    assert daily.send(at(5, 9)) == "daily message: nothing to do"
    todo[:] = [Line("NBA pickup today: In for Out"), Line("NBA tonight: start A over B")]
    assert daily.send(at(5, 7)) == "daily message: not before 8:00"
    assert not sent
    # the first run that finds something sends it, then the phone stays quiet
    assert daily.send(at(5, 10)) == "daily message: sent, 2 things to do"
    todo.append(Line("NBA: take C off IR, or ESPN blocks your other moves"))
    assert daily.send(at(5, 11)) == "daily message: nothing new to do"
    assert sent == [("Fantasy: 2 things to do", "NBA pickup today: In for Out\nNBA tonight: start A over B")]
    # tomorrow is another day
    daily.send(at(6, 8))
    assert [title for title, _ in sent[1:]] == ["Fantasy: 3 things to do"]


@pytest.mark.db
def test_a_starter_ruled_out_later_is_told_once(phone: Phone) -> None:
    sent, todo = phone
    todo[:] = [Line("NBA tonight: start A over B", late=("B",))]
    daily.send(at(5, 8))
    assert daily.send(at(5, 9)) == "daily message: nothing new to do"  # B was in the first one
    todo[:] = [Line("NBA pickup today: In for Out"), Line("NBA tonight: start A, D over B, C", late=("B", "C"))]
    for hour in (16, 17):
        daily.send(at(5, hour))
    assert sent[1:] == [("Fantasy: a starter is out", "NBA tonight: start A, D over B, C")]
    todo[:] = [Line("NBA tonight: start D over C", late=("C",))]  # B is back, and C is old news
    daily.send(at(5, 18))
    assert len(sent) == 2


@pytest.mark.db
def test_two_machines_at_the_same_moment_send_one(phone: Phone, monkeypatch: pytest.MonkeyPatch) -> None:
    sent, todo = phone
    todo[:] = [Line("NBA pickup today: In for Out")]
    monkeypatch.setattr(notify, "notify", lambda title, text, **_: time.sleep(.3) or sent.append((title, text)) or True)
    with ThreadPoolExecutor(2) as machines:
        said = list(machines.map(lambda _: daily.send(at(5, 8)), range(2)))
    assert sorted(said) == ["daily message: nothing new to do", "daily message: sent, 1 thing to do"] and len(sent) == 1


@pytest.mark.db
def test_a_message_that_did_not_arrive_is_tried_again(phone: Phone, monkeypatch: pytest.MonkeyPatch) -> None:
    sent, todo = phone
    todo.append(Line("NBA pickup today: In for Out"))
    with monkeypatch.context() as m:
        m.setattr(notify, "notify", lambda *_, **__: False)
        assert daily.send(at(5, 8)) == "daily message: not delivered"
    assert daily.send(at(5, 9)) == "daily message: sent, 1 thing to do" and len(sent) == 1


@pytest.mark.db
def test_one_league_failing_leaves_the_others_their_say(phone: Phone, monkeypatch: pytest.MonkeyPatch) -> None:
    sent, todo = phone
    todo.append(Line("NBA pickup today: In for Out"))

    def broken(session: Any, _now: datetime) -> list[Line]:
        session.execute(text("select 1 from a_player's_name"))
        return []

    monkeypatch.setitem(daily.LEAGUES, "fpl", broken)
    said = daily.send(at(5, 8))
    assert said == "daily message: sent, 1 thing to do (fpl failed: ProgrammingError)" and len(sent) == 1


def test_off_means_off_and_a_failure_stays_here(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALERT_WEBHOOK", raising=False)
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    assert daily.send(at(5, 9)) == "daily message: off"  # no phone to send it to
    monkeypatch.setenv("NTFY_TOPIC", "a-topic")
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody:hunter2@127.0.0.1:1/none")
    said = daily.send(at(5, 9))  # the log may be public, and the sync goes on
    assert said.startswith("daily message: failed (") and "hunter2" not in said
    monkeypatch.setenv("DAILY_MESSAGE", "0")
    assert daily.send(at(5, 9)) == "daily message: off"


def test_fpl_waivers_then_free_agents_and_the_lineup(monkeypatch: pytest.MonkeyPatch) -> None:
    players = [*SQUAD, _fpl("Striker", "FWD", 7, owner=""), _fpl("Next", "FWD", 6.8, owner="")]
    board = fpl_views.Board(
        players=players, by_id={p.ext_id: p for p in players}, my_entry_id="1",
        lineup=[SimpleNamespace(ext_id=p.ext_id) for p in SQUAD],  # type: ignore[misc]
        league=None, entries=[],
    )
    doc = {"gw": 18, "waivers_at": at(5, 5, 0).isoformat(), "deadline": at(6, 12, 0).isoformat()}
    monkeypatch.setattr(fpl_views, "load_board", lambda _s: board)
    monkeypatch.setattr(daily, "get_document", lambda *_a: doc)

    def said(day: int) -> list[str]:
        return [ln.text for ln in daily._fpl(None, at(day, 8))]  # type: ignore[arg-type]

    assert said(3) == []
    assert said(4) == ["FPL waivers close at 5:00 tomorrow: claim Striker for F2 (+2 next gameweek), "
                       "then Next for F0"]
    assert said(5) == ["FPL free agents until 12:00 tomorrow: add Striker for F2 (+2 next gameweek), then Next for F0",
                       "FPL lineup locks at 12:00 tomorrow: bench D3, D4, F2, GK1, in that order"]
    assert said(6)[1:] == ["FPL lineup locks at 12:00: bench D3, D4, F2, GK1, in that order"]
    assert said(7) == []


def test_the_champions_league_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    card = SimpleNamespace(active=True, matchday=7, captain="Star")
    swap = SimpleNamespace(in_=SimpleNamespace(name="In"), out=SimpleNamespace(name="Out"))
    opt = SimpleNamespace(matchday=7, transfers=[swap], rebuild=False)
    monkeypatch.setattr(home, "_ucl", lambda *_: card)
    monkeypatch.setattr(ucl_views, "optimizer_output", lambda _s: opt)

    def said(day: int) -> list[str]:
        league = SimpleNamespace(get=lambda *_: SimpleNamespace(deadline=at(19, 11, 45)))
        return [ln.text for ln in daily._ucl(league, at(day, 8))]  # type: ignore[arg-type]

    assert said(17) == [] and said(20) == []
    assert said(19) == ["Champions League locks at 11:45: bring in In for Out; captain Star"]
    opt.rebuild = True  # before the play-offs and the round of 16
    assert said(19) == ["Champions League locks at 11:45: pick a new squad, every transfer is free (1 changes, on the "
                        "Optimizer); captain Star"]
    opt.matchday = 6  # advice from an earlier matchday stays out
    assert said(18) == ["Champions League locks at 11:45 tomorrow: captain Star"]
    card.active = False  # no squad, nothing to do
    assert said(19) == []


def test_nba_pickup_lineup_and_injured_reserve(monkeypatch: pytest.MonkeyPatch) -> None:
    now, tip = at(5, 8), at(5, 18, 30)
    out = player("1", 40, ["PG"], team=1, slot="PG", injury="OUT", droppable=False)
    bench = player("2", 20, ["PG"], team=2, slot="BE")
    weak, idle = player("3", 1, ["SG"], team=9, slot="BE"), player("6", 1, ["SF"], team=9, slot="BE")
    back = player("4", 30, ["C"], team=9, slot="IR")
    free, other = player("5", 30, ["SG"], team=3), player("7", 28, ["SF"], team=3)
    for p in (out, bench, weak, idle, back):
        p.owner_team_id, p.status = 1, "ONTEAM"
    ms = int(tip.timestamp() * 1000)
    lg = nba_views.League(
        name="", players=[out, bench, weak, idle, back, free, other], my_team_id=1, entries=[], matchups=[],
        slot_counts={"PG": 1, "SG": 1, "SF": 1}, ir_slots=1, limits={}, periods={1: (1, 3)},
        day_dates={d: date(2027, 1, 4 + d) for d in (1, 2, 3)},
        games={1: {1: (9, True)}, 2: {1: (8, True)}, 3: {1: (7, True)}},
        abbrev={}, pro_names={}, team_names={}, today=1, pinned=False, reg_periods=1, playoff_periods=[],
        playoff_teams=4, acquisitions={}, trade_deadline=None, warnings=[],
        tips={1: {1: ms}, 2: {1: ms + 3_600_000}, 3: {1: ms}},
    )
    monkeypatch.setattr(nba_views, "load", lambda *_: lg)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
            return now

    monkeypatch.setattr(nba_views, "datetime", Clock)
    assert daily._nba(None, now) == [  # type: ignore[arg-type]
        Line("NBA: take P4 off IR, or ESPN blocks your other moves"),
        Line("NBA pickup today, with P1 out: P5 for P3 (+30 this matchup), then P7 for P6 (+28 this matchup)",
             late=("P1",)),
        Line("NBA tonight: start P2 over P1, before 18:30", late=("P1",)),
    ]
    # once his game has begun he can't be replaced, so it isn't news any more
    assert not any(ln.late for ln in daily._nba(None, tip + timedelta(minutes=30)))  # type: ignore[arg-type]
    # the evening before, the next games aren't tonight's
    assert not any("tonight" in ln.text for ln in daily._nba(None, now - timedelta(days=1)))  # type: ignore[arg-type]


def test_nfl_lineup_before_the_first_game_that_matters(monkeypatch: pytest.MonkeyPatch) -> None:
    from fantasy.leagues.nfl import views as nfl_views

    def man(i: str, slot: str, injury: str = "ACTIVE") -> SimpleNamespace:
        return SimpleNamespace(ext_id=i, name=i, slot=slot, injury=injury)

    a, b, c, d = man("A", "BE"), man("B", "RB", "OUT"), man("C", "WR"), man("D", "BE")
    kick = {"A": "2027-01-03T18:00Z", "B": "2027-01-03T21:00Z", "C": "2027-01-01T01:15Z"}  # Sunday noon and 15:00
    best = [a, c]
    lg = SimpleNamespace(my_roster=[a, b, c, d], season_over=False)
    session: Any = SimpleNamespace(execute=lambda _q: list(kick.items()))
    monkeypatch.setattr(nfl_views, "load", lambda _s: lg)
    monkeypatch.setattr(nfl_views, "recommended", lambda _lg: SimpleNamespace(
        starters=[SimpleNamespace(player=p) for p in best]))
    assert daily._nfl(session, at(1, 9)) == []  # Friday: too early
    assert daily._nfl(session, at(3, 9)) == [Line("NFL: start A over B, before 12:00", late=("B",))]
    assert daily._nfl(session, at(3, 13)) == []  # A's game is on
    kick["D"] = "2027-01-04T01:20Z"
    best[:] = [a, d]
    assert daily._nfl(session, at(3, 13)) == [Line("NFL: start D over B, before 15:00", late=("B",))]  # C has played
    lg.season_over = True
    assert daily._nfl(session, at(3, 9)) == []
