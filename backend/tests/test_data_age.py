"""Every league's pages say how old their data is."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from fantasy import home, season


@pytest.fixture(autouse=True)
def _all_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(season, "phases", lambda *_: dict.fromkeys(season.LEAGUES, "active"))
    monkeypatch.setattr(season, "by_hand", lambda *_: set())
    monkeypatch.setattr(home, "_pace", lambda *_: None)


def test_each_league_reports_its_own_age() -> None:
    now = datetime.now(UTC)
    boards = {"fpl": now - timedelta(minutes=20), "nfl": now - timedelta(hours=30)}  # no NBA sync yet
    session = SimpleNamespace(
        scalar=lambda _q: now - timedelta(hours=1),
        execute=lambda _q: SimpleNamespace(tuples=lambda: boards.items()),
    )
    ages = {f.league: f for f in home.data_age(session)}  # type: ignore[arg-type]
    assert {k: f.stale for k, f in ages.items()} == {"UCL": False, "FPL": False, "NFL": True, "NBA": False}
    assert ages["FPL"].updated_at == boards["fpl"].isoformat()
    assert ages["NBA"].updated_at is None


def test_a_source_that_went_quiet_is_named() -> None:
    now = datetime.now(UTC)

    def notes(form_age: timedelta, model_age: timedelta) -> dict[str, str | None]:
        def scalar(query: object) -> datetime:
            table = str(query)
            return now - (form_age if "player_form" in table else model_age if "model_predictions" in table
                          else timedelta(minutes=5))

        session = SimpleNamespace(scalar=scalar, execute=lambda _q: SimpleNamespace(tuples=lambda: []))
        return {f.league: f.note for f in home.data_age(session)}  # type: ignore[arg-type]

    assert set(notes(timedelta(hours=3), timedelta(days=5)).values()) == {None}
    old = notes(timedelta(days=60), timedelta(days=9))
    then = now - timedelta(days=60)
    assert old["UCL"] == (f"Recent form and chance quality are from {then.day} {then:%B}: "
                          "Understat has stopped answering.")
    assert old["FPL"] and "learned model" in old["FPL"]
    assert old["NFL"] is None and old["NBA"] is None
