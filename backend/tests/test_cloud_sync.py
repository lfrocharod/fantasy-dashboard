"""The cloud sync's safety: off by default, secrets kept to the steps and the
branch that need them, nothing private in its output, and a database login that
can do that job and no more."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
import yaml

from fantasy.core.db import DB

ROOT = Path(__file__).parents[2]
FLOWS = ROOT / ".github" / "workflows"
FLOW: dict[Any, Any] = yaml.safe_load((FLOWS / "cloud-sync.yml").read_text())
JOB: dict[str, Any] = FLOW["jobs"]["sync"]
GATE: dict[str, Any] = FLOW["jobs"]["gate"]
STEPS: list[dict[str, Any]] = JOB["steps"]


def test_it_is_off_until_switched_on_and_runs_on_main_only() -> None:
    assert GATE["if"] == "vars.CLOUD_SYNC == '1' && github.ref == 'refs/heads/main'"
    assert JOB["needs"] == "gate" and JOB["if"] == "needs.gate.outputs.due == '1'"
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
    assert job["if"] == GATE["if"] and job["environment"] == JOB["environment"]
    assert all(flow[k] == FLOW[k] for k in ("permissions", "concurrency"))
    assert set(flow[True]) == {"schedule", "workflow_dispatch"}
    assert "secrets." not in str({k: v for k, v in job.items() if k != "steps"})
    given = {s.get("name"): re.findall(r"secrets\.(\w+)", str(s)) for s in job["steps"]}
    assert {k: v for k, v in given.items() if v} == {"Predict and sync FPL": ["DATABASE_URL", "WEB_CRYPTO_KEY"]}


# ---- three tries an hour, about one sync --------------------------------------------------


def _try(tmp_path: Path, runs: list[tuple[float, str]] | None, event: str = "schedule") -> dict[str, str]:
    """What the gate says, given past runs as (minutes ago, how their sync job
    ended). None: GitHub doesn't answer."""
    def ago(minutes: float) -> str:
        return (datetime.now(UTC) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # a run whose sync was skipped is a success to GitHub
    listed = [{"id": i, "updated_at": ago(m), "conclusion": "success" if end == "skipped" else end}
              for i, (m, end) in enumerate(runs or [])]
    (tmp_path / "runs").write_text(json.dumps({"workflow_runs": listed}))
    for i, (m, end) in enumerate(runs or []):
        (tmp_path / f"jobs{i}").write_text(json.dumps({"jobs": [
            {"name": "gate", "conclusion": "success", "completed_at": ago(m)},
            {"name": "sync", "conclusion": end, "completed_at": ago(m)}]}))
    (tmp_path / "gh").write_text(f"""#!/bin/bash
{"exit 1" if runs is None else ""}
case "$2" in
  */workflows/cloud-sync.yml/runs*) f=runs ;;
  */jobs) f=${{2%/jobs}}; f=jobs${{f##*/}} ;;
esac
exec jq -r "$4" "{tmp_path}/$f"
""")
    (tmp_path / "gh").chmod(0o755)
    out = tmp_path / "output"
    out.write_text("")
    subprocess.run(["bash", "-e", "-c", GATE["steps"][0]["run"]], check=True, capture_output=True, env={
        "PATH": f"{tmp_path}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out),
        "GITHUB_REPOSITORY": "o/r", "GITHUB_EVENT_NAME": event})
    return dict(line.split("=") for line in out.read_text().splitlines())


@pytest.mark.parametrize(("runs", "due"), [
    ([], "1"),
    ([(20, "success")], "0"),
    ([(44, "success")], "0"),
    ([(46, "success")], "1"),
    ([(20, "failure")], "1"),  # a failure isn't a sync
    ([(20, "cancelled")], "1"),
    ([(20, "failure"), (30, "success")], "0"),
    # tries that ended at the gate don't hold back the next one
    ([(20, "skipped"), (40, "skipped"), (60, "success")], "1"),
    ([(20, "skipped"), (40, "success")], "0"),
    (None, "1"),  # GitHub doesn't answer: better one sync too many
])
def test_a_try_ends_early_only_after_a_recent_sync(
    tmp_path: Path, runs: list[tuple[float, str]] | None, due: str,
) -> None:
    assert _try(tmp_path, runs)["due"] == due


def test_a_sync_started_by_hand_always_runs(tmp_path: Path) -> None:
    assert _try(tmp_path, [(5, "success")], event="workflow_dispatch")["due"] == "1"


@pytest.mark.parametrize(("runs", "failing"), [
    ([], "0"),
    ([(20, "failure")], "1"),
    ([(20, "skipped"), (40, "failure")], "1"),
    ([(20, "success"), (40, "failure")], "0"),
    ([(200, "failure")], "0"),  # long ago: tell it again
    (None, "0"),
])
def test_a_row_of_failures_alerts_once(tmp_path: Path, runs: list[tuple[float, str]] | None, failing: str) -> None:
    assert _try(tmp_path, runs)["failing"] == failing
    alert = next(s for s in STEPS if s.get("name") == "Alert")
    assert alert["if"] == "(failure() || cancelled()) && needs.gate.outputs.failing != '1'"


def test_the_gate_holds_no_secret_and_only_reads_runs() -> None:
    assert GATE["permissions"] == {"actions": "read"}
    assert "secrets." not in str(GATE) and "environment" not in GATE and "uses" not in str(GATE["steps"])
    assert not any("check in" in s.get("name", "").lower() for s in GATE["steps"])  # a skipped try is no sync


def test_tries_are_off_peak_and_within_the_day() -> None:
    minutes, hours, *rest = FLOW[True]["schedule"][0]["cron"].split()
    assert rest == ["*", "*", "*"] and len(FLOW[True]["schedule"]) == 1
    assert [int(m) for m in minutes.split(",")] == [13, 33, 53]
    utc = {h for part in hours.split(",") for a, b in [part.split("-")] for h in range(int(a), int(b) + 1)}
    assert {(h - 6) % 24 for h in utc} == set(range(5, 23))  # Mexico City


# ---- the home machine fills in ---------------------------------------------------------------


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[str, float]], list[tuple[str, bool]]]:
    from fantasy import cli

    ran: list[tuple[str, bool]] = []
    monkeypatch.setenv("FANTASY_LEAGUES", "ucl")
    monkeypatch.setattr(cli, "_predict_fpl", lambda: 0)
    monkeypatch.setattr(
        cli, "sync_league", lambda lg, args: ran.append((lg, getattr(args, "min_age", None) is not None)) or True)

    def go(ages: dict[str, float]) -> list[tuple[str, bool]]:
        monkeypatch.setattr(DB, "board_ages", lambda _self: ages)
        monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/x")
        ran.clear()
        assert cli.main(["sync", "all"]) == 0
        return ran

    return go


