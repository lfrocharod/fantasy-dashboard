"""The Champions League pages in the knockout rounds: between two of them, and when
some of your clubs have no match."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from fantasy import home
from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core.store import put_document
from fantasy.leagues.ucl import views
from test_ucl_team import BENCH, MINE, XI, db, next_matchday  # noqa: F401


def matches(db: Session, md: int, *pairs: tuple[int, int], status: str = "upcoming") -> None:  # noqa: F811
    db.add_all(M.Fixture(uefa_match_id=100 * md + h, matchday=md, home_team_id=h, away_team_id=a, status=status,
                         kickoff=datetime.now(UTC) + timedelta(days=5 if status == "upcoming" else -5)) for h, a in pairs)
    db.commit()


def squad(db: Session, md: int) -> None:  # noqa: F811
    db.add_all(M.MySquad(matchday=md, player_id=i, is_starter=i in XI, is_captain=i == 31,
                         bench_order=0 if i in XI else 12 + BENCH.index(i)) for i in MINE)
    next_matchday(db, md)


def advice(md: int, **more: Any) -> dict[str, Any]:
    """The optimizer's document, with one transfer it counts already."""
    def row(i: int, xpts: float) -> dict[str, Any]:
        return {"playerId": i, "name": f"P{i}", "teamName": "Club", "position": "FWD", "price": 5.0, "xpts": xpts}
    men = [131 if i == 31 else i for i in XI]
    return {
        "generatedAt": "2027-04-01T00:00:00Z", "matchday": md, "horizon": 1, "bank": 0.0, "freeTransfers": 5,
        "formation": "4-4-2", "optimisedXpts": 50.0, "baselineXpts": 40.0, "bestXI": [row(i, 4.0) for i in men],
        "bench": [row(i, 1.0) for i in BENCH], "withTransfers": True,
        "transfers": [{"out": row(31, 0.0), "in": row(131, 6.0), "horizonGain": 6.0, "netGain": 6.0}], **more}


@pytest.mark.parametrize("current", [10, 11])  # UEFA may name the last matchday or the next one
def test_between_two_rounds_the_pages_say_so(db: Session, current: int) -> None:  # noqa: F811
    matches(db, 10, (1, 2), (3, 4), status="finished")
    squad(db, current)
    put_document(db, Docs.UCL_OPTIMIZER, advice(10))
    db.commit()
    said = views.undrawn(db)
    assert said and said.startswith("The matches of matchday 11 (round of 16) aren't known yet.")
    over, page = views.overview(db), views.optimizer_page(db)
    assert over.waiting == page.waiting == said and over.has_squad and not over.cards and not over.checklist
    assert not page.available and page.output is None
    ucl = home.summary(db).ucl
    assert ucl and ucl.waiting

    matches(db, 11, (1, 5), (2, 6))
    assert views.undrawn(db) is None


def test_no_waiting_in_the_league_phase_or_after_the_final(db: Session) -> None:  # noqa: F811
    matches(db, 7, (1, 2), status="finished")
    assert views.undrawn(db) is None  # matchday 8 is missing, but there's no draw before it
    next_matchday(db, 17)
    matches(db, 17, (1, 2), status="finished")
    assert views.undrawn(db) is None


def test_the_pages_count_the_suggested_transfers(db: Session) -> None:  # noqa: F811
    squad(db, 13)
    matches(db, 13, (1, 2), (3, 4))
    put_document(db, Docs.UCL_OPTIMIZER, advice(13))
    db.commit()
    page = views.overview(db)
    assert page.cards and page.cards.with_transfers and page.cards.proj_total == 50.0
    idle = {p.name for p in page.squad if p.is_starter and p.team_id > 4}
    said = next(c.text for c in page.checklist if "without a match" in c.text)
    assert idle and said.startswith(f"{len(idle)} starter(s) without a match") and all(name in said for name in idle)
    # clubs without a match are left out of the lists, your own players never
    assert {t.team for t in views.teams_page(db).teams} == {"Club 1", "Club 2", "Club 3", "Club 4"}
    starts = views.starts_page(db)
    assert len(starts.squad) == 15 and all(p.team_id <= 4 for p in starts.doubts)
    assert views.fixtures_page(db).matchdays == [13]

    put_document(db, Docs.UCL_OPTIMIZER, advice(14))  # already about the next matchday: not this one's team
    db.commit()
    page = views.overview(db)
    assert page.cards and not page.cards.with_transfers and page.cards.proj_total != 50.0
