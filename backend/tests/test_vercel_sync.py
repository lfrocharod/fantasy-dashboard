"""The hourly sync on Vercel: off by default, closed to visitors, careful with
the free plan's processor time, and silent about whose leagues it syncs."""

from __future__ import annotations

import argparse
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from fantasy import cli, daily, scheduled, season
from fantasy.core import joblog, notify
from fantasy.core.db import DB
from fantasy.leagues.fpl import news
from fantasy.leagues.ucl import timing

CONFIG: dict[str, Any] = json.loads((Path(__file__).parents[2] / "vercel.json").read_text())
URL = "https://check.example/hush-hush"


@pytest.fixture
def synced(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, float]]:
    """Switched on; each entry is a league and the age it had to be over."""
    ran: list[tuple[str, float]] = []
    monkeypatch.setenv("VERCEL_SYNC", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/x")
    monkeypatch.delenv("HEALTHCHECK_URL", raising=False)
    monkeypatch.setattr(cli, "sync_league", lambda lg, args: ran.append((lg, args.min_age)) or True)
    monkeypatch.setattr(daily, "send", lambda: "daily message: off")
    monkeypatch.setattr(scheduled, "_ucl_gap", lambda: timing.NEAR)
    return ran


@pytest.mark.parametrize(("switch", "where"), [
    (None, "production"), ("0", "production"), ("1", "preview"), ("1", None),
])
def test_it_is_off_until_switched_on_in_production(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any], switch: str | None, where: str | None,
) -> None:
    for name, value in (("VERCEL_SYNC", switch), ("VERCEL_ENV", where)):
        monkeypatch.delenv(name)
        if value:
            monkeypatch.setenv(name, value)
    assert TestClient(scheduled.app).post("/").json() == {"result": "off"} and synced == []


@pytest.mark.parametrize(("name", "module"), [
    ("fpl-nba", "sync_asgi"), ("nba-check", "sync_asgi"), ("nba-check-weekend", "sync_asgi"), ("fpl-model", "model_asgi"),
    ("ucl-check", "sync_asgi"), ("ucl-check-final", "sync_asgi"),
])
def test_only_vercels_scheduler_can_reach_it(name: str, module: str) -> None:
    job = CONFIG["schedules"][name]
    service = CONFIG["services"][job["service"]]
    assert service["entrypoint"] == f"{module}:app"
    # this trigger is what makes the function private; the build names it `fastapi`
    assert service["functions"][f"{module}.py"]["experimentalTriggers"] == [{"type": "schedule/v1beta"}]
    assert job["function"] == "fastapi"
    assert job["service"] not in {r["destination"]["service"] for r in CONFIG["rewrites"]}
    assert CONFIG["git"]["deploymentEnabled"] == {"**": False, "main": True}  # no previews that could run it


def test_it_runs_hourly_in_the_day_and_within_vercels_limit() -> None:
    job = CONFIG["schedules"]["fpl-nba"]
    assert (job["schedule"], job["timezone"]) == ("5 5-23 * * *", "America/Mexico_City")
    assert CONFIG["services"]["sync"]["functions"]["sync_asgi.py"]["maxDuration"] == 300


def test_it_leaves_young_data_alone(synced: list[tuple[str, float]]) -> None:
    assert TestClient(scheduled.app).post("/").json() == {"result": "synced"}
    assert synced == [("fpl", 0.5), ("nfl", 0.5), ("nba", 0.5), ("ucl", 0.5)]


def test_one_league_failing_leaves_the_others_and_shows(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any],
) -> None:
    monkeypatch.setattr(cli, "sync_league", lambda lg, _args: synced.append(lg) or lg != "fpl")
    r = TestClient(scheduled.app, raise_server_exceptions=False).post("/")
    assert r.status_code == 500 and synced == ["fpl", "nfl", "nba", "ucl"]  # each tried once


