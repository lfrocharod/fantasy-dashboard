"""The phone message when an official line-up leaves out one of your starters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core.store import get_document, put_document
from fantasy.leagues.ucl import official
from fantasy.leagues.ucl import team as T
from test_ucl_question import Sent, sent  # noqa: F401
from test_ucl_team import MINE, XI, db  # noqa: F401

NOW = datetime.now(UTC)
OFF = {"start": 1.0, "bench": -1.0, "out": -2.0}


@pytest.fixture
def matchday(db: Session) -> Session:  # noqa: F811
    """Clubs 1 to 4 play first, 5 to 8 later, the last two on another day whatever the time is now. The app wants P115 for P15."""
    first = NOW + timedelta(hours=1)
    for n, (home, away, at) in enumerate([(1, 2, first), (3, 4, first), (5, 6, first + timedelta(hours=2)),
                                          (7, 8, first + timedelta(days=2))]):
        db.add(M.Fixture(uefa_match_id=n, matchday=7, home_team_id=home, away_team_id=away, kickoff=at, status="upcoming"))
    db.get(M.League, "ucl").deadline = first  # type: ignore[union-attr]
    for i in MINE:
        for free in (0, 100):
            db.add(M.Projection(matchday=7, player_id=i + free, xpts=(5.0 if i in XI else 2.0) + free / 200 + i / 100,
                                p_start=0.8, components={"confirmed": 0.0}, model_version="t"))
    advise(db, (15, 115))
    assert official.step() == "line-ups: none out yet"
    return db


def advise(db: Session, *swaps: tuple[int, int], captain: int = 31) -> None:  # noqa: F811
    put_document(db, Docs.UCL_OPTIMIZER, {
        "matchday": 7, "captains": {"safePick": {"playerId": captain}},
        "transfers": [{"out": {"playerId": o}, "in": {"playerId": i}, "netGain": 1.25} for o, i in swaps],
        "saveOne": {"plans": [{"out": [], "in": [{"playerId": i} for _, i in swaps]}, {
            "out": [{"playerId": o} for o, _ in swaps[:-1]], "in": [{"playerId": i} for _, i in swaps[:-1]]}]}})
    db.commit()


def named(db: Session, clubs: range, **not_starting: str) -> None:  # noqa: F811
    """These clubs' line-ups are out: everyone starts, but for p11="bench"."""
    for i in (i + free for i in MINE for free in (0, 100)):
        if db.get(M.Player, i).team_id in clubs:  # type: ignore[union-attr]
            row: Any = db.query(M.Projection).filter_by(matchday=7, player_id=i).one()
            role = not_starting.get(f"p{i}", "start")
            row.components, row.p_start = {"confirmed": OFF[role]}, float(role == "start")
            row.xpts = row.xpts if role == "start" else 0.1
    db.commit()


def test_a_benched_starter_and_who_to_put_in(matchday: Session, sent: Sent) -> None:  # noqa: F811
    named(matchday, range(1, 5))
    assert official.step() == "line-ups: your starters are in them" and not sent
    named(matchday, range(1, 5), p22="bench")
    assert official.step() == "line-ups: message sent" and official.step() == "line-ups: told already"
    (m,) = sent
    assert m["title"] == "Matchday 7: P22 isn't starting"
    assert m["message"].startswith("P22 is on the bench.\nStart P25 instead.\nUntil ")
    assert m["actions"][0]["url"] == "https://app.example/ucl/optimizer"

    named(matchday, range(1, 5), p22="bench", p11="out")  # the next update knows more
    assert official.step() == "line-ups: message sent"
    assert sent[1]["title"] == "Matchday 7: 2 of your starters aren't starting"
    # P115 is on the bench once you've made the transfer the app suggested
    assert sent[1]["message"].startswith("P22 is on the bench, and P11 is not in the squad.\nStart P25 and P115 instead.")


def test_a_line_up_that_changes_back(matchday: Session, sent: Sent) -> None:  # noqa: F811
    named(matchday, range(1, 5), p22="bench")
    official.step()
    T.set_lineup(matchday, [i for i in XI if i != 22] + [25], [2, 15, 22, 33], 31)  # done, and told the app
    assert official.step() == "line-ups: your starters are in them"
    named(matchday, range(1, 5))
    assert official.step() == "line-ups: message sent"
    assert sent[1]["title"] == "Matchday 7: P22 is starting after all" and "Go back to the line-up you had." in sent[1]["message"]
    assert official.step() == "line-ups: your starters are in them" and len(sent) == 2


