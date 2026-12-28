"""NBA predictions: saved in the gap before a matchup, graded in the next."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from fantasy.leagues.nba import grading as G
from fantasy.leagues.nba.league import ProTeam
from test_nba import player

DAY1 = datetime(2026, 10, 20, 23, tzinfo=UTC)
PERIODS = {1: (1, 2), 2: (3, 4), 3: (5, 6)}


def _pro() -> dict[int, ProTeam]:
    """Two teams that play each other every day at the same time."""
    days = range(1, 7)
    tips = {d: int((DAY1 + timedelta(days=d - 1)).timestamp() * 1000) for d in days}
    return {t: ProTeam(id=t, abbrev=f"T{t}", name="", games={d: (3 - t, True) for d in days}, tips=tips)
            for t in (1, 2)}


class FakeDB:
    """model_predictions and documents, with the real rules on graded rows."""

    def __init__(self) -> None:
        self.docs: dict[str, Any] = {}
        self.predicted: dict[tuple[int, str, str], float] = {}
        self.actual: dict[tuple[int, str], float] = {}

    def get_document(self, key: str) -> Any:
        return self.docs.get(key)

    def put_document(self, key: str, payload: Any) -> None:
        self.docs[key] = payload

    def put_predictions(self, _sport: str, rnd: int, model: str, values: Mapping[str, float]) -> None:
        self.predicted |= {(rnd, model, p): v for p, v in values.items() if (rnd, p) not in self.actual}

    def grade_predictions(self, _sport: str, rnd: int, actual: Mapping[str, float],
                          *, missing_scored_nothing: bool = True) -> int:
        assert not missing_scored_nothing
        new = {(rnd, p): v for p, v in actual.items() if (rnd, p) not in self.actual}
        self.actual |= new
        return len(new)


def test_only_the_quiet_gap_before_a_matchup_counts() -> None:
    def at(hours: float) -> int | None:
        return G.gap_before(PERIODS, _pro(), DAY1 + timedelta(hours=hours))

    assert at(-1) == 1  # before the season
    assert at(1) is None and at(23) is None  # matchup 1 is on, between its days too
    assert at(26) is None  # its last game is still being played
    assert at(29) == 2 and at(47) == 2
    assert at(48) is None  # matchup 2 has begun
    assert at(24 * 10) is None  # the season is over
    assert G.gap_before({**PERIODS, 4: (7, 8)}, _pro(), DAY1 + timedelta(days=6)) is None


def test_a_matchup_is_predicted_then_graded() -> None:
    db = FakeDB()
    star, hurt, gone = player("1", 40, ["PG"]), player("2", 20, ["PG"], injury="OUT"), player("3", 10, ["PG"])
    star.fppg_proj = 30
    for p in (star, hurt, gone):
        p.fppg_now, p.gp_now = 30.0, 10
    said = G.run(db, [star, hurt, gone], PERIODS, _pro(), DAY1 + timedelta(hours=30))  # type: ignore[arg-type]
    assert said and said.startswith("matchup 2: predictions saved for 3")
    # two games: he may sit the second one out
    assert db.predicted[(2, "app", "1")] == 76 and db.predicted[(2, "espn", "1")] == 57
    assert db.predicted[(2, "app", "2")] < 5  # out today, barely likelier tomorrow

    # nothing is touched while it's being played
    assert G.run(db, [star], PERIODS, _pro(), DAY1 + timedelta(hours=60)) is None  # type: ignore[arg-type]

    star.fppg_now, star.gp_now = 32.5, 12  # 390 in total, so 90 in the matchup
    said = G.run(db, [star, hurt], PERIODS, _pro(), DAY1 + timedelta(hours=78))  # type: ignore[arg-type]
    assert said and "matchup 2 graded" in said
    assert db.actual == {(2, "1"): 90, (2, "2"): 0}  # the third left ESPN's pool: not known, not zero


def test_a_missed_gap_leaves_a_matchup_ungraded() -> None:
    db = FakeDB()
    p = player("1", 40, ["PG"])
    G.run(db, [p], PERIODS, _pro(), DAY1 - timedelta(hours=1))  # type: ignore[arg-type]
    p.fppg_now, p.gp_now = 40, 4
    G.run(db, [p], PERIODS, _pro(), DAY1 + timedelta(hours=78))  # type: ignore[arg-type]
    assert db.actual == {}  # two matchups' points can't be told apart


def test_keeping_score_cannot_fail_the_sync(monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    from fantasy.leagues.nba import sync
    from test_nba import league_payload

    class AnyDB:
        def __getattr__(self, name: str) -> Any:
            return lambda *a, **k: None

    def broken(*_a: Any) -> None:
        raise ConnectionError("lost it")

    monkeypatch.setattr(sync.grading, "run", broken)
    lg = {**league_payload(), "teams": []}
    sync.store(AnyDB(), lg, [], {}, 2027, 1)  # type: ignore[arg-type]
    assert "predictions not saved (ConnectionError)" in capsys.readouterr().out


@pytest.mark.db
def test_the_real_tables_keep_and_grade(migrated_db: str) -> None:
    from fantasy.core.db import DB

    db = DB(migrated_db)
    try:
        a, b = player("1", 40, ["PG"]), player("2", 20, ["PG"])
        G.run(db, [a, b], PERIODS, _pro(), DAY1 + timedelta(hours=30))
        a.fppg_now, a.gp_now = 45, 2
        G.run(db, [a], PERIODS, _pro(), DAY1 + timedelta(hours=78))
        a.fppg = 99
        db.put_predictions("nba", 2, "app", {"1": 99})  # graded: final
        with db.conn() as c:
            got = c.execute("select ext_id, model, predicted, actual from model_predictions "
                            "where round = 2 order by 1, 2").fetchall()
        assert got == [("1", "app", 76, 90), ("1", "espn", 76, 90), ("2", "app", 38, None), ("2", "espn", 38, None)]
    finally:
        db.close()