@pytest.mark.parametrize(("ages", "sent"), [
    ({"fpl": 0.1, "nba": 1.9}, True),  # whoever synced them
    ({"fpl": 0.1, "nba": 0.1, "nfl": 0.1, "ucl": 1.0}, True),
    ({"fpl": 0.1, "ucl": 2.5}, False),
    ({"fpl": 0.1, "nba": 0.1, "nfl": 50.0}, False),
    ({"fpl": 0.1, "nba": 2.1}, False),
    ({}, False),
])
def test_it_checks_in_only_when_everything_is_fresh(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any], ages: dict[str, float], sent: bool,
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(DB, "data_ages", lambda _self: ages)
    monkeypatch.setattr(httpx, "get", lambda url, **_: asked.append(url) or httpx.Response(
        200, request=httpx.Request("GET", url)))
    assert scheduled.check_in() == "check-in: off"
    monkeypatch.setenv("HEALTHCHECK_URL", URL)
    assert (scheduled.check_in() == "check-in: sent") is sent
    assert asked == ([URL] if sent else [])
    assert scheduled.check_in(["nfl"]) == "check-in: not sent, failed: nfl"  # fresh or not
    assert len(asked) == int(sent)
    # with a phone to tell, a failing league is `report`'s to say, once
    monkeypatch.setenv("NTFY_TOPIC", "a-topic")
    assert scheduled.check_in(["nfl"], told=True) == "check-in: sent"
    monkeypatch.setattr(DB, "data_ages", lambda _self: 1 / 0)
    assert scheduled.check_in(told=True) == "check-in: not delivered (ZeroDivisionError)"


def test_it_saves_what_a_sync_took_and_tells_the_phone_who_fails(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any],
) -> None:
    docs: dict[str, Any] = {}
    told: list[tuple[str, str]] = []
    ages = {"fpl": 0.1, "nfl": 0.1, "nba": 0.1}
    monkeypatch.setattr(DB, "get_document", lambda _self, key: docs.get(key))
    monkeypatch.setattr(DB, "put_document", lambda _self, key, payload: docs.__setitem__(key, payload))
    monkeypatch.setattr(DB, "data_ages", lambda _self: ages)
    model = [1.0]
    monkeypatch.setattr(DB, "predictions_age", lambda *_: model[0])
    monkeypatch.setattr(notify, "notify", lambda title, text, **_: told.append((title, text)) or True)

    def run(day: int, hour: int, *failed: str) -> str:
        at = datetime(2026, 12, day, hour, 5, tzinfo=daily.ZONE)
        return scheduled.report(failed, {"nfl": (9.96, 1.234)}, 12.0, at)

    titles = lambda: [title.removeprefix("Fantasy: ") for title, _ in told]  # noqa: E731
    assert run(29, 5, "nba") == "times: nfl 10s (1.2s cpu)"
    run(29, 6, "nba")
    assert told == []  # twice in a row, but too early in the day
    run(29, 8, "nfl", "nba")
    assert titles() == ["NBA not updating"]  # the NFL's first miss is often put right by the next run
    run(29, 9, "nfl", "nba")
    run(29, 10, "nfl", "nba")
    run(30, 8, "nfl", "nba")
    assert titles()[1:] == ["NFL not updating"]  # once each, also the next day
    run(30, 9, "nba")
    run(30, 10)
    assert titles()[2:] == ["NFL updating again", "NBA updating again"] and docs[scheduled.TOLD] == {}
    run(30, 11, "fpl")
    run(30, 12)
    run(30, 13, "fpl")
    assert len(told) == 4  # never two in a row
    run(30, 14)
    ages["fpl"] = 2.5  # nothing failed, but nothing came either
    run(30, 15)
    run(30, 16)
    assert titles()[4:] == ["FPL not updating"]
    scheduled.report([], {}, 1.0, datetime(2026, 12, 30, 17, tzinfo=daily.ZONE), {"fpl": "paused"})
    assert len(told) == 5 and docs[scheduled.TOLD] == {}  # its season ended: that is no recovery
    times = docs[scheduled.TIMES]

    ages["fpl"], model[0] = 0.1, 49.0  # one day's predictions didn't come
    run(31, 8)
    assert len(told) == 5
    model[0] = 60.0  # nor the next day's
    run(31, 7)
    assert len(told) == 5
    for hour in (8, 9, 10):
        run(31, hour)
    assert titles()[5:] == ["FPL predictions are two days old"]
    model[0] = 0.1
    run(31, 11)
    run(31, 12)
    assert titles()[6:] == ["FPL predictions updating again"] and docs[scheduled.TOLD] == {}
    assert times["2026-12-29"]["nfl"] == [5, 50.0, 6.15] and times["2026-12-30"]["run"][:2] == [10, 109.0]

    monkeypatch.setattr(DB, "get_document", lambda *_: 1 / 0)
    assert run(31, 9, "nfl") == "times: not saved (ZeroDivisionError)" and len(told) == 7