def test_a_new_captain_and_other_transfers(matchday: Session, sent: Sent) -> None:  # noqa: F811
    for i in (31, 12):
        matchday.get(M.Player, i).team_id = 1  # type: ignore[union-attr]
    named(matchday, range(1, 5), p31="bench")
    advise(matchday, (31, 131), (15, 115), captain=32)
    official.step()
    text = sent[0]["message"]
    assert "P31 is on the bench." in text and "New captain: P32." in text
    assert "If you still have to make your transfers, the best now: P131 for P31 and P115 for P15." in text
    assert "With one saved for the next matchday: P131 for P31." in text


def test_the_line_up_you_told_the_app_counts(matchday: Session, sent: Sent) -> None:  # noqa: F811
    # P25 for P22, which isn't what the app wants, and no transfer
    T.set_lineup(matchday, [i for i in XI if i != 22] + [25], [2, 15, 22, 33], 31)
    named(matchday, range(1, 5), p22="bench")
    assert official.step() == "line-ups: your starters are in them"
    named(matchday, range(1, 5), p22="bench", p25="bench")
    official.step()
    assert sent[0]["message"].startswith("P25 is on the bench.\nStart P33 instead.\n")


def test_it_waits_for_the_other_team_sheets_of_the_first_kickoff(matchday: Session, sent: Sent) -> None:  # noqa: F811
    named(matchday, range(1, 3), p22="bench")
    assert official.step() == "line-ups: waiting for the rest" and not sent
    assert official.step(NOW + timedelta(minutes=20)) == "line-ups: message sent"  # not for ever


def test_the_whole_plan_when_every_match_starts_together(matchday: Session, sent: Sent) -> None:  # noqa: F811
    for f in matchday.query(M.Fixture):
        f.kickoff = NOW + timedelta(hours=1)
    named(matchday, range(1, 9), p32="bench")
    advise(matchday, (15, 115), (32, 132))
    assert official.step() == "line-ups: message sent" and official.step() == "line-ups: told already"
    lines = sent[0]["message"].split("\n")
    assert sent[0]["title"] == "Matchday 7: every line-up is out"
    assert lines[0] == "Transfers: P115 for P15 and P132 for P32, together +2.5 points." and lines[1].startswith("Bench: P2, ")
    T.transfer(matchday, [15, 32], [115, 132], bank=0.0)
    advise(matchday, captain=132)  # done, and told the app
    assert official.step() == "line-ups: told already" and len(sent) == 1
    assert lines[2] == "Captain: P132." and lines[3] == "In your squad now: P32 is on the bench."


@pytest.mark.parametrize(("deadline", "mode"), [(timedelta(minutes=10), "fast"), (-timedelta(minutes=5), "live")])
def test_the_optimizer_runs_until_the_deadline(matchday: Session, monkeypatch: pytest.MonkeyPatch,
                                               deadline: timedelta, mode: str) -> None:
    from fantasy import cli, scheduled, season

    now = datetime.now(UTC)
    matchday.get(M.League, "ucl").deadline = now + deadline  # type: ignore[union-attr]
    for f in matchday.query(M.Fixture):
        f.kickoff = now + deadline
    matchday.commit()
    asked: list[str] = []
    monkeypatch.setattr(scheduled, "switched_on", lambda: True)
    monkeypatch.setattr(scheduled, "_count", lambda *_: None)
    monkeypatch.setattr(season, "phases", lambda *_: {"ucl": "active"})
    monkeypatch.setattr(cli, "sync_league", lambda _lg, args: asked.append(args.mode) or True)
    assert scheduled.ucl_check() == "synced" and asked == [mode]


def test_quiet_after_the_deadline_and_without_a_phone(matchday: Session, sent: Sent,  # noqa: F811
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    named(matchday, range(1, 5), p22="bench")
    monkeypatch.delenv("NTFY_TOPIC")
    assert official.step() == "line-ups: no message sent"
    assert "told" not in (get_document(matchday, official.SHEETS) or {})
    matchday.rollback()
    matchday.get(M.League, "ucl").deadline = NOW - timedelta(minutes=1)  # type: ignore[union-attr]
    matchday.commit()
    assert official.step() == "line-ups: the deadline has passed" and not sent
    monkeypatch.setattr(official.T, "current", lambda _s: 1 / 0)
    assert official.step() == "line-ups: failed (ZeroDivisionError)"
