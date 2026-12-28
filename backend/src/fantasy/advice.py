"""Keeping score of the app's own advice, lineups first.

After each sync the lineup the app recommends for the next round is saved next
to the one you've set. The advice can change until the round begins and never
after, so it can't be improved in hindsight. Your side is what you really
fielded, which in the ESPN leagues you can change player by player after that.

Once the points are in, the row gets the only number that matters: how many
more (or fewer) the advice would have scored than your own lineup. Both sides
are the sum of the starters, the captain's twice. In FPL both get their automatic
substitutions too, because the advised lineup counts on them. FPL and the
Champions League are settled here; ESPN's points per player and round aren't
stored yet, so NFL and NBA rows wait.

Nothing here can fail a sync: `record` runs after the league is stored, on a
connection of its own with a time limit, and reports a problem in one line.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, null, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core.store import get_document, get_setting

LINEUP = "lineup"
SETTLED_AFTER = timedelta(days=3)  # UEFA corrects a matchday for a couple of days


@dataclass
class Lineup:
    start: list[str]
    captain: str | None = None
    # FPL only: who comes on for a starter who doesn't play, in that order, and
    # everyone's position, which decides whether he can
    bench: list[str] = field(default_factory=list)
    pos: dict[str, str] = field(default_factory=dict)

    def points(self, by_player: Mapping[str, float], plays: Mapping[str, float] | None = None) -> float:
        """`plays`: how likely each player is to play at all, or 0 and 1 once it's
        known. With that, the automatic substitutions count."""
        if plays is not None:
            from fantasy.leagues.fpl.lineup import Man, expected

            xi, bench = ([Man(p, self.pos[p], by_player.get(p, 0.0), plays.get(p, 0.0)) for p in side]
                         for side in (self.start, self.bench))
            return expected(xi, bench)
        total = sum(by_player.get(p, 0.0) for p in self.start)
        return total + (by_player.get(self.captain, 0.0) if self.captain else 0.0)

    @property
    def has_subs(self) -> bool:
        return bool(self.bench) and self.pos.keys() >= {*self.start, *self.bench}

    def json(self) -> dict[str, Any]:
        out = {"start": sorted(self.start), "captain": self.captain}
        return {**out, "bench": self.bench, "pos": self.pos} if self.bench else out

    @classmethod
    def load(cls, d: Mapping[str, Any]) -> Lineup:
        return cls([str(x) for x in d["start"]], d.get("captain"), d.get("bench") or [], d.get("pos") or {})


@dataclass
class Decision:
    round: int
    advice: Lineup | None  # None: the round has begun, only your side can still change
    choice: Lineup | None
    proj: dict[str, float] = field(default_factory=dict)
    plays: dict[str, float] = field(default_factory=dict)  # FPL: his chance of a minute


def season_of(now: datetime) -> int:
    """All four seasons start between August and October."""
    return now.year if now.month >= 7 else now.year - 1


# ---- what each league advises ----------------------------------------------------------------


def ucl(session: Session, now: datetime) -> list[Decision]:
    doc = get_document(session, Docs.UCL_OPTIMIZER) or {}
    league = session.get(M.League, "ucl")
    md = int(doc.get("matchday") or 0)
    if not md or doc.get("preSeason") or league is None:
        return []
    if md == league.current_round and (league.deadline is None or league.deadline <= now):
        return []
    squad = session.scalars(select(M.MySquad).where(M.MySquad.matchday == md)).all()
    mine = {str(p.player_id) for p in squad}
    xi = [str(p["playerId"]) for p in doc.get("bestXI") or []]
    if len(xi) != 11 or not mine.issuperset(xi):
        return []  # it's about another squad
    captain = ((doc.get("captains") or {}).get("safePick") or {}).get("playerId")
    return [Decision(
        round=md,
        advice=Lineup(xi, str(captain) if captain is not None else None),
        choice=Lineup([str(p.player_id) for p in squad if p.is_starter],
                      next((str(p.player_id) for p in squad if p.is_captain), None)),
        proj={str(p["playerId"]): float(p.get("xpts") or 0)
              for p in [*doc["bestXI"], *(doc.get("bench") or [])]},
    )]


def fpl(session: Session, now: datetime) -> list[Decision]:
    from fantasy.leagues.fpl.lineup import best_lineup, plays
    from fantasy.leagues.fpl.players import FplPlayer

    league = session.get(M.League, "fpl")
    if league is None or not league.current_round:
        return []
    slots = session.scalars(select(M.LineupSlot).where(M.LineupSlot.sport == "fpl")
                            .order_by(M.LineupSlot.position)).all()
    source = slots[0].source if slots else ""
    pos = session.execute(select(M.DraftPlayer.ext_id, M.DraftPlayer.primary_pos).where(
        M.DraftPlayer.sport == "fpl", M.DraftPlayer.ext_id.in_([s.ext_id for s in slots]))).tuples().all()
    fielded = Lineup([s.ext_id for s in slots if s.starter],
                     bench=[s.ext_id for s in slots if not s.starter], pos=dict(pos))
    out = []
    if source.startswith("event/") and source[6:].isdigit():
        # FPL shows a lineup once its gameweek has begun: what you really fielded
        out.append(Decision(round=int(source[6:]), advice=None, choice=fielded))
    me = get_setting(session, "draft.fpl.entry_id")
    rows = session.scalars(select(M.DraftPlayer).where(
        M.DraftPlayer.sport == "fpl", M.DraftPlayer.raw["owner"].astext == str(me))).all()
    squad = [FplPlayer.from_row(r) for r in rows]
    if len(squad) >= 11:
        # current_round is the next gameweek to start: it moves on at the deadline
        best = best_lineup(squad)
        out.append(Decision(
            round=league.current_round,
            advice=Lineup([p.ext_id for p in best.xi], bench=[p.ext_id for p in best.bench],
                          pos={p.ext_id: p.pos for p in squad}),
            choice=None,  # known once the deadline has passed
            proj={p.ext_id: round(p.gws[0].xpts if p.gws else p.proj, 2) for p in squad},
            plays={p.ext_id: round(plays(p), 3) for p in squad},
        ))
    return out


def nfl(session: Session, now: datetime) -> list[Decision]:
    from fantasy.leagues.nfl import analysis as A
    from fantasy.leagues.nfl import views as V

    me = get_setting(session, "draft.nfl.my_team_id")
    week = select(M.League.current_round).where(M.League.sport == "nfl").scalar_subquery()
    match = session.scalar(select(M.Matchup).where(
        M.Matchup.sport == "nfl", M.Matchup.round == week,
        or_(M.Matchup.home_entry == str(me), M.Matchup.away_entry == str(me))))
    teams = {str(me)} | ({match.home_entry, match.away_entry} if match else set())
    lg = V.load(session, sorted(teams))
    roster = lg.my_roster
    if not roster or lg.season_over:
        return []
    choice = Lineup([p.ext_id for p in A.started(roster)])
    if any(p.game_state != "pre" for p in roster):
        return [Decision(round=lg.week, advice=None, choice=choice)]
    page = V.recommended(lg)
    return [Decision(
        round=lg.week, choice=choice,
        advice=Lineup([s.player.ext_id for s in page.starters if s.player]),
        proj={p.ext_id: round(A.week_points(p, 0), 2) for p in roster},
    )]


def nba(session: Session, now: datetime) -> list[Decision]:
    from fantasy.leagues.nba import analysis as A
    from fantasy.leagues.nba import views as V

    lg = V.load(session, now, mine_only=True)
    if lg.pinned or lg.season_over:
        return []
    tonight = [p for p in lg.my_roster if A.plays(p, lg.today, lg.games)]
    if not tonight:
        return []
    choice = Lineup([p.ext_id for p in tonight if p.slot not in ("BE", "IR", "")])
    if lg.locked(tonight, now):
        return [Decision(round=lg.today, advice=None, choice=choice)]
    seats, _ = A.best_lineup([p for p in tonight if p.slot != "IR"], A.game_value, lg.slots)
    return [Decision(
        round=lg.today, choice=choice,
        advice=Lineup([s.player.ext_id for s in seats if s.player]),
        proj={p.ext_id: round(A.game_value(p), 2) for p in tonight},
    )]


# ---- saving ----------------------------------------------------------------------------------


def save(session: Session, sport: str, season: int, d: Decision) -> None:
    key = {"season": season, "sport": sport, "round": d.round, "kind": LINEUP}
    T = M.AdviceLog
    if d.advice is None:
        row = session.get(T, tuple(key.values()))
        if row is None or row.settled_at is not None or d.choice is None:
            return  # nothing was advised in time, or it's done
        row.choice = d.choice.json()
        proj = {k: float(v) for k, v in row.advice["proj"].items()}
        row.predicted_gain = _gain(Lineup.load(row.advice), d.choice, proj, row.advice.get("plays"))
        return
    gain = _gain(d.advice, d.choice, d.proj, d.plays) if d.choice else None
    stmt = insert(T).values(
        **key, advice={**d.advice.json(), "proj": d.proj, **({"plays": d.plays} if d.plays else {})},
        choice=d.choice.json() if d.choice else null(), predicted_gain=gain)
    session.execute(stmt.on_conflict_do_update(
        index_elements=[T.season, T.sport, T.round, T.kind],
        set_={"advice": stmt.excluded.advice, "choice": stmt.excluded.choice,
              "predicted_gain": stmt.excluded.predicted_gain, "advised_at": func.now()},
        where=T.settled_at.is_(None)))


def _gain(advice: Lineup, choice: Lineup, points: Mapping[str, float],
          plays: Mapping[str, float] | None = None) -> float:
    """What the advice makes on top of your own lineup, both counted the same way."""
    chances = plays if plays and advice.has_subs and choice.has_subs else None
    return round(advice.points(points, chances) - choice.points(points, chances), 2)


# ---- settling --------------------------------------------------------------------------------

# everyone's points in a round, and in FPL whether he played (0 or 1)
Result = tuple[dict[str, float], dict[str, float] | None]


def _fpl_points(session: Session, rnd: int, now: datetime) -> Result | None:
    P = M.ModelPrediction
    rows = session.execute(select(P.ext_id, func.max(P.actual)).where(
        P.sport == "fpl", P.round == rnd, P.actual.is_not(None)).group_by(P.ext_id)).tuples()
    points = {k: float(v or 0) for k, v in rows}
    if not points:
        return None
    # The gameweek's own document has the minutes of the 15 you had. Of anyone
    # else, no points at all says he didn't play: a minute is worth one.
    live = get_document(session, Docs.FPL_LIVE) or {}
    minutes = live.get("elements") if live.get("gw") == rnd else None
    played = {k: float(v != 0) for k, v in points.items()}
    return points, played | {str(k): float(v[1] > 0) for k, v in (minutes or {}).items()}


def _ucl_points(session: Session, rnd: int, now: datetime) -> Result | None:
    F = M.Fixture
    left, last = session.execute(select(
        func.count().filter(F.status != "finished"), func.max(F.kickoff)).where(F.matchday == rnd)).one()
    if left or last is None or last > now - SETTLED_AFTER:
        return None
    clubs = {t for pair in session.execute(
        select(F.home_team_id, F.away_team_id).where(F.matchday == rnd)).tuples() for t in pair}
    final = set(session.scalars(select(M.Player.team_id).join(
        M.PlayerScore, M.PlayerScore.player_id == M.Player.uefa_player_id).where(
        M.PlayerScore.matchday == rnd, M.PlayerScore.final.is_(True)).distinct()))
    if clubs - final:
        return None  # some results never came in: better no grade than a wrong one
    rows = session.execute(select(M.PlayerScore.player_id, M.PlayerScore.points)
                           .where(M.PlayerScore.matchday == rnd)).tuples()
    points = {str(k): float(v) for k, v in rows}
    return (points, None) if points else None


POINTS: dict[str, Callable[[Session, int, datetime], Result | None]] = {
    "fpl": _fpl_points, "ucl": _ucl_points}


def settle(session: Session, sport: str, season: int, now: datetime) -> int:
    points_of = POINTS.get(sport)
    if points_of is None:
        return 0
    T = M.AdviceLog
    done = 0
    for row in session.scalars(select(T).where(
            T.sport == sport, T.season == season, T.settled_at.is_(None),
            func.jsonb_typeof(T.choice) == "object")):  # not null, in SQL or in JSON
        result = points_of(session, row.round, now)
        if result is None:
            continue
        row.actual_gain = _gain(Lineup.load(row.advice), Lineup.load(row.choice or {}), *result)
        row.settled_at = now
        done += 1
    return done


# ---- after a sync ----------------------------------------------------------------------------

LEAGUES: dict[str, Callable[[Session, datetime], list[Decision]]] = {
    "ucl": ucl, "fpl": fpl, "nfl": nfl, "nba": nba}


def record(sport: str, now: datetime | None = None) -> str:
    """Save and settle one league's advice. Never raises: what happened, for the log."""
    try:
        from fantasy.core.database import session_factory

        at = now or datetime.now(UTC)
        season = season_of(at)
        with session_factory()() as session, session.begin():
            session.execute(text("set local statement_timeout = '10s'"))
            session.execute(text("set local lock_timeout = '3s'"))
            decisions = LEAGUES[sport](session, at)
            for d in decisions:
                save(session, sport, season, d)
            session.flush()
            settled = settle(session, sport, season, at)
        return f"advice: {sum(d.advice is not None for d in decisions)} saved, {settled} settled"
    except Exception as e:  # noqa: BLE001 - keeping score can't fail the sync
        return f"advice not saved ({type(e).__name__})"
