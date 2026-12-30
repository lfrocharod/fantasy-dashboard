"""League connections and setup."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request

from fantasy import season
from fantasy import settings_views as V
from fantasy.api.deps import DB, require_user, writable
from fantasy.api.schemas.common import Ok, Schema
from fantasy.api.schemas.home import (
    DraftConfig,
    DraftConfigUpdate,
    SeasonStart,
    UclSettings,
    UclSettingsUpdate,
)
from fantasy.core.store import get_document
from fantasy.leagues.ucl import question

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_user)])


@router.get("/ucl", response_model=UclSettings)
def get_ucl(session: DB) -> UclSettings:
    return V.ucl_settings(session)


@router.post("/ucl", response_model=Ok, dependencies=[Depends(writable)])
def save_ucl(body: UclSettingsUpdate, session: DB) -> Ok:
    try:
        V.update_ucl_settings(session, body)
    except ValueError as e:
        raise HTTPException(400, f"model parameters must be valid JSON: {e}") from e
    return Ok()


@router.get("/draft", response_model=DraftConfig)
def get_draft(session: DB, sport: Literal["nfl", "fpl", "nba"] = "nfl") -> DraftConfig:
    return V.draft_config(session, sport)


@router.post("/draft", response_model=Ok, dependencies=[Depends(writable)])
def save_draft(body: DraftConfigUpdate, session: DB) -> Ok:
    V.update_draft_config(session, body)
    return Ok()


@router.post("/season", response_model=Ok, dependencies=[Depends(writable)])
def start_season(body: SeasonStart, session: DB) -> Ok:
    """Pause a league, go on with its season, or begin the next one. Last season's
    rows are kept apart, not deleted."""
    try:
        if body.action == "start":
            season.start(session, body.sport, body.league_id, body.entry_id)
        else:
            (season.pause if body.action == "pause" else season.resume)(session, body.sport)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return Ok()


class TestQuestion(Schema):
    sent: datetime | None = None
    result: str | None = None  # what came of it, once a button was used


@router.get("/test-question", response_model=TestQuestion)
def test_question(session: DB) -> TestQuestion:
    d = get_document(session, question.TEST) or {}
    return TestQuestion(sent=d.get("sent"), result=question.test_result(d["answer"]) if d.get("answer") else None)


@router.post("/test-question", response_model=Ok, dependencies=[Depends(writable)])
def send_test_question(session: DB, request: Request) -> Ok:
    """A phone message with the same buttons as the one after a deadline."""
    host = request.headers.get("x-forwarded-host") or request.url.netloc
    question.remember_site(session, f"{request.headers.get('x-forwarded-proto') or request.url.scheme}://{host}")
    if not question.send_test(session):
        raise HTTPException(502, "the message couldn't be sent")
    return Ok()
