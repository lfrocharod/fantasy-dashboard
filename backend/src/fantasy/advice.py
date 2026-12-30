"""Keeping score of the app's own advice: lineups, and who to bring in.

After each sync the lineup the app recommends for the next round is saved next
to the one you've set. The advice can change until the round begins and never
after, so it can't be improved in hindsight. Your side is what you really
fielded, which in the ESPN leagues you can change player by player after that.

Once the points are in, the row gets the only number that matters: how many
more (or fewer) the advice would have scored than your own lineup. Both sides
are the sum of the starters, the captain's twice. In FPL both get their automatic
substitutions too, because the advised lineup counts on them. In the NBA a round
is a night (nba/nights.py has its points). ESPN's points per NFL player and week
aren't stored yet, so those rows wait.

Transfers and claims are kept the same way until you change your squad: from then
on the row says what was advised before your first move, and what you did.
Advice from before this log began is made again from the points saved back then
(advice_past.py), and advice_page.py is how all of it reads.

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

LINEUP, MOVES = "lineup", "moves"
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
    names: dict[str, str] = field(default_factory=dict)


@dataclass
class Moves:
    """Who to bring in before a round, and for whom."""

    round: int
    squad: list[str]  # yours now
    out: list[str] | None = None  # None: the round has begun, only your side can still change
    in_: list[str] = field(default_factory=list)
    proj: dict[str, float] = field(default_factory=dict)  # their points in that round
    names: dict[str, str] = field(default_factory=dict)


def balance(moves: Mapping[str, Any], points: Mapping[str, float]) -> float:
    """What came in minus what went out."""
    return sum(points.get(p, 0.0) for p in moves["in"]) - sum(points.get(p, 0.0) for p in moves["out"])


def season_of(now: datetime) -> int:
    """All four seasons start between August and October."""
    return now.year if now.month >= 7 else now.year - 1


# ---- what each league advises ----------------------------------------------------------------


def ucl(session: Session, now: datetime) -> list[Decision | Moves]:
    from fantasy.leagues.ucl.model.captains import armband
    from fantasy.leagues.ucl.question import _early

    doc = get_document(session, Docs.UCL_OPTIMIZER) or {}
    league = session.get(M.League, "ucl")
    md = int(doc.get("matchday") or 0)
    if not md or doc.get("preSeason") or league is None:
        return []
    squad = session.scalars(select(M.MySquad).where(M.MySquad.matchday == md)).all()
    mine = {str(p.player_id) for p in squad}
    if md == league.current_round and (league.deadline is None or league.deadline <= now):
        return [Moves(md, sorted(mine))] if mine else []
    swaps = doc.get("transfers") or []
    rows = [t[side] for t in swaps for side in ("out", "in")]
    moves = Moves(
        md, sorted(mine), out=[str(t["out"]["playerId"]) for t in swaps], in_=[str(t["in"]["playerId"]) for t in swaps],
        proj={str(p["playerId"]): float(p.get("xpts") or 0) for p in rows},
        names={str(p["playerId"]): str(p.get("name", "")) for p in rows},
    )
    men = [*(doc.get("bestXI") or []), *(doc.get("bench") or [])]
    xi, proj = [int(p["playerId"]) for p in doc.get("bestXI") or []], {int(p["playerId"]): float(p.get("xpts") or 0) for p in men}
    if doc.get("withTransfers") and mine.issuperset(moves.out or []):
        return [moves]  # the eleven is the one after them, so there's none to compare with yours
    if len(xi) != 11 or not mine.issuperset(map(str, xi)):
        return []  # it's about another squad
    yours = next((p.player_id for p in squad if p.is_captain), None)
    return [moves, Decision(
        round=md,
        advice=Lineup([str(i) for i in xi], str(armband(xi, proj, _early(session, md, xi), yours))),
        choice=Lineup([str(p.player_id) for p in squad if p.is_starter], str(yours) if yours is not None else None),
        proj={str(i): x for i, x in proj.items()},
        names={str(p["playerId"]): str(p.get("name", "")) for p in men},
    )]


def fpl(session: Session, now: datetime) -> list[Decision | Moves]:
    from fantasy.leagues.fpl import analysis as A
    from fantasy.leagues.fpl.lineup import best_lineup, plays
    from fantasy.leagues.fpl.views import load_board

    b = load_board(session)
    if b.league is None or not b.league.current_round:
        return []
    out: list[Decision | Moves] = []
    source = b.lineup[0].source if b.lineup else ""
    if source.startswith("event/") and source[6:].isdigit():
        # FPL shows a lineup once its gameweek has begun: what you really fielded
        ids, gw = [s.ext_id for s in b.lineup], int(source[6:])
        known = {i: b.by_id[i] for i in ids if i in b.by_id}
        out += [Moves(gw, ids, names={i: p.name for i, p in known.items()}), Decision(
            round=gw, advice=None, names={i: p.name for i, p in known.items()},
            choice=Lineup([s.ext_id for s in b.lineup if s.starter], bench=[s.ext_id for s in b.lineup if not s.starter],
                          pos={i: p.pos for i, p in known.items()}))]
    squad = [p for p in b.players if b.my_entry_id and p.owner == b.my_entry_id]
    if len(squad) >= 11:
        # current_round is the next gameweek to start: it moves on at the deadline
        mine = {p.ext_id for p in squad}
        after = A.with_pickups(squad, A.waiver_plan(squad, [p for p in b.players if p.available and p.ext_id not in mine]))
        new, gone = [p for p in after if p.ext_id not in mine], [p for p in squad if p not in after]
        out.append(Moves(
            b.league.current_round, sorted(mine), out=[p.ext_id for p in gone], in_=[p.ext_id for p in new],
            proj={p.ext_id: round(p.gw_xpts(0), 2) for p in (*gone, *new)}, names={p.ext_id: p.name for p in (*gone, *new)}))
        best = best_lineup(squad)
        out.append(Decision(
            round=b.league.current_round,
            advice=Lineup([p.ext_id for p in best.xi], bench=[p.ext_id for p in best.bench],
                          pos={p.ext_id: p.pos for p in squad}),
            choice=None,  # known once the deadline has passed
            proj={p.ext_id: round(p.gws[0].xpts if p.gws else p.proj, 2) for p in squad},
            plays={p.ext_id: round(plays(p), 3) for p in squad}, names={p.ext_id: p.name for p in squad},
        ))
    return out


def nfl(session: Session, now: datetime) -> list[Decision | Moves]:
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
        proj={p.ext_id: round(A.week_points(p, 0), 2) for p in roster}, names={p.ext_id: p.name for p in roster},
    )]


def nba(session: Session, now: datetime) -> list[Decision | Moves]:
    from fantasy.leagues.nba import analysis as A
    from fantasy.leagues.nba import views as V

    lg = V.load(session, now, mine_only=True)
    if lg.pinned or lg.season_over:
        return []
    tonight = [p for p in lg.roster_today() if A.plays(p, lg.today, lg.games)]
    if not tonight:
        return []
    choice, names = Lineup([p.ext_id for p in tonight if p.slot not in ("BE", "IR", "")]), {p.ext_id: p.name for p in tonight}
    if lg.locked(tonight, now):
        return [Decision(round=lg.today, advice=None, choice=choice, names=names)]
    seats, _ = A.best_lineup([p for p in tonight if p.slot != "IR"], A.game_value, lg.slots)
    return [Decision(
        round=lg.today, choice=choice,
        advice=Lineup([s.player.ext_id for s in seats if s.player]),
        proj={p.ext_id: round(A.game_value(p), 2) for p in tonight}, names=names,
    )]


# ---- saving ----------------------------------------------------------------------------------


def save(session: Session, sport: str, season: int, d: Decision | Moves) -> None:
    if isinstance(d, Moves):
        return save_moves(session, sport, season, d)
    key = {"season": season, "sport": sport, "round": d.round, "kind": LINEUP}
    T = M.AdviceLog
    if d.advice is None:
        row = session.get(T, tuple(key.values()))
        if row is None or row.settled_at is not None or d.choice is None:
            return  # nothing was advised in time, or it's done
        if sport == "fpl" and row.choice:
            return  # as you set it: later FPL puts its automatic substitutions in
        row.choice = d.choice.json()
        row.advice = {**row.advice, "names": {**row.advice.get("names", {}), **d.names}}
        proj = {k: float(v) for k, v in row.advice["proj"].items()}
        row.predicted_gain = _gain(Lineup.load(row.advice), d.choice, proj, row.advice.get("plays"))
        return
    gain = _gain(d.advice, d.choice, d.proj, d.plays) if d.choice else None
    stmt = insert(T).values(
        **key, advice={**d.advice.json(), "proj": d.proj, "names": d.names, **({"plays": d.plays} if d.plays else {})},
        choice=d.choice.json() if d.choice else null(), predicted_gain=gain)
    session.execute(stmt.on_conflict_do_update(
        index_elements=[T.season, T.sport, T.round, T.kind],
        set_={"advice": stmt.excluded.advice, "choice": stmt.excluded.choice,
              "predicted_gain": stmt.excluded.predicted_gain, "advised_at": func.now()},
        where=T.settled_at.is_(None)))


def save_moves(session: Session, sport: str, season: int, m: Moves) -> None:
    """Until you change your squad the advice can change too. After that it stays,
    and your side is what's different from the squad it was for."""
    T = M.AdviceLog
    row = session.get(T, (season, sport, m.round, MOVES))
    if row and row.settled_at:
        return
    before, now = set(row.advice["squad"] if row else m.squad), set(m.squad)
    if row and (before != now or m.out is None):
        row.choice = {"out": sorted(before - now), "in": sorted(now - before)}
        row.advice = {**row.advice, "names": {**row.advice["names"], **m.names}}
        return
    if m.out is None:
        return  # nothing was advised in time
    advice = {"squad": m.squad, "out": m.out, "in": m.in_, "proj": m.proj, "names": m.names}
    if row is None:
        row = T(season=season, sport=sport, round=m.round, kind=MOVES, advice=advice, choice=null())
        session.add(row)
    row.advice, row.choice, row.predicted_gain = advice, null(), round(balance(advice, m.proj), 2)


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
    rows = session.execute(select(M.PlayerScore.player_id, M.Player.team_id, M.PlayerScore.points).join(
        M.Player, M.Player.uefa_player_id == M.PlayerScore.player_id).where(
        M.PlayerScore.matchday == rnd, M.PlayerScore.final.is_(True))).tuples().all()
    if clubs - {club for _, club, points in rows if points}:  # the updates missed some results
        rows = _from_uefa(rnd)
        if clubs - {club for _, club, points in rows if points}:
            return None  # better no grade than a wrong one
    return {str(i): float(points) for i, _, points in rows}, None


