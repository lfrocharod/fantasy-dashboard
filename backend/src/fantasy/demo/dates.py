"""Keep the demo's dates ahead of today, so nobody has to load it again.

The demo stands still in one week of each season. The NFL and NBA pages go by the
week they're in, but the Champions League deadline and the FPL waivers are compared
with today. Once one of them has passed it moves on, the Champions League one by
whole weeks together with its match times. The first page a visitor opens asks for
it (api/routers/auth.py); nothing is scheduled.
"""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core.store import get_document, put_document

log = logging.getLogger(__name__)
LEAGUE = "Demo Draft League"  # the FPL league's name, only in the demo's own database
WEEK = timedelta(weeks=1)


def keep_ahead(session: Session, now: datetime | None = None) -> bool:
    """Move what has passed. True when something did."""
    now = now or datetime.now(UTC)
    if not _passed(session, now):
        return False
    # two visitors at once: the second waits here, and finds nothing left to move
    demo = session.scalar(select(M.League.name).where(M.League.sport == "fpl").with_for_update())
    if demo != LEAGUE:
        session.rollback()
        return False
    moved = _passed(session, now)
    if "ucl" in moved:
        ahead = math.ceil((now + WEEK - moved["ucl"]) / WEEK) * WEEK
        session.execute(update(M.League).where(M.League.sport == "ucl").values(deadline=M.League.deadline + ahead))
        session.execute(update(M.Fixture).values(kickoff=M.Fixture.kickoff + ahead))
    if "fpl" in moved:
        doc = get_document(session, Docs.FPL_WAIVERS)
        days = timedelta(days=math.ceil((now - moved["fpl"]) / timedelta(days=1)) + 1)
        put_document(session, Docs.FPL_WAIVERS, {
            **doc, **{k: (datetime.fromisoformat(doc[k]) + days).isoformat() for k in ("waivers_at", "deadline")}})
    session.commit()
    return bool(moved)


def _passed(session: Session, now: datetime) -> dict[str, datetime]:
    waivers = get_document(session, Docs.FPL_WAIVERS) or {}
    at = {"ucl": session.scalar(select(M.League.deadline).where(M.League.sport == "ucl")),
          "fpl": datetime.fromisoformat(waivers["waivers_at"]) if waivers else None}
    return {league: t for league, t in at.items() if t is not None and t <= now}


def on_visit() -> None:
    """Never raises: a demo with old dates is better than none."""
    from fantasy.core.database import session_factory

    try:
        with session_factory()() as session:
            keep_ahead(session)
    except Exception as e:  # noqa: BLE001
        log.warning("the demo's dates weren't moved (%s)", type(e).__name__)
