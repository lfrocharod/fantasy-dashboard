"""The cloud sync's safety: off by default, secrets kept to the steps and the
branch that need them, nothing private in its output, and a database login that
can do that job and no more."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
import yaml

ROOT = Path(__file__).parents[2]
FLOWS = ROOT / ".github" / "workflows"
FLOW: dict[Any, Any] = yaml.safe_load((FLOWS / "cloud-sync.yml").read_text())
JOB: dict[str, Any] = FLOW["jobs"]["sync"]
STEPS: list[dict[str, Any]] = JOB["steps"]


def test_it_is_off_until_switched_on_and_runs_on_main_only() -> None:
    assert JOB["if"] == "vars.CLOUD_SYNC == '1' && github.ref == 'refs/heads/main'"
    assert set(FLOW[True]) == {"schedule", "workflow_dispatch"}  # YAML reads `on` as true
    assert JOB["environment"] == "cloud-sync"
    assert FLOW["permissions"] == {"contents": "read"}
    assert FLOW["concurrency"] == {"group": "cloud-sync", "cancel-in-progress": False}


def test_secrets_reach_only_the_steps_that_use_them() -> None:
    assert "secrets." not in str({k: v for k, v in JOB.items() if k != "steps"})
    given = {s.get("name"): re.findall(r"secrets\.(\w+)", str(s)) for s in STEPS}
    assert {k: v for k, v in given.items() if v} == {
        "Sync": ["DATABASE_URL", "WEB_CRYPTO_KEY", "NTFY_TOPIC"],
        "Check in": ["HEALTHCHECK_URL"],
        "Alert": ["NTFY_TOPIC"],
    }
    names = [s.get("name", "") for s in STEPS]
    assert names.index("Install exactly what the lockfile pins") < names.index("Sync")


def test_the_fpl_model_runs_by_the_same_rules() -> None:
    flow = yaml.safe_load((FLOWS / "fpl-model.yml").read_text())
    job = flow["jobs"]["predict"]
    assert all(job[k] == JOB[k] for k in ("if", "environment"))
    assert all(flow[k] == FLOW[k] for k in ("permissions", "concurrency"))
    assert set(flow[True]) == {"schedule", "workflow_dispatch"}
    assert "secrets." not in str({k: v for k, v in job.items() if k != "steps"})
    given = {s.get("name"): re.findall(r"secrets\.(\w+)", str(s)) for s in job["steps"]}
    assert {k: v for k, v in given.items() if v} == {"Predict and sync FPL": ["DATABASE_URL", "WEB_CRYPTO_KEY"]}


def test_workflows_are_pinned_and_closed_to_forks() -> None:
    for f in FLOWS.glob("*.yml"):
        text = f.read_text()
        assert "pull_request_target" not in text
        uses = re.findall(r"uses: *(\S+)", text)
        assert uses and all(re.search(r"@[0-9a-f]{40}$", u) for u in uses), f.name


@pytest.mark.parametrize(("step", "var"), [("Check in", "HEALTHCHECK_URL"), ("Alert", "NTFY_TOPIC")])
@pytest.mark.parametrize("works", [True, False])
def test_messages_never_print_where_they_go(tmp_path: Path, step: str, var: str, works: bool) -> None:
    script = next(s["run"] for s in STEPS if s.get("name") == step)
    calls = tmp_path / "calls"
    (tmp_path / "curl").write_text(
        f'#!/bin/sh\n{{ echo "args $*"; cat; }} >> "{calls}"\ncat "{calls}" >&2\nexit {0 if works else 6}\n')
    (tmp_path / "curl").chmod(0o755)

    def run(value: str) -> str:
        done = subprocess.run(["bash", "-e", "-c", script], capture_output=True, text=True, check=True,
                              env={"PATH": f"{tmp_path}:{os.environ['PATH']}", var: value})
        return done.stdout + done.stderr

    assert run("") == "" and not calls.exists()  # unset: skipped, and still a success
    out = run("hush-hush")
    args, url = calls.read_text().splitlines()[:2]
    assert "hush-hush" in url and "hush-hush" not in args and "hush-hush" not in out
    assert bool(out) is not works  # a failed delivery says so, without failing the job


def test_the_home_machine_keeps_the_model_when_fpl_syncs_elsewhere(monkeypatch: pytest.MonkeyPatch) -> None:
    from fantasy import cli

    ran: list[str] = []
    monkeypatch.setattr(cli, "_sync_league", lambda lg, args: ran.append(lg) or True)
    monkeypatch.setattr(cli, "_predict_fpl", lambda: ran.append("model") or 0)
    monkeypatch.setenv("FANTASY_LEAGUES", "ucl")
    assert cli.main(["sync", "all"]) == 0 and ran == ["ucl", "model"]
    ran.clear()
    monkeypatch.setenv("FANTASY_LEAGUES", "fpl,nfl,nba")
    assert cli.main(["sync", "all"]) == 0 and ran == ["fpl", "nfl", "nba"]


@pytest.mark.db
def test_the_board_uses_what_the_model_stored_on_the_home_machine(
    migrated_db: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fantasy.core.db import DB
    from fantasy.leagues.draft import sync
    from fantasy.leagues.draft.types import DraftRow
    from fantasy.leagues.fpl import board, league

    given: dict[int, dict[str, float]] = {}

    def build(*_: Any, learned: dict[int, dict[str, float]], **__: Any) -> list[DraftRow]:
        given.update(learned)
        return [DraftRow("fpl", "7", "P", primary_pos="MID", proj_points=5.0, raw={"own_next": 4.0})]

    events = {"current": 1, "next": 2, "data": [{"id": 1, "finished": True}, {"id": 2, "finished": False}]}
    monkeypatch.setattr(board, "bootstrap", lambda: {"events": events})
    monkeypatch.setattr(board, "build", build)
    monkeypatch.setattr(league, "_get", lambda *_: {"elements": {"7": {"stats": {"total_points": 9}}}})
    monkeypatch.setattr(sync, "_fpl_model", lambda *_: None)  # a cloud runner has no trained model
    db = DB(migrated_db)
    try:
        for gw in (1, 2, 3):
            db.put_predictions("fpl", gw, "ml", {"7": 6.0})
        sync.build_board(db, "fpl", {})
        assert given == {2: {"7": 6.0}, 3: {"7": 6.0}}
        # the board's own number and the one shown, to be graded like the model's
        assert db.predictions("fpl", "structural", 1) == {2: {"7": 4.0}}
        assert db.predictions("fpl", "shown", 1) == {2: {"7": 5.0}}
        assert db.ungraded_rounds("fpl", 4) == [2, 3]  # gameweek 1 is over
    finally:
        db.close()


# ---- the database login --------------------------------------------------------------------


@pytest.fixture
def sync_login(migrated_db: str) -> Iterator[str]:
    sql = (ROOT / "infra" / "database" / "sync-role.sql").read_text()
    with psycopg.connect(migrated_db, autocommit=True) as c:
        c.execute("insert into settings (key, value) values ('ucl.uefa_token_enc', 'x'), ('draft.nba.league_id', '1')")
        c.execute(sql.replace("CHANGE_ME", "test-only"))  # type: ignore[arg-type]
    u = urlsplit(migrated_db)
    try:
        yield urlunsplit(u._replace(netloc=f"fantasy_sync:test-only@{u.hostname}:{u.port or 5432}"))
    finally:
        undo = [x.removeprefix("--   ") for x in sql.splitlines() if x.startswith("--   ")]
        with psycopg.connect(migrated_db, autocommit=True) as c:
            for line in undo:  # the documented way to remove it works too
                c.execute(line)  # type: ignore[arg-type]


@pytest.mark.db
def test_the_login_can_do_every_write_the_syncs_do(sync_login: str) -> None:
    from fantasy.core.db import DB
    from fantasy.leagues.nba import sync as nba
    from test_nba import league_payload

    lg = league_payload()
    lg["teams"] = [{"id": 1, "name": "One"}, {"id": 2, "name": "Two"}]
    db = DB(sync_login)
    try:
        for _ in range(2):  # the second time replaces and updates what's there
            nba.store(db, lg, [], {"settings": {"proTeams": []}}, 2027, 1)
            db.set_setting("draft.nfl.teams", "10")
            db.put_predictions("fpl", 1, "structural", {"1": 2.0})
            db.replace_draft_picks("fpl", [{"overall": 1, "player_ext_id": "1"}], source="fpl")
            db.put_document("fpl.live", {"gw": 1})
            db.put_document("fpl.live", None)
        assert db.ungraded_rounds("fpl", 2) == [1]
        assert db.grade_predictions("fpl", 1, {"1": 3.0}) == 1
        assert db.get_settings(["draft.nfl.teams", "ucl.uefa_token_enc"]) == {"draft.nfl.teams": "10"}
    finally:
        db.close()


@pytest.mark.db
def test_the_login_can_send_the_daily_message(sync_login: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from fantasy import daily
    from fantasy.core import database, notify

    monkeypatch.setenv("DATABASE_URL", sync_login)
    monkeypatch.setenv("NTFY_TOPIC", "a-topic")
    monkeypatch.setattr(notify, "notify", lambda *_, **__: True)
    synced, noon = ["fpl", "nfl", "nba"], datetime(2027, 1, 5, 18, tzinfo=UTC)
    database.engine.cache_clear()
    database.session_factory.cache_clear()
    try:
        assert daily.send(synced, noon) == "daily message: nothing to do"  # it may read each league
        monkeypatch.setitem(daily.LEAGUES, "fpl", lambda *_: [daily.Line("Something")])
        assert daily.send(synced, noon) == "daily message: sent, 1 thing to do"
        assert daily.send(synced, noon) == "daily message: nothing new to do"  # and remember it
    finally:
        database.engine().dispose()


@pytest.mark.db
@pytest.mark.parametrize("sql", [
    "select 1 from players",
    "delete from settings",
    "delete from advice_log",
    "insert into settings (key, value) values ('ucl.league_id', '9')",
    "drop table draft_players",
    "create table mine (a int)",
])
def test_the_login_can_do_nothing_else(sync_login: str, sql: str) -> None:
    with psycopg.connect(sync_login) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute(sql)  # type: ignore[arg-type]


@pytest.mark.db
def test_the_app_still_reads_every_setting(sync_login: str, migrated_db: str) -> None:
    with psycopg.connect(migrated_db) as c:
        assert c.execute("select count(*) from settings where key like 'ucl.%'").fetchone() == (1,)