def _nba_points(session: Session, rnd: int, now: datetime) -> Result | None:
    nights = (get_document(session, Docs.NBA_NIGHTS) or {}).get("points") or {}
    made = nights.get(str(rnd))
    return ({k: float(v) for k, v in made.items()}, None) if made else None


def _from_uefa(rnd: int) -> list[tuple[int, int, int]]:
    """(player, club, points) of a matchday that's over, from UEFA's list for it."""
    import httpx

    from fantasy.leagues.ucl.client import UefaClient, UefaError
    from fantasy.leagues.ucl.fetch import parse_players

    try:
        with UefaClient(timeout=10) as client:
            players, _ = parse_players(client.get_players(rnd))
    except (httpx.HTTPError, ValueError, UefaError):
        return []
    return [(p.uefa_player_id, p.team_id, p.live_points or 0) for p in players]


POINTS: dict[str, Callable[[Session, int, datetime], Result | None]] = {
    "fpl": _fpl_points, "ucl": _ucl_points, "nba": _nba_points}


def settle(session: Session, sport: str, season: int, now: datetime) -> int:
    points_of = POINTS.get(sport)
    if points_of is None:
        return 0
    T = M.AdviceLog
    done = 0
    results: dict[int, Result | None] = {}
    for row in session.scalars(select(T).where(
            T.sport == sport, T.season == season, T.settled_at.is_(None),
            func.jsonb_typeof(T.choice) == "object")):  # not null, in SQL or in JSON
        if row.round not in results:
            results[row.round] = points_of(session, row.round, now)
        result = results[row.round]
        if result is None or (sport == "nba" and not _involved(row) <= result[0].keys()):
            continue  # in the NBA a player without points isn't a zero: his game isn't counted yet
        grade(row, *result)
        row.settled_at = now
        done += 1
    return done


