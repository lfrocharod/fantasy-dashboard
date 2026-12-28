"""The Champions League from GitHub: off by default, home first, one sync at a
time, plain requests that stop at the first refusal, and no UEFA login."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
import psycopg
import pytest
import yaml

from fantasy.config import Keys
from fantasy.leagues.ucl import cloud, turns

ROOT = Path(__file__).parents[2]
SAMPLES = ROOT / "backend" / "samples"
FLOW: dict[Any, Any] = yaml.safe_load((ROOT / ".github" / "workflows" / "cloud-sync-ucl.yml").read_text())
JOBS: dict[str, dict[str, Any]] = FLOW["jobs"]
KICKOFF = datetime(2027, 2, 16, 20, tzinfo=UTC)


# ---- the workflow ----------------------------------------------------------------------------


def test_it_has_its_own_switch_and_is_off_until_then() -> None:
    assert JOBS["hourly"]["if"] == "vars.CLOUD_SYNC_UCL == '1' && github.ref == 'refs/heads/main'"
    assert JOBS["match-night"]["needs"] == "hourly"  # which is skipped, and it with it, when off
    assert set(FLOW[True]) == {"schedule", "workflow_dispatch"}
    assert FLOW["permissions"] == {"contents": "read"}
    assert FLOW["concurrency"] == {"group": "cloud-sync-ucl", "cancel-in-progress": False}
    assert {j["environment"] for j in JOBS.values()} == {"cloud-sync-ucl"}


def test_secrets_reach_only_the_steps_that_use_them() -> None:
    for job in JOBS.values():
        assert "secrets." not in str({k: v for k, v in job.items() if k != "steps"})
        for s in job["steps"]:
            got = set(re.findall(r"secrets\.(\w+)", str(s)))
            want = {"Resume": {"DATABASE_URL"}, "Alert": {"NTFY_TOPIC"},
                    "Sync": {"DATABASE_URL", "NTFY_TOPIC"},
                    "Follow the matches": {"DATABASE_URL", "NTFY_TOPIC"}}.get(s.get("name", ""), set())
            assert got == want, s
    assert "WEB_CRYPTO_KEY" not in str(FLOW)  # what the UEFA login is encrypted with


def test_the_alert_never_prints_where_it_goes(tmp_path: Path) -> None:
    (tmp_path / "curl").write_text("#!/bin/sh\necho \"$*\" >&2; cat >&2; exit 6\n")
    (tmp_path / "curl").chmod(0o755)
    for job in JOBS.values():
        script = next(s["run"] for s in job["steps"] if s.get("name") == "Alert")
        done = subprocess.run(["bash", "-e", "-c", script], capture_output=True, text=True, check=True,
                              env={"PATH": f"{tmp_path}:/usr/bin:/bin", "NTFY_TOPIC": "hush-hush"})
        assert "not delivered" in done.stdout and "hush" not in done.stdout + done.stderr


# ---- requests --------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", [403, 429, httpx.ReadTimeout("slow"), httpx.ConnectTimeout("nothing")])
def test_nothing_more_is_asked_after_a_refusal(answer: Any) -> None:
    asked: list[str] = []

    def uefa(r: httpx.Request) -> httpx.Response:
        asked.append(r.url.path)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    here = cloud.Cloud(cloud.Polite(httpx.MockTransport(uefa)))
    with here.match_centre() as c:
        for _ in range(3):
            try:
                c.get("https://match.uefa.example/1")
            except httpx.TransportError:
                pass
    assert len(asked) == 1 and here.transport.refused


# ---- when it runs ----------------------------------------------------------------------------


class FakeDB:
    def __init__(self, kickoffs: list[datetime]) -> None:
        self.settings: dict[str, str] = {}
        self.fixtures = [argparse.Namespace(kickoff=k) for k in kickoffs]

    def get_settings(self, keys: list[str]) -> dict[str, str]:
        return {k: self.settings[k] for k in keys if k in self.settings}

    def set_setting(self, key: str, value: str) -> None:
        self.settings[key] = value

    def load_fixtures(self) -> list[Any]:
        return self.fixtures


class Night:
    """A clock, and what the runner did when."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, start: datetime, kickoffs: list[datetime]) -> None:
        self.at, self.db = start, FakeDB(kickoffs)
        self.did: list[tuple[str, datetime]] = []
        self.home = self.anyone = float("inf")  # minutes since they synced
        self.rc = 0
        monkeypatch.setattr(cloud, "_sync", self._sync)
        monkeypatch.setattr(turns, "minutes_since",
                            lambda db, who=None, live_counts=False: self.home if who else self.anyone)

    def _sync(self, _db: Any, mode: str) -> int:
        self.did.append((mode, self.at))
        return self.rc

    def _sleep(self, s: float) -> None:
        self.at += timedelta(seconds=s)

    def follow(self) -> int:
        return cloud.match_night(self.db, now=lambda: self.at, sleep=self._sleep)  # type: ignore[arg-type]


