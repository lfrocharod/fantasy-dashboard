"""Advice from before the log began, made again from what was saved back then.

The points the pages showed before each FPL gameweek and Champions League
matchday were kept. So was your squad, or FPL still shows it. The best lineup
those points give is what the app would have told you. These rows are marked as
rebuilt. Transfers and claims can't be: who was free back then wasn't kept.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fantasy import advice as X
from fantasy.core import models as M
from fantasy.core.store import get_setting

AT_ONCE = 6  # rounds a sync fills in at most


@dataclass
class Past:
    round: int
    advice: X.Lineup
    choice: X.Lineup
    proj: dict[str, float]
    names: dict[str, str]
    at: datetime  # when those points were saved


def _missing(session: Session, sport: str, season: int) -> set[int]:
    T = M.AdviceLog
    return set(session.scalars(select(T.round).where(T.sport == sport, T.season == season, T.kind == X.LINEUP)))


def fpl(session: Session, season: int, now: datetime) -> list[Past]:
    from fantasy.leagues.fpl import analysis as A
    from fantasy.leagues.fpl import league
    from fantasy.leagues.fpl.views import load_board

    P, me = M.ModelPrediction, get_setting(session, "draft.fpl.entry_id")
    # "structural" is what the pages showed until both models were mixed
    rounds = session.execute(select(P.round, func.min(P.made_at)).where(
        P.sport == "fpl", P.model == "structural", P.actual.is_not(None),
        P.made_at >= datetime(season, 7, 1, tzinfo=UTC),
    ).group_by(P.round).order_by(P.round)).tuples().all()
    done = _missing(session, "fpl", season)
    todo = [(gw, at) for gw, at in rounds if gw not in done][:AT_ONCE]
    if not me or not todo:
        return []
    players = load_board(session).by_id
    shown = {gw: dict(session.execute(select(P.ext_id, P.predicted).where(
        P.sport == "fpl", P.model == "structural", P.round == gw)).tuples().all()) for gw, _ in todo}
    session.rollback()  # nothing stays open while FPL answers
    out = []
    with league._client(timeout=10) as client:
        for gw, at in todo:
            start, bench = league.fetch_set_lineup(client, me, gw)
            squad = [players[i] for i in (*start, *bench) if i in players]
            if len(start) != 11 or len(squad) != len(start) + len(bench):
                continue
            then = shown[gw]
            best, pos = A.best_xi(squad, lambda p, then=then: then.get(p.ext_id, 0.0)), {p.ext_id: p.pos for p in squad}  # type: ignore[misc]
            out.append(Past(
                gw, X.Lineup([p.ext_id for p in best.xi], bench=[p.ext_id for p in best.bench], pos=pos),
                X.Lineup(start, bench=bench, pos=pos), {i: round(then.get(i, 0.0), 2) for i in pos},
                {p.ext_id: p.name for p in squad}, at))
    return out


def ucl(session: Session, season: int, now: datetime) -> list[Past]:
    from fantasy.leagues.ucl.model.xi import best_xi

    P, F = M.Projection, M.Fixture
    saved = dict(session.execute(select(P.matchday, func.max(P.generated_at)).group_by(P.matchday)).tuples().all())
    starts = session.execute(select(F.matchday, func.min(F.kickoff)).group_by(F.matchday).order_by(F.matchday)).tuples()
    done = _missing(session, "ucl", season)
    out = []
    for md, first in starts:
        if md in done or first is None or first > now or md not in saved or saved[md] > first:
            continue  # points saved after the first match weren't advice
        xpts = dict(session.execute(select(P.player_id, P.xpts).where(P.matchday == md)).tuples().all())
        picks = session.scalars(select(M.MySquad).where(M.MySquad.matchday == md)).all()
        squad = session.scalars(select(M.Player).where(
            M.Player.uefa_player_id.in_([p.player_id for p in picks]))).all()
        men = [_Man(p.uefa_player_id, p.position) for p in squad]
        xi = best_xi(men, lambda p, xpts=xpts: xpts.get(p.player_id, 0.0))[0]  # type: ignore[arg-type,misc]
        if len(squad) != 15 or not xi:
            continue
        captain = max(xi, key=lambda p: xpts.get(p.player_id, 0.0))
        out.append(Past(
            md, X.Lineup([str(p.player_id) for p in xi], str(captain.player_id)),
            X.Lineup([str(p.player_id) for p in picks if p.is_starter],
                     next((str(p.player_id) for p in picks if p.is_captain), None)),
            {str(p.uefa_player_id): round(xpts.get(p.uefa_player_id, 0.0), 2) for p in squad},
            {str(p.uefa_player_id): p.display_name or p.name for p in squad}, saved[md]))
    return out


@dataclass(frozen=True)
class _Man:
    player_id: int
    position: str


LEAGUES: dict[str, Callable[[Session, int, datetime], list[Past]]] = {"fpl": fpl, "ucl": ucl}


def fill(sport: str, season: int, now: datetime) -> int:
    """Rounds that are over and have no advice in the log. Returns how many went in."""
    from fantasy.core.database import session_factory

    if sport not in LEAGUES:
        return 0
    with session_factory()() as session:
        past = LEAGUES[sport](session, season, now)
        session.rollback()
        n = 0
        for p in past:
            result = X.POINTS[sport](session, p.round, now)
            if result is None:
                continue
            advice: dict[str, Any] = {**p.advice.json(), "proj": p.proj, "names": p.names, "rebuilt": True}
            row = M.AdviceLog(season=season, sport=sport, round=p.round, kind=X.LINEUP, advice=advice,
                              choice=p.choice.json(), advised_at=p.at, settled_at=now,
                              predicted_gain=X._gain(p.advice, p.choice, p.proj))
            X.grade(row, *result)
            session.add(row)
            n += 1
        session.commit()
    return n
