"""Every league's pages say how old their data is."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fantasy import home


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