def test_a_match_night_is_followed_as_often_as_at_home(monkeypatch: pytest.MonkeyPatch) -> None:
    n = Night(monkeypatch, KICKOFF - timedelta(minutes=130), [KICKOFF])
    assert n.follow() == 0
    live = [t for mode, t in n.did if mode == "live"]
    full = [t for mode, t in n.did if mode == "fast"]
    assert full[0] < KICKOFF - timedelta(minutes=60)  # before the team sheets, then hourly
    assert live[0] == KICKOFF - timedelta(minutes=20)
    every = sorted(t for _, t in n.did if t >= live[0])
    assert {b - a for a, b in zip(every, every[1:], strict=False)} == {timedelta(minutes=5)}
    assert KICKOFF + timedelta(minutes=140) < every[-1] <= KICKOFF + timedelta(minutes=150)
    assert n.at < KICKOFF + timedelta(minutes=160)  # and then it ends by itself


def test_a_long_night_ends_before_github_ends_it(monkeypatch: pytest.MonkeyPatch) -> None:
    start = KICKOFF - timedelta(hours=4)
    n = Night(monkeypatch, start, [KICKOFF - timedelta(hours=2, minutes=15), KICKOFF])
    assert n.follow() == 0
    assert n.at - start <= timedelta(minutes=335) and n.at < KICKOFF + timedelta(minutes=150)


def test_it_stands_by_while_the_home_machine_is_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    n = Night(monkeypatch, KICKOFF - timedelta(minutes=130), [KICKOFF])
    n.home = n.anyone = 4
    assert n.follow() == 0 and n.did == []
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    assert cloud.hourly(n.db, KICKOFF - timedelta(hours=1)) == 0 and n.did == []  # type: ignore[arg-type]
    assert (tmp_path / "out").read_text() == "match_near=true\n"  # home may go off mid-match
    n.home, n.anyone = 90, 20  # home is off, but GitHub's own last run was just now
    assert cloud.hourly(n.db, KICKOFF - timedelta(days=1)) == 0 and n.did == []  # type: ignore[arg-type]
    n.anyone = 60
    assert cloud.hourly(n.db, KICKOFF - timedelta(days=1)) == 0 and len(n.did) == 1  # type: ignore[arg-type]
    assert (tmp_path / "out").read_text().splitlines()[-1] == "match_near=false"


def test_once_stopped_it_stays_stopped_until_resumed(monkeypatch: pytest.MonkeyPatch) -> None:
    n = Night(monkeypatch, KICKOFF, [KICKOFF])
    n.db.settings[cloud.PAUSED] = "2027-02-16 20:00 UTC, HTTP 403"
    assert n.follow() == 0 and cloud.hourly(n.db, KICKOFF) == 0 and n.did == []  # type: ignore[arg-type]
    cloud.resume(n.db)  # type: ignore[arg-type]
    assert cloud.hourly(n.db, KICKOFF) == 0 and len(n.did) == 1  # type: ignore[arg-type]


