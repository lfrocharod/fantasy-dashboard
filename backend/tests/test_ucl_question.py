"""The question after a Champions League deadline, from Home and from the phone."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from fantasy.api.main import create_app
from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core import notify
from fantasy.core.store import get_document, put_document
from fantasy.leagues.ucl import pipeline
from fantasy.leagues.ucl import question as Q
from fantasy.leagues.ucl import team as T
from test_ucl_team import BENCH, MINE, XI, db, ids, next_matchday  # noqa: F401

NOW = datetime.now(UTC)
Sent = list[dict[str, Any]]


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Iterator[Sent]:
    out: Sent = []
    monkeypatch.setenv("NTFY_TOPIC", "t")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "app.example")
    monkeypatch.setattr(notify, "_post", lambda url, data, headers, **k: out.append(
        json.loads(data) if headers.get("Content-Type") else {"message": data.decode(), "title": headers["Title"]}) or True)
    monkeypatch.setattr(pipeline, "replan", lambda: None)
    yield out


@pytest.fixture
def web(db: Session, sent: Sent) -> TestClient:  # noqa: F811
    return TestClient(create_app())


def deadline(db: Session, when: timedelta) -> None:  # noqa: F811
    db.get(M.League, "ucl").deadline = NOW + when  # type: ignore[union-attr]
    db.commit()


def suggest(db: Session, *swaps: tuple[int, int]) -> None:  # noqa: F811
    """An update before the deadline, and then the deadline."""
    put_document(db, Docs.UCL_OPTIMIZER, {
        "matchday": 7, "transfers": [{"out": {"playerId": o}, "in": {"playerId": i}} for o, i in swaps],
        "captains": {"safePick": {"playerId": 32}}})
    db.add_all(M.Projection(matchday=7, player_id=i + free, xpts=(3.0 if i in XI else 1.0) + free / 200, model_version="t")
               for i in MINE for free in (0, 100))
    deadline(db, timedelta(hours=1))
    Q.step()
    deadline(db, -timedelta(minutes=5))


def codes(message: dict[str, Any]) -> dict[str, dict[str, str]]:
    return {b["label"]: json.loads(b["body"]) for b in message["actions"] if b["action"] == "http"}


def test_yes_from_the_phone_works_once(db: Session, sent: Sent, web: TestClient) -> None:  # noqa: F811
    suggest(db, (15, 115), (31, 131))
    # a price that changes after the deadline doesn't count
    db.get(M.Player, 115).price = 9.0  # type: ignore[union-attr]
    db.commit()
    assert Q.step() == "question: asked"
    assert Q.step() == "question: asked already" and len(sent) == 1
    assert sent[0]["message"].startswith("P115 for P15\nP131 for P31\n") and "P131 as captain" in sent[0]["message"]
    assert [b["label"] for b in sent[0]["actions"]] == ["Yes, all", "No", "Choose"]
    yes = codes(sent[0])["Yes, all"]
    assert yes["code"] not in json.dumps(get_document(db, Q.QUESTION))  # only its hash is kept
    db.rollback()

    assert web.post("/api/answer", json=yes).status_code == 200
    team = T.load(db, 7)
    assert ids(team) == set(MINE) - {15, 31} | {115, 131} and team.bank == 0.5
    assert [p.player_id for p in team.picks if p.is_captain] == [131]
    again = web.post("/api/answer", json=yes)
    wrong = web.post("/api/answer", json={"code": "x", "answer": "yes"})
    assert again.status_code == wrong.status_code == 410 and again.json() == wrong.json()
    db.rollback()
    # each press of a button is answered, but a made-up code isn't
    assert [m["title"] for m in sent[1:]] == ["Saved: P115 and P131 in, P15 and P31 out", "Already answered"]
    assert sent[1]["message"].startswith("Matchday 7, with the suggested line-up and P131 as captain.")
    assert sent[1]["click"] == "https://app.example/ucl/optimizer" and sent[1]["title"] in sent[2]["message"]
    assert (Q.last_result(db) or {})["title"] == sent[1]["title"]
    T.undo(db)
    assert ids(T.load(db, 7)) == set(MINE) and T.load(db, 7).bank == 2.5


def test_more_than_five_changes_are_a_new_squad(db: Session, sent: Sent) -> None:  # noqa: F811
    suggest(db, *((i, i + 100) for i in (11, 12, 13, 21, 22, 31)))
    Q.step()
    assert sent[0]["title"] == "Matchday 7: did you pick the new squad?"
    assert sent[0]["message"].startswith("In: P111, P112, P113, P121, P122 and P131.\nOut: P11, P12, P13, P21, P22 and P31.")


def test_the_captain_is_the_one_the_pages_name(db: Session, sent: Sent) -> None:  # noqa: F811
    suggest(db, (15, 115))
    db.query(M.Projection).filter_by(player_id=31).one().xpts = 2.9  # yours, and P32 has 3.0: too close
    deadline(db, timedelta(hours=1))
    Q.step()
    assert Q._lineup(db, get_document(db, Q.SUGGESTED) or {}, [15], [115])[2] == 31
    db.query(M.Projection).filter_by(player_id=31).one().xpts = 2.0
    db.commit()
    Q.step()
    assert Q._lineup(db, get_document(db, Q.SUGGESTED) or {}, [15], [115])[2] != 31


def test_no_changes_nothing(db: Session, sent: Sent, web: TestClient) -> None:  # noqa: F811
    before = T.load(db, 7)
    suggest(db, (15, 115))
    Q.step()
    assert web.post("/api/answer", json=codes(sent[0])["No"]).status_code == 200
    db.rollback()
    assert T.load(db, 7) == before and Q.open_question(db) is None and T.undoable(db) is None
    assert sent[1]["title"] == "Saved: no transfer"


def test_after_the_matchday_both_squads_follow_until_the_next_deadline(db: Session, sent: Sent, web: TestClient) -> None:  # noqa: F811
    suggest(db, (15, 115))
    Q.step()
    next_matchday(db, 8)
    deadline(db, timedelta(days=5))
    T.carry_over(db)
    Q.answer(db, [21], [121], False)  # not what was suggested
    assert ids(T.load(db, 7)) == ids(T.load(db, 8)) == set(MINE) - {21} | {121}
    T.undo(db)
    assert ids(T.load(db, 7)) == ids(T.load(db, 8)) == set(MINE)


def test_the_code_expires_with_the_next_deadline(db: Session, sent: Sent, web: TestClient) -> None:  # noqa: F811
    suggest(db, (15, 115))
    Q.step()
    next_matchday(db, 8)
    T.carry_over(db)
    deadline(db, -timedelta(minutes=1))
    assert web.post("/api/answer", json=codes(sent[0])["Yes, all"]).status_code == 410
    assert sent[1]["title"] == "Not saved, because the next deadline has passed"
    db.rollback()
    assert ids(T.load(db, 7)) == set(MINE)


def test_an_impossible_squad_saves_nothing_and_says_so(db: Session, sent: Sent, web: TestClient) -> None:  # noqa: F811
    suggest(db, (15, 115), (21, 121), (22, 122))  # €3.0m more, with 2.5 in the bank
    Q.step()
    assert web.post("/api/answer", json=codes(sent[0])["Yes, all"]).status_code == 410
    assert sent[1]["title"] == "Not saved, because that team isn't possible"
    assert "€0.5m more than you have" in sent[1]["message"]
    web.post("/api/answer", json=codes(sent[0])["No"])
    assert sent[2] == sent[1]  # the buttons are used up
    db.rollback()
    assert ids(T.load(db, 7)) == set(MINE)
    assert Q.open_question(db) is not None  # Home still asks
    Q.answer(db, [15], [115], False)
    web.post("/api/answer", json=codes(sent[0])["No"])
    assert sent[3]["title"] == "Already answered" and sent[3]["message"].startswith("Saved: P115 in, P15 out.")


def test_whatever_goes_wrong_the_phone_hears_it(db: Session, sent: Sent, web: TestClient, monkeypatch: Any) -> None:  # noqa: F811
    suggest(db, (15, 115))
    Q.step()
    monkeypatch.setattr(T, "settle", lambda *a, **k: 1 / 0)
    assert web.post("/api/answer", json=codes(sent[0])["Yes, all"]).status_code == 410
    assert sent[1]["title"] == "Not saved, because something went wrong"
    db.rollback()
    assert ids(T.load(db, 7)) == set(MINE) and Q.open_question(db) is not None


def test_when_there_is_nothing_to_ask(db: Session, sent: Sent) -> None:  # noqa: F811
    suggest(db)
    assert Q.step() == "question: nothing to ask"


def test_not_if_you_told_the_app_yourself(db: Session, sent: Sent) -> None:  # noqa: F811
    suggest(db, (15, 115))
    T.transfer(db, [22], [122], late=True)
    assert Q.step() == "question: you told the app yourself" and not sent


def test_the_line_up_counts_early_matches_as_the_advice_does(db: Session, sent: Sent) -> None:  # noqa: F811
    suggest(db, (15, 115))
    q = {**(Q.get_document(db, Q.SUGGESTED) or {}), "matchday": 7}
    assert not Q._early(db, 7, MINE)
    club = {p.uefa_player_id: p.team_id for p in db.query(M.Player)}
    benched = next(i for i in BENCH if club[i] is not None and i > 20)
    rest = next(c for c in club.values() if c not in (None, club[benched]))
    db.add_all(M.Fixture(uefa_match_id=n, matchday=7, home_team_id=c, away_team_id=c, status="upcoming", kickoff=at)
               for n, c, at in ((901, club[benched], NOW), (902, rest, NOW + timedelta(days=1))))
    db.commit()
    assert benched in Q._early(db, 7, MINE)
    assert benched not in Q._lineup(db, {**q, "xpts": {**q["xpts"], str(benched): 0.5}}, [], [])[0]
    assert benched in Q._lineup(db, {**q, "xpts": {**q["xpts"], str(benched): 2.9}}, [], [])[0]


def test_a_bank_you_corrected_stays(db: Session, sent: Sent) -> None:  # noqa: F811
    suggest(db, (15, 115))
    Q.step()
    q = Q.open_question(db)
    assert q is not None
    T.set_setting(db, T.BANK, "3.3")
    db.commit()
    Q.answer(db, q["out"], q["in"], True)
    assert T.load(db, 7).bank == 3.3
    T.undo(db)
    assert T.load(db, 7).bank == 3.3


def test_transfers_you_enter_yourself_close_it(db: Session, sent: Sent) -> None:  # noqa: F811
    suggest(db, (15, 115))
    Q.step()
    assert Q.open_question(db) is not None
    T.transfer(db, [22], [122], late=True)
    assert Q.open_question(db) is None
    assert not Q.from_phone(db, codes(sent[0])["Yes, all"]["code"], "yes")
    assert sent[1]["title"] == "Not saved, because you've changed your team in the app since"


def test_a_test_question_touches_no_squad(db: Session, sent: Sent, web: TestClient) -> None:  # noqa: F811
    assert Q.send_test(db)
    no = codes(sent[0])["No"]
    assert web.post("/api/answer", json=no).status_code == 200
    assert web.post("/api/answer", json=codes(sent[0])["Yes, all"]).status_code == 410
    assert [m["title"] for m in sent[1:]] == ["Test worked: you answered No", "Already answered"]
    assert sent[1]["click"] == "https://app.example/settings?question=test"
    db.rollback()
    assert get_document(db, Q.TEST)["answer"] == "no" and ids(T.load(db, 7)) == set(MINE)


def test_a_name_with_an_accent_reaches_the_phone(sent: Sent) -> None:
    assert notify.notify("Saved: Dembélé out", "x") and sent[0]["title"] == "Saved: Dembélé out"


def test_the_pages_need_the_login(web: TestClient) -> None:
    assert web.get("/api/ucl/team/question").status_code == 401
    assert web.post("/api/ucl/team/question", json={"out": [], "in": [], "lineup": False}).status_code == 401
    assert web.post("/api/settings/test-question").status_code == 401
