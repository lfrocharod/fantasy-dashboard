"""The cross-league command centre."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from fantasy import home, scheduled, season
from fantasy.api.deps import DB, require_user, writable
from fantasy.api.schemas.home import Freshness, HomeSummary, SyncNow
from fantasy.api.security import demo_mode

router = APIRouter(prefix="/api", tags=["home"], dependencies=[Depends(require_user)])


@router.get("/home", response_model=HomeSummary)
def home_summary(session: DB) -> HomeSummary:
    return home.summary(session, demo=demo_mode())


@router.get("/freshness", response_model=list[Freshness])
def freshness(session: DB) -> list[Freshness]:
    return home.data_age(session)


@router.post("/sync/{league}", response_model=SyncNow, dependencies=[Depends(writable)])
def sync_now(league: Literal["fpl", "nfl", "nba"], session: DB) -> SyncNow:
    """Update one league right away: the button on Home."""
    if season.resting(season.phases(session)[league]):
        raise HTTPException(409, "this season is over")
    session.close()  # a sync takes a while and has connections of its own
    return SyncNow(result=scheduled.sync_now(league))
