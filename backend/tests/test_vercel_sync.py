"""The hourly sync on Vercel: off by default, closed to visitors, careful with
the free plan's processor time, and silent about whose leagues it syncs."""

from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from fantasy import cli, daily, scheduled
from fantasy.core import joblog, notify
from fantasy.core.db import DB
from fantasy.leagues.ucl import reach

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
    monkeypatch.setattr(daily, "send", lambda _leagues: "daily message: off")
    monkeypatch.setattr(reach, "once", lambda: "UEFA check: done before")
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


@pytest.mark.parametrize(("name", "module"), [("fpl-nba", "sync_asgi"), ("fpl-model", "model_asgi")])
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
    assert (job["schedule"], job["timezone"]) == ("5 5-22 * * *", "America/Mexico_City")
    assert CONFIG["services"]["sync"]["functions"]["sync_asgi.py"]["maxDuration"] == 300


def test_it_leaves_young_data_alone(synced: list[tuple[str, float]]) -> None:
    assert TestClient(scheduled.app).post("/").json() == {"result": "synced"}
    assert synced == [("fpl", 0.5), ("nfl", 0.5), ("nba", 0.5)]


def test_one_league_failing_leaves_the_others_and_shows(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any],
) -> None:
    monkeypatch.setattr(cli, "sync_league", lambda lg, _args: synced.append(lg) or lg != "fpl")
    r = TestClient(scheduled.app, raise_server_exceptions=False).post("/")
    assert r.status_code == 500 and synced == ["fpl", "nfl", "nba"]  # each tried once


@pytest.mark.parametrize(("ages", "sent"), [
    ({"fpl": 0.1, "nba": 1.9}, True),  # whoever synced them
    ({"fpl": 0.1, "nba": 0.1, "nfl": 0.1, "ucl": 50.0}, True),  # that one isn't its job
    ({"fpl": 0.1, "nba": 0.1, "nfl": 50.0}, False),
    ({"fpl": 0.1, "nba": 2.1}, False),
    ({}, False),
])
def test_it_checks_in_only_when_everything_is_fresh(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any], ages: dict[str, float], sent: bool,
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(DB, "board_ages", lambda _self: ages)
    monkeypatch.setattr(httpx, "get", lambda url, **_: asked.append(url) or httpx.Response(
        200, request=httpx.Request("GET", url)))
    assert scheduled.check_in() == "check-in: off"
    monkeypatch.setenv("HEALTHCHECK_URL", URL)
    assert (scheduled.check_in() == "check-in: sent") is sent
    assert asked == ([URL] if sent else [])
    assert scheduled.check_in(["nfl"]) == "check-in: not sent, failed: nfl"  # fresh or not
    assert len(asked) == int(sent)


def test_it_saves_what_a_sync_took_and_tells_the_phone_who_fails(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any],
) -> None:
    docs: dict[str, Any] = {}
    told: list[tuple[str, str]] = []
    ages = {"fpl": 0.1, "nfl": 1.5, "nba": 3.0}
    monkeypatch.setattr(DB, "get_document", lambda _self, key: docs.get(key))
    monkeypatch.setattr(DB, "put_document", lambda _self, key, payload: docs.__setitem__(key, payload))
    monkeypatch.setattr(DB, "board_ages", lambda _self: ages)
    monkeypatch.setattr(notify, "notify", lambda title, text, **_: told.append((title, text)) or True)

    def run(day: int, hour: int, *failed: str) -> str:
        at = datetime(2026, 12, day, hour, 5, tzinfo=daily.ZONE)
        return scheduled.report(failed, {"nfl": (9.96, 1.234)}, 12.0, at)

    assert run(29, 7, "nba") == "times: nfl 10s (1.2s cpu)" and told == []  # too early in the day
    run(29, 9, "nfl", "nba")
    assert [title for title, _ in told] == ["Fantasy: NBA not updating"]  # the NFL's data is still young
    ages["nfl"] = 2.5
    run(29, 10, "nfl", "nba")
    assert len(told) == 2 and told[1][0] == "Fantasy: NFL not updating"  # the NBA was told today
    run(30, 9, "nfl", "nba")
    assert told[2][0] == "Fantasy: NFL and NBA not updating"
    run(30, 10)
    assert docs[scheduled.TOLD] == {}  # working again: the next failure is news
    times = docs[scheduled.TIMES]
    assert times["2026-12-29"]["nfl"] == [3, 30.0, 3.69] and times["2026-12-30"]["run"][:2] == [2, 24.0]

    monkeypatch.setattr(DB, "get_document", lambda *_: 1 / 0)
    assert run(31, 9, "nfl") == "times: not saved (ZeroDivisionError)" and len(told) == 3


def test_a_league_left_alone_has_no_time_of_its_own(monkeypatch: pytest.MonkeyPatch, synced: list[Any]) -> None:
    def sync(lg: str, args: argparse.Namespace) -> bool:
        args.skipped = lg != "nfl"
        return True

    seen: list[Any] = []
    monkeypatch.setattr(cli, "sync_league", sync)
    monkeypatch.setattr(scheduled, "report", lambda failed, spent, *_: seen.append((failed, list(spent))))
    scheduled.run()
    assert seen == [([], ["nfl"])]


def test_its_log_names_no_address_and_no_league(
    monkeypatch: pytest.MonkeyPatch, synced: list[Any], capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("HEALTHCHECK_URL", URL)
    monkeypatch.setattr(DB, "board_ages", lambda _self: {"fpl": 0.1})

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
