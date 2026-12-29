"""An answer from the buttons of a phone message. No login: the code in it is the key."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from fantasy.api.deps import DB, writable
from fantasy.api.schemas.common import Ok
from fantasy.leagues.ucl import pipeline, question

router = APIRouter(prefix="/api/answer", tags=["phone"], dependencies=[Depends(writable)])


class PhoneAnswer(BaseModel):
    code: str = Field(max_length=100)
    answer: Literal["yes", "no"]


@router.post("", response_model=Ok)
def answer(body: PhoneAnswer, session: DB) -> Ok:
    if not question.from_phone(session, body.code, body.answer):
        raise HTTPException(410, "this question can't be answered anymore")
    if body.answer == "yes":
        try:
            pipeline.replan()
        except Exception as e:  # noqa: BLE001 - the answer is saved, and the next update does this too
            print(f"[fantasy] Champions League advice after an answer: {type(e).__name__}", flush=True)
    return Ok()