def test_a_league_left_alone_has_no_time_of_its_own(monkeypatch: pytest.MonkeyPatch, synced: list[Any]) -> None:
    def sync(lg: str, args: argparse.Namespace) -> bool:
        args.skipped = lg != "nfl"
        return True

    seen: list[Any] = []
    monkeypatch.setattr(cli, "sync_league", sync)
    monkeypatch.setattr(scheduled, "report", lambda failed, spent, *_: seen.append((failed, list(spent))) or "times: ")
    scheduled.run()
    assert seen == [([], ["nfl"])]


def test_the_champions_league_rests_between_matchdays(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any],
) -> None:
    docs: dict[str, Any] = {}
    gap = [timing.QUIET]
    monkeypatch.setattr(scheduled, "_ucl_gap", lambda: gap[0])
    monkeypatch.setattr(DB, "get_document", lambda _self, key: docs.get(key))
    assert scheduled._ucl_after() == 0.5  # the day's first run, whoever else updated it
    docs[scheduled.TIMES] = {datetime.now(daily.ZONE).date().isoformat(): {"ucl": [1, 9.0, 3.0]}}
    assert scheduled._ucl_after() == 26.0
    docs[scheduled.TOLD] = {"ucl": [1, False]}
    assert scheduled._ucl_after() == 0.5  # that one failed
    monkeypatch.setattr(DB, "data_ages", lambda _self: {"ucl": 20.0})
    monkeypatch.setenv("HEALTHCHECK_URL", URL)
    monkeypatch.setattr(httpx, "get", lambda url, **_: httpx.Response(200, request=httpx.Request("GET", url)))
    assert scheduled.check_in() == "check-in: sent"
    gap[0] = timing.CLOSE
    assert scheduled.check_in() == "check-in: not sent, old data: ucl" and scheduled._ucl_after() < 0.25
    monkeypatch.setattr(scheduled, "_ucl_gap", lambda: 1 / 0)
    assert scheduled._ucl_after() == 0.5


