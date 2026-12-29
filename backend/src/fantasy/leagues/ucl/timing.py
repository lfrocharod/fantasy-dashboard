"""When the Champions League is due for an update, on a host that keeps no files.

  quiet days                                            once a day, in the morning
  from a day before the deadline to the last whistle    once an hour
  from 90 minutes before the deadline (team sheets
  come out about 75 minutes before kickoff)             every 15 minutes
  from 80 minutes before each day's first kickoff       every 15 minutes
  while a match is on                                   every 15 minutes

`every` is pure; `pace` reads the deadline and the kickoffs from the database.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from fantasy.core import models as M
from fantasy.leagues.ucl.live_window import AFTER_KICKOFF, in_live_window

QUIET, NEAR, CLOSE = timedelta(days=1), timedelta(hours=1), timedelta(minutes=15)
DAY_BEFORE = timedelta(hours=24)
TEAM_SHEETS = timedelta(minutes=90)  # before the deadline
DAY_SHEETS = timedelta(minutes=80)  # before the first kickoff of each match day


def every(now: datetime, deadline: datetime | None, kickoffs: Iterable[datetime]) -> timedelta:
    """How far apart updates may be. `kickoffs` are those of the current matchday,
    the one `deadline` belongs to."""
    kos = sorted(kickoffs)
    firsts = {k.date(): k for k in reversed(kos)}.values()
    if (in_live_window(kos, now) or (deadline and deadline - TEAM_SHEETS <= now <= deadline)
            or any(k - DAY_SHEETS <= now <= k for k in firsts)):
        return CLOSE
    starts = deadline or (kos[0] if kos else None)
    if starts and starts - DAY_BEFORE <= now <= (kos[-1] if kos else starts) + AFTER_KICKOFF:
        return NEAR
    return QUIET


def pace(session: Session, now: datetime) -> tuple[timedelta, datetime | None]:
    """How far apart updates may be right now, and on a quiet day when they become
    hourly, if the next deadline is known."""
    league = session.get(M.League, "ucl")
    if league is None or league.current_round is None:
        return QUIET, None
    kickoffs = [k for k in session.scalars(select(M.Fixture.kickoff).where(M.Fixture.matchday == league.current_round)) if k]
    gap = every(now, league.deadline, kickoffs)
    starts = league.deadline or min(kickoffs, default=None)
    return gap, starts - DAY_BEFORE if gap == QUIET and starts and starts - DAY_BEFORE > now else None
