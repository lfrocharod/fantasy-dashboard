"""What a sync prints: never the league's name or id or a rival's name, and on
a GitHub runner, whose logs are public, no error text either."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from fantasy import cli
from fantasy.core import joblog
from fantasy.leagues.draft import sync as draft
from fantasy.leagues.nba import sync as nba

SRC = Path(cli.__file__).parent
PRIVATE = ("Sunday Sharks", "Rita Rival", "987654321", "hunter2")


class FakeDB:
    """Takes every write and remembers nothing."""

    def __getattr__(self, name: str) -> Any:
        return lambda *a, **k: None


def _clean(text: str) -> None:
    assert text
    assert [p for p in PRIVATE if p in text] == []


def test_the_nfl_sync_does_not_print_the_league(monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    from fantasy.leagues.nfl import espn_league, season

    settings = {"name": PRIVATE[0], "teams": 10, "scoring": "PPR", "roster": {}}
    meta = {"week": 16, "my_roster": [], "playoff_weeks": [16], "seeding_rule": "H2H"}
    monkeypatch.setattr(espn_league, "fetch_league", lambda *a: {})
    monkeypatch.setattr(espn_league, "parse_settings", lambda d: settings)
    monkeypatch.setattr(season, "build", lambda *a: ([], meta))
    monkeypatch.setattr(draft, "_store_nfl_league", lambda *a: None)
    cfg = {"league_id": PRIVATE[2], "espn_s2": "a", "swid": "b"}
    env = argparse.Namespace(web_crypto_key="")
    draft.build_board(FakeDB(), "nfl", cfg, env)  # type: ignore[arg-type]
    draft.sync_picks(FakeDB(), env, "nfl", cfg)  # type: ignore[arg-type]
    _clean(capsys.readouterr().out)


def test_the_nba_sync_does_not_print_the_league(capsys: pytest.CaptureFixture[str]) -> None:
    from test_nba import league_payload

    lg = league_payload()
    lg["settings"]["name"] = PRIVATE[0]
    lg["teams"] = [{"id": 1, "name": PRIVATE[1]}]
    nba.store(FakeDB(), lg, [], {"settings": {"proTeams": []}}, 2027, 1)  # type: ignore[arg-type]
    _clean(capsys.readouterr().out)


def _fail() -> int:
    """What a refused ESPN request and a lost database look like together."""
    try:
        raise OSError(f'connection to server at "{PRIVATE[3]}.example" failed')
    except OSError as e:
        raise httpx.ConnectError(f"https://espn.example/leagues/{PRIVATE[2]}") from e


def test_a_failure_on_github_says_what_and_where_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert not cli._run_isolated("NFL", _fail)
    got = capsys.readouterr()
    _clean(got.out + got.err)
    assert "ConnectError at" in got.err and "OSError at" in got.err
    assert "test_private_logs.py" in got.err  # enough to find the line
    assert joblog.reason(ValueError(PRIVATE[2])) == "ValueError (details withheld: public log)"


def test_an_uncaught_error_on_github_is_covered_too(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    import sys

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)  # restored afterwards
    joblog.install()
    try:
        _fail()
    except httpx.ConnectError as e:
        sys.excepthook(type(e), e, e.__traceback__)
    _clean(capsys.readouterr().err)


def test_the_home_log_keeps_the_details(monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert not cli._run_isolated("NFL", _fail)
    assert PRIVATE[2] in capsys.readouterr().err
    assert joblog.reason(ValueError("bad row")) == "bad row"


def test_no_sync_line_quotes_an_error_directly() -> None:
    """New log lines go through joblog.reason: {e} would be public on GitHub."""
    bad = [
        f"{f.relative_to(SRC)}:{i}"
        for part in ("draft", "fpl", "nfl", "nba")
        for f in (SRC / "leagues" / part).rglob("*.py")
        for i, line in enumerate(f.read_text().splitlines(), 1)
        if re.search(r"(print|_log|log|say)\(.*\{(e|ex|exc)(!r)?\}", line)
    ]
    assert bad == []
