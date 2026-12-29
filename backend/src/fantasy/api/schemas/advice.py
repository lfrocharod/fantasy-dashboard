"""How past advice did."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fantasy.api.schemas.common import Schema


class AdvicePlayer(Schema):
    name: str
    points: float | None = None  # once they're in


class AdviceSide(Schema):
    points: float | None = None  # a lineup's total, or what came in minus what went out
    players: list[AdvicePlayer]  # who started here only, or who came in
    out: list[AdvicePlayer] = []  # who went for them
    captain: AdvicePlayer | None = None  # when the two sides have different ones


class AdviceRound(Schema):
    round: int
    day: date | None = None  # the NBA's rounds are nights
    expected: float  # what the app expected of its own side
    app: AdviceSide
    you: AdviceSide | None  # None: not known before the deadline
    gain: float | None  # points the app made on top of yours
    rebuilt: bool  # made again from the points saved back then


class AdviceLeague(Schema):
    league: Literal["UCL", "FPL", "NFL", "NBA"]
    lineups: list[AdviceRound]  # newest first
    moves: list[AdviceRound]


class AdvicePage(Schema):
    leagues: list[AdviceLeague]