@pytest.mark.db
def test_the_check_around_a_matchday(
    migrated_db: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fantasy.core import models as M
    from fantasy.core.database import session_factory

    ran: list[tuple[str, float, str]] = []
    monkeypatch.setenv("VERCEL_SYNC", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setattr(cli, "sync_league", lambda lg, a: ran.append((lg, a.min_age, a.mode)) or True)

    def check(minutes_to_kickoff: float) -> str:
        kickoff = datetime.now(UTC) + timedelta(minutes=minutes_to_kickoff)
        with session_factory()() as s:
            s.merge(M.League(sport="ucl", current_round=7, deadline=kickoff - timedelta(minutes=15)))
            for i in (1, 2):
                s.merge(M.Team(uefa_team_id=i, name=f"C{i}"))
            s.flush()
            s.merge(M.Fixture(uefa_match_id=1, matchday=7, home_team_id=1, away_team_id=2, kickoff=kickoff,
                              status="upcoming"))
            s.commit()
        r = TestClient(scheduled.app).post("/", headers={"ce-vssschedulename": "ucl-check"})
        return r.json()["result"]

    assert check(600) == "nothing on" and ran == []
    assert check(60) == "synced" and check(-30) == "synced"
    assert ran == [("ucl", 1 / 6, "fast"), ("ucl", 1 / 6, "live")]
    with session_factory()() as s:
        assert list(s.get_one(M.Document, scheduled.TIMES).payload.values())[0]["ucl check"][0] == 2
    monkeypatch.setattr(cli, "sync_league", lambda *_: False)
    client = TestClient(scheduled.app, raise_server_exceptions=False)
    assert client.post("/", headers={"ce-vssschedulename": "ucl-check-final"}).status_code == 500


def test_team_news_is_timed_and_stops_with_the_season(monkeypatch: pytest.MonkeyPatch, synced: list[Any]) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(news, "run", lambda: "team news: nothing due")
    monkeypatch.setattr(scheduled, "report", lambda _failed, spent, *_: seen.append(list(spent)) or "times")
    for phase in ("active", "wrapup", "paused"):
        monkeypatch.setattr(season, "current", lambda phase=phase: dict.fromkeys(season.LEAGUES, phase))
        scheduled.run()
    assert ["news" in s for s in seen] == [True, False, False]


def test_its_log_names_no_address_and_no_league(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any], capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("HEALTHCHECK_URL", URL)
    monkeypatch.setattr(DB, "data_ages", lambda _self: {"fpl": 0.1})

    def sync(_lg: str, _args: argparse.Namespace) -> bool:
        with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200))) as c:
            c.get("https://api.example/league/424242")
        try:
            raise ConnectionError("no route to league/424242")
        except ConnectionError as e:
            joblog.print_exception(e)
        return True

    def unreachable(url: str, **_: Any) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {url}")

    monkeypatch.setattr(cli, "sync_league", sync)
    monkeypatch.setattr(httpx, "get", unreachable)
    scheduled.run()
    out = capsys.readouterr()
    said = out.out + out.err + caplog.text
    assert "424242" not in said and "hush-hush" not in said
    assert "check-in: not delivered (ConnectError)" in said and "ConnectionError at" in said


def test_the_button_on_home_syncs_one_league(monkeypatch: pytest.MonkeyPatch, synced: list[Any]) -> None:
    from fantasy import season
    from fantasy.api.deps import db, require_user
    from fantasy.api.main import app

    phases = dict.fromkeys(season.LEAGUES, "active")
    monkeypatch.setattr(season, "phases", lambda _s: phases)
    client = TestClient(app)
    assert client.post("/api/sync/nfl").status_code == 401 and synced == []
    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: None)
    monkeypatch.setitem(app.dependency_overrides, db, lambda: type("S", (), {"close": lambda _: None})())
    assert client.post("/api/sync/nfl").json() == {"result": "synced"} and synced == [("nfl", 2 / 60)]
    for site in ("cross-site", "same-site"):
        assert client.post("/api/sync/nfl", headers={"Sec-Fetch-Site": site}).status_code == 403
    assert client.post("/api/sync/nfl", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200
    assert len(synced) == 2

    def busy(_lg: str, args: argparse.Namespace) -> bool:
        assert args.wait == 1  # seconds, for a sync that is already running
        args.skipped = True
        return True

    monkeypatch.setattr(cli, "sync_league", busy)
    assert client.post("/api/sync/nba").json() == {"result": "fresh"}
    monkeypatch.setattr(cli, "sync_league", lambda *_: False)
    assert client.post("/api/sync/nba").json() == {"result": "failed"}
    assert client.post("/api/sync/ucl").json() == {"result": "failed"}
    assert client.post("/api/sync/mlb").status_code == 422
    phases["fpl"] = "paused"
    assert client.post("/api/sync/fpl").status_code == 409
    monkeypatch.setenv("DEMO_MODE", "1")
    assert client.post("/api/sync/nba").status_code == 403
