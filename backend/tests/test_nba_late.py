"""The game evening's check: one request, and a full sync only for a starter newly out."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fantasy import cli, daily, scheduled, season
from fantasy.core import database
from fantasy.core.db import DB
from fantasy.leagues.nba import late, views
from test_nba import player

NOW = datetime(2027, 1, 6, 0, 30, tzinfo=UTC)  # still the 5th in the US
TIP = int((NOW + timedelta(hours=1)).timestamp() * 1000)


def league(today: int = 1) -> views.League:
    squad = [
        player("1", 40, ["PG"], team=1, slot="PG"), player("2", 20, ["PG"], team=1, slot="BE"),
        player("3", 30, ["SG"], team=1, slot="SG", injury="OUT"),
        player("4", 30, ["SF"], team=2, slot="SF"),  # his game has begun
        player("5", 30, ["C"], team=3, slot="C"),  # no game
    ]
    for p in squad:
        p.owner_team_id = 7
    return views.League(
        name="", players=squad, my_team_id=7, entries=[], matchups=[], slot_counts={}, ir_slots=1, limits={},
        periods={1: (1, 2)}, day_dates={1: date(2027, 1, 5), 2: date(2027, 1, 6)},
        games={1: {1: (9, True)}, 2: {1: (8, True)}}, abbrev={}, pro_names={}, team_names={}, today=today,
        pinned=False, reg_periods=1, playoff_periods=[], playoff_teams=4, acquisitions={}, trade_deadline=None,
        warnings=[], tips={1: {1: TIP}, 2: {1: TIP - 7_200_000}},
    )


def test_only_games_still_to_come_today_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(views, "load", lambda *_, **__: league())
    assert late.to_play(None, NOW) == {"1": False, "2": False, "3": True}  # type: ignore[arg-type]
    assert late.to_play(None, NOW + timedelta(hours=2)) is None  # type: ignore[arg-type]
    monkeypatch.setattr(views, "load", lambda *_, **__: league(today=2))  # the next games are tomorrow's
    assert late.to_play(None, NOW) is None  # type: ignore[arg-type]


def espn(*entries: tuple[int, int, str | None], team: int = 7) -> dict[str, Any]:
    return {"teams": [{"id": team, "roster": {"entries": [
        {"playerId": pid, "lineupSlotId": slot, "playerPoolEntry": {"player": {"injuryStatus": status}}}
        for pid, slot, status in entries]}}]}


@pytest.mark.parametrize(("rosters", "out"), [
    (espn((1, 0, "OUT")), ["1"]),
    (espn((1, 0, "DAY_TO_DAY"), (2, 12, "OUT")), []),  # questionable, and out on the bench
    (espn((2, 0, "OUT")), ["2"]),  # put in the lineup since the last sync
    (espn((3, 1, "OUT")), []),  # old news
    (espn((4, 2, "OUT"), (1, 13, "OUT"), (99, 0, "OUT"), (2, 0, None)), []),
    (espn((1, 0, "OUT"), team=8), []),
    ({}, []),
])
def test_a_starter_newly_out(rosters: dict[str, Any], out: list[str]) -> None:
    assert late.newly_out(rosters, 7, {"1": False, "2": False, "3": True}) == out


@pytest.fixture
def evening(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Switched on, with what the check finds, and what ran because of it."""
    e = SimpleNamespace(out=0, ran=[], phase="active", works=True, docs={})
    monkeypatch.setenv("VERCEL_SYNC", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/x")
    monkeypatch.setattr(database, "session_factory", lambda: lambda: nullcontext(None))
    monkeypatch.setattr(season, "phases", lambda _s: {"nba": e.phase})
    monkeypatch.setattr(late, "check", lambda *_: e.ran.append("check") or e.out)
    monkeypatch.setattr(cli, "sync_league", lambda lg, args: e.ran.append((lg, args.min_age)) or e.works)
    monkeypatch.setattr(daily, "send", lambda: e.ran.append("message") or "daily message: sent")
    monkeypatch.setattr(DB, "get_document", lambda _self, key: e.docs.get(key))
    monkeypatch.setattr(DB, "put_document", lambda _self, key, payload: e.docs.__setitem__(key, payload))
    return e


def fire(name: str = "nba-check") -> Any:
    return TestClient(scheduled.app, raise_server_exceptions=False).post("/", headers={"ce-vssschedulename": name})


def test_a_sync_and_a_message_only_with_news(evening: SimpleNamespace) -> None:
    assert fire().json() == {"result": "no news"}
    evening.out = None
    assert fire("nba-check-weekend").json() == {"result": "nobody left to play today"}
    assert evening.ran == ["check", "check"]
    evening.out = 1
    assert fire().json() == {"result": "daily message: sent"}
    assert evening.ran[2:] == ["check", ("nba", 0), "message"]
    (day,) = evening.docs[scheduled.TIMES].values()
    assert day["nba check"][0] == 3


def test_no_message_from_old_data_and_none_out_of_season(evening: SimpleNamespace) -> None:
    evening.out, evening.works = 1, False
    assert fire().status_code == 500 and "message" not in evening.ran
    evening.ran.clear()
    evening.phase = "wrapup"
    assert fire().json() == {"result": "season over"} and not evening.ran


def test_a_failure_says_only_its_kind(evening: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(late, "check", lambda *_: {}["https://espn.example/leagues/123"])
    with pytest.raises(scheduled.SyncFailed, match=r"^NBA check \(KeyError\)$"):
        scheduled.nba_check()
    monkeypatch.setenv("VERCEL_SYNC", "0")
    assert scheduled.nba_check() == "off"


def test_the_hourly_run_is_what_any_other_schedule_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scheduled, "run", lambda: "synced")
    assert fire("fpl-nba").json() == {"result": "synced"} == TestClient(scheduled.app).post("/").json()


def test_the_schedules_keep_to_the_free_plan() -> None:
    from test_vercel_sync import CONFIG

    minutes = {n: s["schedule"].split()[0] for n, s in CONFIG["schedules"].items() if n.startswith(scheduled.NBA_CHECK)}
    assert minutes == dict.fromkeys(("nba-check", "nba-check-weekend"), "20,35,50")  # never under 15 minutes apart
