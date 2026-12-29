"""How past advice did."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from fantasy import advice_page
from fantasy.api.deps import DB, require_user
from fantasy.api.schemas.advice import AdvicePage

router = APIRouter(prefix="/api", tags=["advice"], dependencies=[Depends(require_user)])


@router.get("/advice", response_model=AdvicePage)
def page(session: DB) -> AdvicePage:
    return advice_page.page(session)