def _involved(row: M.AdviceLog) -> set[str]:
    return {p for side in (row.advice, row.choice or {}) for k in ("start", "bench", "out", "in") for p in side.get(k) or []}


def grade(row: M.AdviceLog, points: Mapping[str, float], played: Mapping[str, float] | None) -> None:
    """What both sides made, with the points of everyone involved kept for the page."""
    choice: dict[str, Any] = row.choice or {}
    if row.kind == MOVES:
        row.actual_gain = round(balance(row.advice, points) - balance(choice, points), 2)
    else:
        row.actual_gain = _gain(Lineup.load(row.advice), Lineup.load(choice), points, played)
    who = _involved(row)
    row.advice = {**row.advice, "points": {p: points.get(p, 0.0) for p in who},
                  **({"played": {p: played.get(p, 0.0) for p in who}} if played else {})}


# ---- after a sync ----------------------------------------------------------------------------

LEAGUES: dict[str, Callable[[Session, datetime], list[Decision | Moves]]] = {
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
        saved = sum(d.out is not None if isinstance(d, Moves) else d.advice is not None for d in decisions)
        said = f"advice: {saved} saved, {settled} settled"
    except Exception as e:  # noqa: BLE001 - keeping score can't fail the sync
        return f"advice not saved ({type(e).__name__})"
    try:
        from fantasy import advice_past

        rebuilt = advice_past.fill(sport, season, at)
    except Exception as e:  # noqa: BLE001 - FPL not answering, say: the next sync tries again
        return f"{said}, none rebuilt ({type(e).__name__})"
    return said + (f", {rebuilt} rebuilt" if rebuilt else "")