def test_the_home_machine_fills_in_only_what_is_old(home: Callable[..., list[tuple[str, bool]]]) -> None:
    assert home({"fpl": 0.5, "nfl": 1.9, "nba": 2.0}) == [("ucl", False)]
    assert home({"fpl": 0.5, "nfl": 2.1, "nba": 9.0}) == [("ucl", False), ("nfl", True), ("nba", True)]
    assert home({}) == [("ucl", False)]  # no data: not in use


def test_github_never_fills_in(home: Callable[..., list[tuple[str, bool]]], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FANTASY_LEAGUES", "fpl,nfl,nba")
    assert home({"ucl": 99.0, "fpl": 99.0}) == [("fpl", False), ("nfl", False), ("nba", False)]


def test_the_home_machine_also_sends_the_message_of_the_other_leagues(
    home: Callable[..., list[tuple[str, bool]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from fantasy import daily

    asked: list[list[str]] = []
    monkeypatch.setattr(daily, "send", lambda leagues: asked.append(list(leagues)) or "")
    home({"fpl": 0.5})
    assert asked == [["ucl"], ["fpl", "nfl", "nba"]]  # the second as GitHub asks for it: sent once
    monkeypatch.setenv("FANTASY_LEAGUES", "fpl,nfl,nba")
    home({})
    assert asked[2:] == [["fpl", "nfl", "nba"]]


def test_not_knowing_the_ages_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    from fantasy import cli

    def broken(*_: Any) -> int:
        raise ConnectionError("no route")

    monkeypatch.setenv("FANTASY_LEAGUES", "ucl")
    monkeypatch.setattr(cli, "_predict_fpl", lambda: 0)
    monkeypatch.setattr(cli, "sync_league", lambda *_: True)
    monkeypatch.setattr(cli, "_overdue", broken)
    assert cli.main(["sync", "all"]) == 1


@pytest.mark.db
def test_two_syncs_of_a_league_never_overlap(sync_login: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the cloud's own login, which needs no extra right for this."""
    from fantasy import cli
    from fantasy.leagues.draft import sync
    from fantasy.leagues.draft.types import DraftRow

    synced: list[str] = []
    monkeypatch.setenv("DATABASE_URL", sync_login)
    monkeypatch.setattr(sync, "build_board", lambda _db, sport, *_: synced.append(sport))
    monkeypatch.setattr(sync, "sync_picks", lambda *_: None)
    db = DB(sync_login)
    args = argparse.Namespace(min_age=cli.BACKUP_AFTER)

    def age(hours: int) -> None:
        db.replace_draft_players("fpl", [DraftRow("fpl", "7", "P")])
        with db.conn() as c:
            c.execute("update draft_players set updated_at = now() - %s * interval '1 hour'", (hours,))

    try:
        age(3)
        assert db.board_ages()["fpl"] == pytest.approx(3, abs=0.1)
        with db.sync_lock("fpl"):
            with db.sync_lock("fpl", wait=1) as held:
                assert held is False
            with db.sync_lock("nfl", wait=1) as held:
                assert held is True  # another league isn't held up
        with db.sync_lock("fpl", wait=1) as held:
            assert held is True  # let go afterwards
        cli._sync_draft("fpl", args)
        assert synced == ["fpl"]  # old, and nobody else at it
        age(0)  # the other sync finished while this one waited
        cli._sync_draft("fpl", args)
        assert synced == ["fpl"]
        cli._sync_draft("fpl", argparse.Namespace())  # GitHub's own sync always runs
        assert synced == ["fpl", "fpl"]
    finally:
        db.close()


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
    monkeypatch.setattr(cli, "sync_league", lambda lg, args: ran.append(lg) or True)
    monkeypatch.setattr(cli, "_predict_fpl", lambda: ran.append("model") or 0)
    monkeypatch.setattr(cli, "_overdue", lambda *_: 0)
    monkeypatch.setenv("FANTASY_LEAGUES", "ucl")
    assert cli.main(["sync", "all"]) == 0 and ran == ["ucl", "model"]
    ran.clear()
    monkeypatch.setenv("FANTASY_LEAGUES", "fpl,nfl,nba")
    assert cli.main(["sync", "all"]) == 0 and ran == ["fpl", "nfl", "nba"]


@pytest.mark.db
def test_the_board_uses_what_the_model_stored_on_the_home_machine(
    migrated_db: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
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