def test_it_gives_up_after_three_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    n = Night(monkeypatch, KICKOFF, [KICKOFF])
    n.rc = 1
    assert n.follow() == 1 and len(n.did) == 3


def test_a_sync_that_outlives_its_turn_cannot_write() -> None:
    from fantasy.core.db import DB, OutOfTimeError

    with pytest.raises(OutOfTimeError), DB("postgresql://nowhere.invalid/x", stop_at=time.time() - 1).conn():
        pass


# ---- on a real database ----------------------------------------------------------------------


@pytest.mark.db
def test_only_one_of_them_syncs_at_a_time(migrated_db: str) -> None:
    from fantasy.core.db import DB

    home, github = DB(migrated_db), DB(migrated_db)
    try:
        with turns.turn(home, "home", 10) as mine:
            assert mine and mine > time.time()
            assert turns.run(github, "github", "fast", lambda _t: pytest.fail("both at once")) is None
        assert turns.minutes_since(home) == float("inf")
        assert turns.run(github, "github", "fast", lambda _t: 0) == 0  # handed back at once
        assert turns.minutes_since(home) < 1 and turns.minutes_since(home, "home") == float("inf")

        # a machine that died holds it only until it runs out
        with home.conn() as c:
            c.execute("update settings set value = 'home dead', updated_at = now() + interval '1 minute' "
                      "where key = %s", (turns.TURN,))
            with turns.turn(github, "github", 10) as theirs:
                assert theirs is None
            c.execute("update settings set updated_at = now() - interval '1 second' where key = %s", (turns.TURN,))
        with turns.turn(github, "github", 10) as theirs:
            assert theirs
            with home.conn() as c:  # the dead one waking up can't release it
                c.execute("update settings set updated_at = now() where key = %s and value = 'home dead'",
                          (turns.TURN,))
            with turns.turn(home, "home", 10) as again:
                assert again is None
    finally:
        home.close()
        github.close()


@pytest.fixture
def cloud_login(migrated_db: str) -> Iterator[str]:
    """A database the home machine has synced, and the cloud job's login to it
    beside the other cloud sync's."""
    sql = {n: (ROOT / "infra" / "database" / f"{n}.sql").read_text() for n in ("sync-role", "sync-role-ucl")}
    with psycopg.connect(migrated_db, autocommit=True) as c:
        for key, value in {Keys.UEFA_TOKEN: "x", Keys.ENTRY_ID: "me", Keys.LEAGUE_ID: "lg",
                           Keys.UEFA_AUTH_STATE: "authed", "draft.nfl.espn_s2_enc": "x"}.items():
            c.execute("insert into settings (key, value) values (%s, %s)", (key, value))
        for text in sql.values():
            c.execute(text.replace("CHANGE_ME", "test-only"))  # type: ignore[arg-type]
    u = urlsplit(migrated_db)
    try:
        yield urlunsplit(u._replace(netloc=f"fantasy_sync_ucl:test-only@{u.hostname}:{u.port or 5432}"))
    finally:
        with psycopg.connect(migrated_db, autocommit=True) as c:
            for i, text in enumerate(sql.values()):
                for line in text.splitlines():
                    if line.startswith("--   "):
                        c.execute(line.removeprefix("--   "))  # type: ignore[arg-type]
                on = c.execute("select relrowsecurity from pg_class where relname = 'settings'").fetchone()
                assert on == (True,), i  # else the login that's left could read every setting


def _uefa(asked: list[httpx.Request]) -> httpx.MockTransport:
    feeds: Mapping[str, Any] = {n: json.loads((SAMPLES / f"{n}.json").read_text())
                                for n in ("players", "fixtures", "teams")}

    def answer(r: httpx.Request) -> httpx.Response:
        asked.append(r)
        for name, data in feeds.items():
            if f"/{name}/" in r.url.path:
                return httpx.Response(200, json=data)
        return httpx.Response(200, json={"data": {"value": {}}})

    return httpx.MockTransport(answer)


