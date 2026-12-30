"""Your Champions League squad: confirm what you did in UEFA's app."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import select

from fantasy.api.deps import DB, require_user, writable
from fantasy.api.schemas import ucl as S
from fantasy.api.schemas.common import Schema
from fantasy.core import models as M
from fantasy.leagues.ucl import pipeline, question, rules
from fantasy.leagues.ucl import team as T
from fantasy.leagues.ucl import views as V

router = APIRouter(prefix="/api/ucl/team", tags=["ucl"], dependencies=[Depends(require_user)])


Chip = Literal["limitless", "wildcard"]


class UclTeam(Schema):
    matchday: int  # the one a transfer made now counts for
    bank: float
    free_transfers: int | None  # None: unlimited
    chips: dict[str, int]  # the matchday you played each one
    confirmed: bool  # false: the app has never heard from you that this is right
    squad: list[S.UclSquadRow]
    undo: str | None  # what an undo would take back
    # while the matchday before that one is being played: its number and its squad,
    # which is the one whose line-up can still change
    playing: int | None
    playing_squad: list[S.UclSquadRow]


class UclMarketPlayer(Schema):
    id: int
    name: str
    team: str
    position: S.Position
    price: float


class UclNewSquad(Schema):
    players: list[int] = Field(min_length=15, max_length=15)
    captain: int
    bank: float | None = None


class UclTransfer(Schema):
    out: list[int] = Field(min_length=1, max_length=15)
    in_: list[int] = Field(min_length=1, max_length=15, alias="in")
    captain: int | None = None  # needed when the captain leaves
    chip: Chip | None = None
    bank: float | None = None  # as UEFA's app shows it; otherwise from today's prices
    late: bool = False  # made before the deadline, confirmed after it


class UclLineup(Schema):
    starters: list[int] = Field(min_length=11, max_length=11)
    bench: list[int] = Field(min_length=4, max_length=4)
    captain: int
    in_play: bool = False  # changed between match days, not before the deadline


class UclCorrection(Schema):
    bank: float | None = None
    free_transfers: int | None = None
    chips: dict[Chip, int | None] | None = None  # None: still to play
    confirm: bool = False  # the squad is right as well


class UclSwap(Schema):
    out: int
    out_name: str
    in_: int = Field(alias="in")
    in_name: str


class UclQuestion(Schema):
    """Did you make the suggested transfers?"""

    matchday: int
    swaps: list[UclSwap]
    captain: str  # with the suggested line-up


class UclAnswered(Schema):
    """What came of the last answer, as the phone's message said it."""

    title: str
    text: str
    at: datetime


class UclAnswer(Schema):
    out: list[int] = Field(max_length=15)  # nobody: the squad stays as it is
    in_: list[int] = Field(max_length=15, alias="in")
    lineup: bool  # also the suggested line-up and captain


def _page(session: DB) -> UclTeam:
    now, coming = T.current(session), T.open_matchday(session)
    return UclTeam(
        matchday=coming, bank=T.planned(session, coming).bank,
        free_transfers=None if coming in rules.UNLIMITED else T.free_transfers(session, coming)[0],
        chips=T.chips(session), confirmed=T.confirmed(session),
        squad=V.my_squad(session, coming), undo=T.undoable(session),
        playing=now if now != coming else None,
        playing_squad=V.my_squad(session, now) if now != coming else [],
    )


def _change(session: DB, change: Callable[[], object]) -> UclTeam:
    """Save it, and have the advice follow. If only the advice fails, the change
    stands, and the next update puts the advice right."""
    try:
        change()
    except T.TeamError as e:
        session.rollback()
        raise HTTPException(409, str(e)) from None
    try:
        pipeline.replan()
    except Exception as e:  # noqa: BLE001
        print(f"[fantasy] Champions League advice after a change: {type(e).__name__}", flush=True)
    session.expire_all()
    return _page(session)


@router.get("", response_model=UclTeam)
def my_team(session: DB) -> UclTeam:
    return _page(session)


@router.get("/market", response_model=list[UclMarketPlayer])
def market(session: DB) -> list[UclMarketPlayer]:
    """Everyone in the game, to choose from."""
    rows = session.execute(
        select(M.Player.uefa_player_id, M.Player.name, M.Team.name, M.Player.position, M.Player.price)
        .join(M.Team, M.Team.uefa_team_id == M.Player.team_id)
        .order_by(M.Player.price.desc(), M.Player.name)).tuples()
    return [UclMarketPlayer(id=i, name=n, team=c, position=pos, price=p) for i, n, c, pos, p in rows]  # type: ignore[arg-type]


@router.post("/squad", response_model=UclTeam, dependencies=[Depends(writable)])
def enter_squad(body: UclNewSquad, session: DB) -> UclTeam:
    return _change(session, lambda: T.enter(session, body.players, body.captain, bank=body.bank))


@router.post("/transfer", response_model=UclTeam, dependencies=[Depends(writable)])
def confirm_transfer(body: UclTransfer, session: DB) -> UclTeam:
    return _change(session, lambda: T.transfer(
        session, body.out, body.in_, captain=body.captain, chip=body.chip, bank=body.bank, late=body.late))


@router.post("/lineup", response_model=UclTeam, dependencies=[Depends(writable)])
def confirm_lineup(body: UclLineup, session: DB) -> UclTeam:
    return _change(session, lambda: T.set_lineup(
        session, body.starters, body.bench, body.captain, in_play=body.in_play))


@router.post("/correct", response_model=UclTeam, dependencies=[Depends(writable)])
def correct_numbers(body: UclCorrection, session: DB) -> UclTeam:
    return _change(session, lambda: T.correct(
        session, bank=body.bank, free_transfers=body.free_transfers, chips=body.chips, confirm=body.confirm))


@router.post("/undo", response_model=UclTeam, dependencies=[Depends(writable)])
def undo_change(session: DB) -> UclTeam:
    return _change(session, lambda: T.undo(session))


@router.get("/question", response_model=UclQuestion | None)
def asked(session: DB) -> UclQuestion | None:
    q = question.open_question(session)
    if q is None:
        return None
    names = q["names"]
    return UclQuestion(
        matchday=q["matchday"], captain=question.captain_of(session, q),
        swaps=[UclSwap(out=o, out_name=names[str(o)], in_=i, in_name=names[str(i)])
               for o, i in zip(q["out"], q["in"], strict=True)])


@router.get("/answered", response_model=UclAnswered | None)
def answered(session: DB) -> UclAnswered | None:
    result = question.last_result(session)
    return UclAnswered.model_validate(result) if result else None


@router.post("/question", response_model=UclTeam, dependencies=[Depends(writable)])
def answer(body: UclAnswer, session: DB) -> UclTeam:
    return _change(session, lambda: question.answer(session, body.out, body.in_, body.lineup))
