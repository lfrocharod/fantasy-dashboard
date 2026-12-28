"""Your Champions League squad: confirm what you did in UEFA's app."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from fantasy.api.deps import DB, require_user, writable
from fantasy.api.schemas import ucl as S
from fantasy.api.schemas.common import Schema
from fantasy.leagues.ucl import team as T
from fantasy.leagues.ucl import views as V

router = APIRouter(prefix="/api/ucl/team", tags=["ucl"], dependencies=[Depends(require_user)])


class UclTeam(Schema):
    matchday: int
    bank: float
    squad: list[S.UclSquadRow]
    undo: str | None  # what an undo would take back


class UclTransfer(Schema):
    out: list[int] = Field(min_length=1, max_length=15)
    in_: list[int] = Field(min_length=1, max_length=15, alias="in")
    captain: int | None = None  # needed when the captain leaves
    chip: Literal["limitless", "wildcard"] | None = None
    bank: float | None = None  # as UEFA's app shows it; otherwise from today's prices


class UclLineup(Schema):
    starters: list[int] = Field(min_length=11, max_length=11)
    bench: list[int] = Field(min_length=4, max_length=4)
    captain: int
    in_play: bool = False  # changed between match days, not before the deadline


class UclCorrection(Schema):
    bank: float | None = None
    free_transfers: int | None = None


def _page(session: DB) -> UclTeam:
    matchday = T.current(session)
    return UclTeam(matchday=matchday, bank=T.load(session, matchday).bank, squad=V.my_squad(session, matchday),
                   undo=T.undoable(session, matchday))


@router.get("", response_model=UclTeam)
def my_team(session: DB) -> UclTeam:
    return _page(session)


@router.post("/transfer", response_model=UclTeam, dependencies=[Depends(writable)])
def confirm_transfer(body: UclTransfer, session: DB) -> UclTeam:
    try:
        T.transfer(session, body.out, body.in_, captain=body.captain, chip=body.chip, bank=body.bank)
    except T.TeamError as e:
        raise HTTPException(409, str(e)) from None
    return _page(session)


@router.post("/lineup", response_model=UclTeam, dependencies=[Depends(writable)])
def confirm_lineup(body: UclLineup, session: DB) -> UclTeam:
    try:
        T.set_lineup(session, body.starters, body.bench, body.captain, in_play=body.in_play)
    except T.TeamError as e:
        raise HTTPException(409, str(e)) from None
    return _page(session)


@router.post("/correct", response_model=UclTeam, dependencies=[Depends(writable)])
def correct_numbers(body: UclCorrection, session: DB) -> UclTeam:
    try:
        T.correct(session, bank=body.bank, free_transfers=body.free_transfers)
    except T.TeamError as e:
        raise HTTPException(409, str(e)) from None
    return _page(session)


@router.post("/undo", response_model=UclTeam, dependencies=[Depends(writable)])
def undo_change(session: DB) -> UclTeam:
    try:
        T.undo(session)
    except T.TeamError as e:
        raise HTTPException(409, str(e)) from None
    return _page(session)
