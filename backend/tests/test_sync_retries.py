"""The home sync outlives a lost connection: it waits for the network before it
starts, and gives a league that failed a second try."""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

from fantasy import cli

SCRIPT = Path(__file__).parents[2] / "infra" / "home" / "fantasy-run"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run(tmp_path: Path, mode: str, port: int, wait: int) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run the script in a throwaway checkout whose git, uv and flock only note
    that they were called."""
    script = tmp_path / "repo" / "infra" / "home" / "fantasy-run"
    script.parent.mkdir(parents=True)
    (tmp_path / "repo" / "backend").mkdir()
    shutil.copy(SCRIPT, script)
    calls = tmp_path / "calls"
    calls.touch()
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name in ("git", "uv", "flock", "nice"):
        (stubs / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{calls}"\n')
        (stubs / name).chmod(0o755)
    done = subprocess.run(
        ["bash", str(script), mode], capture_output=True, text=True, timeout=30, check=False,
        env={"PATH": f"{stubs}:{os.environ['PATH']}", "HOME": str(tmp_path),
             "DATABASE_URL": f"postgresql://user:hunter2@127.0.0.1:{port}/db?sslmode=require",
             "FANTASY_NETWORK_WAIT": str(wait), "FANTASY_NETWORK_POLL": "0.2"},
    )
    return done, calls.read_text()


def test_waits_for_the_connection_to_come_back(tmp_path: Path) -> None:
    port = _free_port()
    up_at: list[float] = []

    def come_back() -> None:
        time.sleep(1.5)
        up_at.append(time.monotonic())
        with socket.create_server(("127.0.0.1", port)) as server:
            server.settimeout(10)
            server.accept()[0].close()

    network = threading.Thread(target=come_back)
    network.start()
    done, calls = _run(tmp_path, "fast", port, wait=20)
    finished = time.monotonic()
    network.join()
    assert done.returncode == 0, done.stderr
    assert "sync all --mode fast" in calls
    assert finished > up_at[0]


def test_gives_up_without_starting_the_sync(tmp_path: Path) -> None:
    done, calls = _run(tmp_path, "fast", _free_port(), wait=1)
    assert done.returncode != 0
    assert calls == ""
    assert "can't reach the database" in done.stderr
    assert "hunter2" not in done.stdout + done.stderr


def test_the_live_check_never_waits(tmp_path: Path) -> None:
    done, calls = _run(tmp_path, "live", _free_port(), wait=20)
    assert done.returncode == 0
    assert "sync ucl --mode live" in calls


@pytest.mark.parametrize(("bad_tries", "code", "tries"), [(1, 0, 2), (9, 1, 2)])
def test_a_failed_league_gets_one_more_try(monkeypatch: pytest.MonkeyPatch, bad_tries: int, code: int,
                                           tries: int) -> None:
    ran: list[str] = []
    slept: list[float] = []

    def draft(lg: str, _args: argparse.Namespace) -> int:
        ran.append(lg)
        if lg == "nfl" and ran.count("nfl") <= bad_tries:
            raise ConnectionError("no route")
        return 0

    monkeypatch.delenv("FANTASY_LEAGUES", raising=False)
    monkeypatch.setattr(cli, "_sync_ucl", lambda _a: ran.append("ucl") or 0)
    monkeypatch.setattr(cli, "_sync_nba", lambda _a: ran.append("nba") or 0)
    monkeypatch.setattr(cli, "_sync_draft", draft)
    monkeypatch.setattr(cli.time, "sleep", slept.append)
    assert cli.cmd_sync(argparse.Namespace(league="all")) == code
    assert ran.count("nfl") == tries
    assert [ran.count(x) for x in ("ucl", "fpl", "nba")] == [1, 1, 1]  # the others ran once
    assert len(slept) == 1
