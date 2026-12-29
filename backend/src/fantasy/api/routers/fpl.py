"""FPL Draft."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends

from fantasy.api.deps import DB, require_user, writable
from fantasy.api.schemas import fpl as S
from fantasy.leagues.fpl import squads
from fantasy.leagues.fpl import views as V

router = APIRouter(prefix="/api/fpl", tags=["fpl"], dependencies=[Depends(require_user)])


@router.get("/board", response_model=S.BoardResponse)
def board(session: DB) -> S.BoardResponse:
    return V.board_page(session)


@router.get("/overview", response_model=S.FplOverview)
def overview(session: DB) -> S.FplOverview:
    return V.overview(session)


@router.post("/squads", response_model=S.SquadsRead, dependencies=[Depends(writable)])
def read_squads(session: DB) -> S.SquadsRead:
    """Asks FPL who owns whom now, at most once a minute."""
    at, answered, changed = squads.refresh(session, datetime.now(UTC))
    return S.SquadsRead(at=at, answered=answered, changed=changed)


@router.get("/teams", response_model=S.FplTeamsResponse)
def teams(session: DB) -> S.FplTeamsResponse:
    return V.teams_page(session)


@router.get("/starts", response_model=S.FplStartsResponse)
def starts(session: DB) -> S.FplStartsResponse:
    return V.starts_page(session)


@router.get("/starts/record", response_model=S.FplStartRecord)
def starts_record(session: DB) -> S.FplStartRecord:
    return V.start_record(session)


@router.get("/fixtures", response_model=S.FplFixturesResponse)
def fixtures(session: DB) -> S.FplFixturesResponse:
    return V.fixtures_page(session)


@router.get("/optimizer", response_model=S.FplOptimizerResponse)
def optimizer(session: DB) -> S.FplOptimizerResponse:
    return V.optimizer_page(session)


@router.get("/rivals", response_model=S.FplRivalsResponse)
def rivals(session: DB) -> S.FplRivalsResponse:
    return V.rivals_page(session)


@router.get("/standings", response_model=S.FplStandingsResponse)
def standings(session: DB) -> S.FplStandingsResponse:
    return V.standings_page(session)


@router.get("/trade", response_model=S.FplTradeLab)
def trade_lab(session: DB, horizon: S.Horizon = "medium") -> S.FplTradeLab:
    return V.trade_lab(session, horizon)


@router.post("/trade/evaluate", response_model=S.FplTradeEvaluation)
def evaluate_trade(body: S.FplTradeRequest, session: DB) -> S.FplTradeEvaluation:
    return V.evaluate_trade(session, body.give, body.get)
