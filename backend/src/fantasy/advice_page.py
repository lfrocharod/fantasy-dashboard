"""The advice log, ready to read: what the app said, what you did, and what each made."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fantasy import advice as X
from fantasy.api.schemas import advice as S
from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core.store import get_document

ORDER = ("ucl", "fpl", "nba", "nfl")


def page(session: Session) -> S.AdvicePage:
    T = M.AdviceLog
    season = select(func.max(T.season)).scalar_subquery()
    rows = session.scalars(select(T).where(T.season == season).order_by(T.round.desc())).all()
    nba = get_document(session, Docs.NBA_LEAGUE) or {}
    days = nba.get("dayDates") or {}
    leagues = []
    for sport in ORDER:
        mine = [r for r in rows if r.sport == sport]
        # ESPN's points per NFL player aren't stored, so those rows can't be told yet
        if sport in X.POINTS and mine:
            leagues.append(S.AdviceLeague(
                league=sport.upper(),  # type: ignore[arg-type]
                lineups=[_lineup(r, days.get(str(r.round)) if sport == "nba" and nba.get("season") == r.season + 1 else None)
                         for r in mine if r.kind == X.LINEUP],
                moves=[_moves(r) for r in mine if r.kind == X.MOVES]))
    return S.AdvicePage(leagues=leagues)


def _players(row: M.AdviceLog, ids: Iterable[str]) -> list[S.AdvicePlayer]:
    names, points = row.advice.get("names", {}), row.advice.get("points", {})
    found = [S.AdvicePlayer(name=names.get(i, "someone else"), points=points.get(i)) for i in ids]
    return sorted(found, key=lambda p: (-(p.points or 0), p.name))


def _lineup(row: M.AdviceLog, day: str | None = None) -> S.AdviceRound:
    app = X.Lineup.load(row.advice)
    you = X.Lineup.load(row.choice) if row.choice else None
    points, played = row.advice.get("points"), row.advice.get("played")
    if you and not (app.has_subs and you.has_subs):
        played = None

    def side(mine: X.Lineup, other: X.Lineup | None) -> S.AdviceSide:
        captain = [mine.captain] if other and mine.captain and mine.captain != other.captain else []
        return S.AdviceSide(
            points=round(mine.points(points, played), 1) if points else None,
            players=_players(row, set(mine.start) - set(other.start) if other else ()),
            captain=next(iter(_players(row, captain)), None))

    return S.AdviceRound(
        round=row.round, day=date.fromisoformat(day) if day else None, expected=round(app.points(row.advice["proj"], row.advice.get("plays")), 1),
        app=side(app, you), you=side(you, app) if you else None, gain=row.actual_gain,
        rebuilt=bool(row.advice.get("rebuilt")))


def _moves(row: M.AdviceLog) -> S.AdviceRound:
    points = row.advice.get("points")

    def side(moves: Mapping[str, Any]) -> S.AdviceSide:
        return S.AdviceSide(
            points=round(X.balance(moves, points), 1) if points is not None else None,
            players=_players(row, moves["in"]), out=_players(row, moves["out"]))

    return S.AdviceRound(
        round=row.round, expected=row.predicted_gain or 0.0, app=side(row.advice),
        you=side(row.choice) if row.choice else None, gain=row.actual_gain, rebuilt=False)