@pytest.mark.db
def test_a_whole_sync_with_that_login(cloud_login: str, migrated_db: str, monkeypatch: pytest.MonkeyPatch,
                                      capsys: pytest.CaptureFixture[str]) -> None:
    from fantasy.core import database
    from fantasy.core.db import DB

    asked: list[httpx.Request] = []
    monkeypatch.setenv("DATABASE_URL", cloud_login)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    for made in (database.engine, database.session_factory):  # for another test's login
        made.cache_clear()
    here = cloud.Cloud(cloud.Polite(_uefa(asked)))
    monkeypatch.setattr(cloud, "Cloud", lambda: here)
    db = DB(cloud_login)
    try:
        assert cloud.hourly(db) == 0, capsys.readouterr()
        said = capsys.readouterr().out
        assert "advice: " in said and "not saved" not in said
        assert cloud.hourly(db) == 0  # nothing: it has just been done
        assert db.has_projections(1) and db.get_settings([cloud.PAUSED]) == {}
        db.upsert_player_scores([(db.load_players()[0].uefa_player_id, 1, 3, True, True)])
        db.insert_live_snapshot(1, 1, 2.0, 2.0, "live", {})
        for kind in ("live", "fast"):
            assert cloud._sync(db, kind) == 0
        with psycopg.connect(migrated_db) as c:
            assert c.execute("select value from settings where key = %s", (Keys.UEFA_AUTH_STATE,)).fetchone() == ("authed",)
            assert c.execute("select count(*) from ingest_runs where not ok").fetchone() == (0,)
    finally:
        db.close()
        database.engine().dispose()
        for made in (database.engine, database.session_factory):
            made.cache_clear()
    assert asked and {r.headers["user-agent"] for r in asked} == {"fantasy-dashboard/1.0"}
    assert not [r for r in asked if "cookie" in r.headers or "/services/api/" in r.url.path or "_=" in str(r.url)]


@pytest.mark.db
def test_a_refusal_stops_every_later_run(cloud_login: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from fantasy.core.db import DB

    asked: list[httpx.Request] = []

    def no(r: httpx.Request) -> httpx.Response:
        asked.append(r)
        return httpx.Response(403)

    monkeypatch.setenv("DATABASE_URL", cloud_login)
    here = cloud.Cloud(cloud.Polite(httpx.MockTransport(no)))
    monkeypatch.setattr(cloud, "Cloud", lambda: here)
    db = DB(cloud_login)
    try:
        assert cloud.hourly(db) == 1  # red, so the workflow alerts, once
        assert cloud.hourly(db) == 0 and cloud.match_night(db) == 0
        assert len(asked) == 1
    finally:
        db.close()


@pytest.mark.db
@pytest.mark.parametrize("sql", [
    "delete from settings",
    "update my_squad set matchday = 1",
    "delete from league_standings",
    "delete from advice_log",
    "insert into settings (key, value) values ('ucl.league_id2', '9')",
    "select 1 from draft_players",
    "create table mine (a int)",
])
def test_the_login_can_do_nothing_else(cloud_login: str, sql: str) -> None:
    with psycopg.connect(cloud_login) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute(sql)  # type: ignore[arg-type]


@pytest.mark.db
def test_the_login_cannot_see_any_other_login(cloud_login: str, migrated_db: str) -> None:
    from fantasy import cloud_secrets

    cloud_secrets.try_login(cloud_login, cloud_secrets.UCL)
    with pytest.raises(cloud_secrets.Stop):
        cloud_secrets.try_login(migrated_db, cloud_secrets.UCL)
    with psycopg.connect(cloud_login) as c:
        keys = {k for (k,) in c.execute("select key from settings")}
        assert keys == {Keys.ENTRY_ID, Keys.LEAGUE_ID}
        assert c.execute("update settings set value = '' where key = %s", (Keys.ENTRY_ID,)).rowcount == 0
