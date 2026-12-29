"""FPL Draft pages, assembled from the database.

Ported from the old web app's FPL pages, which loaded the whole board into
the browser and computed everything there (app/fpl/*.tsx).
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from fantasy.api.schemas import fpl as S
from fantasy.api.schemas.common import CheckItem
from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core.store import get_document, get_setting
from fantasy.football.jsmath import js_round, round1
from fantasy.leagues.draft.types import FPL_ROSTER
from fantasy.leagues.fpl import analysis as A
from fantasy.leagues.fpl import club_lineups as L
from fantasy.leagues.fpl import news
from fantasy.leagues.fpl.lineup import Lineup, best_lineup
from fantasy.leagues.fpl.pitch import arrange
from fantasy.leagues.fpl.players import FplPlayer
from fantasy.leagues.fpl.start_record import BANDS

POS_ORDER = ("GKP", "DEF", "MID", "FWD")


def out(p: FplPlayer) -> S.FplPlayer:
    return S.FplPlayer.model_validate(p).model_copy(update={"opp_tag": A.opp_tag(p)})


def outs(ps: Sequence[FplPlayer]) -> list[S.FplPlayer]:
    return [out(p) for p in ps]


def _ext_key(ext: str) -> tuple[int, str]:
    return (int(ext), "") if ext.isdigit() else (1 << 62, ext)


@dataclass(slots=True)
class Board:
    players: list[FplPlayer]
    by_id: dict[str, FplPlayer]
    my_entry_id: str | None
    lineup: list[M.LineupSlot]
    league: M.League | None
    entries: list[M.LeagueEntry]

    @property
    def gws(self) -> list[int]:
        first = next((p for p in self.players if p.gws), None)
        return [g.gw for g in first.gws] if first else []

    @property
    def my_squad(self) -> list[FplPlayer]:
        """Everyone you own on FPL's public ownership list. The stored lineup is
        only as new as the last gameweek you played unless a login lets us read
        Pick Team, so it stands in just when there's no ownership."""
        owned = [p for p in self.players if self.my_entry_id and p.owner == self.my_entry_id]
        return owned or [self.by_id[s.ext_id] for s in self.lineup if s.ext_id in self.by_id]

    @property
    def fallback_names(self) -> dict[str, str]:
        return {e.entry_id: e.name for e in self.entries}

    def managers(self) -> list[A.Manager]:
        return A.group_by_manager(self.players, self.my_entry_id, self.fallback_names)


def load_board(session: Session) -> Board:
    rows = session.scalars(select(M.DraftPlayer).where(M.DraftPlayer.sport == "fpl")).all()
    players = sorted((FplPlayer.from_row(r) for r in rows), key=lambda p: _ext_key(p.ext_id))
    lineup = session.scalars(
        select(M.LineupSlot)
        .where(M.LineupSlot.sport == "fpl")
        .order_by(M.LineupSlot.position.nulls_last(), M.LineupSlot.ext_id)
    ).all()
    entries = session.scalars(
        select(M.LeagueEntry)
        .where(M.LeagueEntry.sport == "fpl")
        .order_by(M.LeagueEntry.rank.nulls_last(), M.LeagueEntry.entry_id)
    ).all()
    league = session.get(M.League, "fpl")
    if league and league.current_round:
        ml = dict(session.execute(
            select(M.ModelPrediction.ext_id, M.ModelPrediction.predicted).where(
                M.ModelPrediction.sport == "fpl",
                M.ModelPrediction.round == league.current_round,
                M.ModelPrediction.model == "ml",
            )
        ).tuples().all())
        for p in players:
            p.ml = ml.get(p.ext_id)
    return Board(
        players=players,
        by_id={p.ext_id: p for p in players},
        my_entry_id=get_setting(session, "draft.fpl.entry_id") or None,
        lineup=list(lineup),
        league=league,
        entries=list(entries),
    )


def board_page(session: Session) -> S.BoardResponse:
    b = load_board(session)
    return S.BoardResponse(gws=b.gws, my_ids=[p.ext_id for p in b.my_squad], players=outs(b.players))


# ---- overview ------------------------------------------------------------------------------

STATUS_FORMATION_MIN = {"GKP": 1, "DEF": 3, "MID": 2, "FWD": 1}
STATUS_FORMATION_MAX = {"GKP": 1, "DEF": 5, "MID": 5, "FWD": 10**9}


def _formation_ok(c: dict[str, int]) -> bool:
    return sum(c.values()) == 11 and all(
        STATUS_FORMATION_MIN[p] <= c.get(p, 0) <= STATUS_FORMATION_MAX[p] for p in STATUS_FORMATION_MIN
    )


def gw_projections(session: Session, gw: int) -> dict[str, float]:
    """The numbers shown for gameweek `gw`, as stored before its deadline: once
    a gameweek is under way the board projects the next one."""
    return dict(session.execute(
        select(M.ModelPrediction.ext_id, M.ModelPrediction.predicted).where(
            M.ModelPrediction.sport == "fpl", M.ModelPrediction.round == gw,
            M.ModelPrediction.model == "shown",
        )
    ).tuples().all())


def live_view(live: dict[str, Any], b: Board,
              gw_proj: Mapping[str, float] | None = None) -> S.FplLiveView | None:
    """Points banked, projected finish after FPL's automatic substitutions, and
    the head-to-head score. Draft has no captain — nothing is doubled. A
    starter still to play counts at `gw_proj` (that gameweek's projections)
    where there is one, else at the board's next-gameweek number."""
    elements: dict[str, list[int]] = live.get("elements") or {}
    finished = live.get("state") == "finished"
    gw = int(live.get("gw") or 0)
    # The lineup the sync scored the gameweek with. Older documents don't
    # carry one: fall back to the stored one.
    kept = live.get("lineup")
    lineup = (
        [(str(x["element"]), int(x.get("slot") or 0), bool(x.get("starter"))) for x in kept]
        if kept else [(s.ext_id, s.position or 0, s.starter) for s in b.lineup]
    )
    source = live.get("lineupSource")

    @dataclass(slots=True)
    class Row:
        p: FplPlayer
        pts: int
        mins: int
        slot: int
        starter: bool
        dnp: bool
        proj: float
        role: str

    rows: list[Row] = []
    for ext_id, slot, starter in lineup:
        p = b.by_id.get(ext_id)
        if p is None:
            continue
        # older documents don't say whether his match is over
        pts, mins, over = [*(elements.get(ext_id) or [0, 0]), 0][:3]
        done = finished or bool(over)
        fallback = (gw_proj[ext_id] if gw_proj and ext_id in gw_proj
                    else p.gws[0].xpts if p.gws else p.proj)
        rows.append(Row(
            p=p, pts=int(pts), mins=int(mins), slot=slot, starter=starter,
            dnp=done and mins == 0, proj=float(pts) if mins > 0 or done else fallback,
            role="start" if starter else "bench",
        ))
    by_id = {r.p.ext_id: r for r in rows}
    starters = [r for r in rows if r.starter]
    bench = sorted((r for r in rows if not r.starter), key=lambda r: r.slot)
    xi = [r.p.ext_id for r in starters]
    counts: dict[str, int] = {}
    for r in starters:
        counts[r.p.pos] = counts.get(r.p.pos, 0) + 1
    subs: list[S.LiveSubstitution] = []
    used: set[str] = set()
    for st in (r for r in starters if r.dnp):
        for bn in bench:
            if bn.p.ext_id in used or bn.dnp:
                continue
            if (st.p.pos == "GKP") != (bn.p.pos == "GKP"):
                continue
            trial = dict(counts)
            trial[st.p.pos] = trial.get(st.p.pos, 0) - 1
            trial[bn.p.pos] = trial.get(bn.p.pos, 0) + 1
            if not _formation_ok(trial):
                continue
            counts = trial
            xi.remove(st.p.ext_id)
            xi.append(bn.p.ext_id)
            used.add(bn.p.ext_id)
            st.role, bn.role = "auto-out", "auto-in"
            subs.append(S.LiveSubstitution(out=st.p.name, in_=bn.p.name))
            break
    projected = sum(by_id[i].proj for i in xi)
    rank = {"auto-out": 2}
    ordered = sorted(
        rows,
        key=lambda r: (
            rank.get(r.role, 0 if r.starter else 1),
            POS_ORDER.index(r.p.pos) if r.p.pos in POS_ORDER else 9,
            -r.proj,
        ),
    )
    return S.FplLiveView(
        gw=gw,
        state="finished" if finished else "live",
        # once it's over, FPL's automatic substitutions are part of the score
        secured=projected if finished else float(live.get("secured") or 0),
        played=int(live.get("played") or 0),
        starters=int(live.get("starters") or 0),
        projected_finish=projected,
        not_played=[r.p.name for r in starters if r.mins == 0 and not r.dnp],
        auto_subs=subs,
        rows=[
            S.LivePlayerRow(player=out(r.p), points=r.pts, minutes=r.mins, starter=r.starter,
                            dnp=r.dnp, proj=r.proj, role=r.role)  # type: ignore[arg-type]
            for r in ordered
        ],
        my_points=live.get("myPoints"),
        opp_points=live.get("oppPoints"),
        opp_name=live.get("oppName"),
        lineup_source=source,
        # scored with another lineup than this gameweek's own, which FPL
        # hadn't shown the sync: right unless it changed since
        estimated=bool(source) and source != f"event/{gw}",
    )


def recommend(squad: Sequence[FplPlayer]) -> Lineup | None:
    return best_lineup(squad) if len(squad) >= 11 else None


def lineup_view(b: Board, best: Lineup, before: Collection[str], times: Mapping[str, Any] | None,
                since_gw: int | None = None) -> S.FplLineup:
    """`before`: the squad to compare with, for who's new and who has gone. Empty
    if there's nothing to compare."""
    starting = {p.ext_id for p in best.xi}
    ids = starting | {p.ext_id for p in best.bench}
    rows = [*sorted(best.xi, key=lambda p: (POS_ORDER.index(p.pos), -p.proj)), *best.bench]
    return S.FplLineup(
        gw=b.gws[0] if b.gws else 0,
        deadline=times["deadline"] if times else None,
        formation=best.formation,
        points=best.points,
        rows=[S.FplSquadRow(player=out(p), starting=p.ext_id in starting,
                            new=bool(before) and p.ext_id not in before) for p in rows],
        cover=[S.LineupCover(starter=c.starter.name, sub=c.sub.name, starter_points=c.starter_points,
                             sub_points=c.sub_points) for c in best.covers],
        since_gw=since_gw,
        gone=[b.by_id[i].name for i in sorted(set(before) - ids) if i in b.by_id],
    )


def _checklist(best: Lineup | None, next_gw: int) -> list[CheckItem]:
    xi, bench = (best.xi, best.bench) if best else ([], [])
    c: list[CheckItem] = []
    # someone who may not play can be the better pick, with the right man on the bench
    covered = {v.starter.ext_id: v for v in best.covers} if best else {}
    not_nailed = [p for p in xi if 0 < p.p_start < 0.7 and p.ext_id not in covered]
    sure = " and ".join(f"{v.sub.name} covers {v.starter.name}" for v in covered.values())
    c.append(CheckItem(
        ok=not not_nailed,
        text=f"{len(not_nailed)} starter(s) not nailed: "
        + ", ".join(f"{p.name} {js_round(p.p_start * 100)}%" for p in not_nailed)
        if not_nailed else f"{sure}, and everyone else is nailed-on (≥70%)" if sure
        else "Every starter is a nailed-on starter (≥70%)",
    ))
    inj = [p for p in xi if p.unavailable]
    c.append(CheckItem(
        ok=not inj,
        text=f"{len(inj)} unavailable in this XI: " + ", ".join(p.name for p in inj)
        if inj else "No injured / suspended players in this XI",
    ))
    susp = [p for p in xi if p.susp_risk]
    c.append(CheckItem(
        ok=not susp,
        text="One booking from a ban: " + ", ".join(p.name for p in susp)
        if susp else "No suspension risk in this XI",
    ))
    cover = sum(1 for p in bench if not p.unavailable and p.proj >= 2)
    c.append(CheckItem(
        ok=cover >= 2,
        text="Bench has cover if someone doesn't play"
        if cover >= 2 else "Thin bench — a non-starter could cost you points",
    ))
    c.append(CheckItem(ok=True, text=f"Set it on FPL before the GW{next_gw or '?'} deadline"))
    return c


def _fixture_run(squad: Sequence[FplPlayer], n: int = 6) -> S.FixtureRun | None:
    """The squad's schedule swing: a squad-average difficulty strip, then each
    player's own run, easiest first."""
    if not squad or not squad[0].gws:
        return None
    cols = squad[0].gws[:n]

    def clamp_mean(vals: list[float]) -> float:
        return sum(vals) / len(vals) if vals else 0.0

    def axis(p: FplPlayer, i: int) -> int:
        g = p.gws[i]
        return g.fdr_att if g.fdr_att is not None else g.fdr

    col_mean = []
    for i in range(len(cols)):
        vals = [float(axis(p, i)) for p in squad if i < len(p.gws) and axis(p, i) > 0]
        col_mean.append(clamp_mean(vals))
    rows = []
    for p in squad:
        cells = p.gws[:n]
        vals = [float(c.fdr) for c in cells if c.fdr > 0]
        rows.append(S.FixtureRunRow(player=out(p), cells=[S.GwCell.model_validate(c) for c in cells],
                                    mean=clamp_mean(vals) if vals else 3.0))
    rows.sort(key=lambda r: r.mean)
    rated = [m for m in col_mean if m]
    return S.FixtureRun(gws=[c.gw for c in cols], col_mean=col_mean,
                        overall=sum(rated) / (len(rated) or 1), rows=rows)


_MODEL_CHECK = text("""
    with pool as (  -- the players anyone thought worth starting
        select round, ext_id from model_predictions
        where sport = 'fpl' and actual is not null and model in ('ml', 'structural') and predicted >= 2
        group by round, ext_id
    )
    select p.round, p.model, count(*) as n, avg(abs(p.predicted - p.actual)) as mae
    from model_predictions p join pool using (round, ext_id)
    where p.sport = 'fpl' and p.actual is not null
    group by p.round, p.model
    order by p.round desc
""")


def model_check(session: Session, rounds: int = 6) -> list[S.ModelCheckRow]:
    """Graded gameweeks, newest first: each model's MAE on the same players."""
    by_round: dict[int, dict[str, Any]] = {}
    for rnd, model, n, mae in session.execute(_MODEL_CHECK):
        row = by_round.setdefault(int(rnd), {"round": int(rnd), "n": 0})
        row[model] = round(float(mae), 2)
        row["n"] = max(row["n"], int(n))
    return [
        S.ModelCheckRow(round=r["round"], n=r["n"], shown=r.get("shown"), ml=r.get("ml"),
                        structural=r.get("structural"), fpl_ep=r.get("fpl_ep"))
        for r in list(by_round.values())[:rounds]
    ]


def overview(session: Session) -> S.FplOverview:
    b = load_board(session)
    squad = b.my_squad
    gws = b.gws
    next_gw = gws[0] if gws else 0
    # The lineup you're picking needs an FPL login to read, so before a deadline
    # this is the recommendation; the live panel has the XI you really fielded.
    best = recommend(squad)
    mine_entry = next((e for e in b.entries if e.is_mine), None)
    # the last lineup you fielded, to say who's new: "event/17" is gameweek 17
    source = b.lineup[0].source if b.lineup else ""
    fielded = {s.ext_id for s in b.lineup} if source.startswith("event/") else set()
    live_doc = get_document(session, Docs.FPL_LIVE)
    live = (live_view(live_doc, b, gw_projections(session, int(live_doc.get("gw") or 0)))
            if live_doc and len(b.lineup) >= 11 else None)
    return S.FplOverview(
        teams=(b.league.n_teams if b.league and b.league.n_teams else 8),
        gws=gws,
        next_gw=next_gw,
        has_squad=bool(squad),
        lineup=lineup_view(b, best, fielded, waiver_times(session, b),
                           int(source[6:]) if fielded else None) if best else None,
        ros_per_gw=A.squad_horizon(squad, range(len(gws))) / max(1, len(gws)) if squad else 0.0,
        my_rank=mine_entry.rank if mine_entry else None,
        league_size=len(b.entries),
        live=live,
        checklist=_checklist(best, next_gw),
        fixture_run=_fixture_run(squad),
        model_check=model_check(session),
    )


# ---- clubs / fixtures ----------------------------------------------------------------------


def fixtures_page(session: Session) -> S.FplFixturesResponse:
    b = load_board(session)
    return S.FplFixturesResponse(
        gws=b.gws, clubs=[S.ClubFix.model_validate(c) for c in A.club_fixtures(b.players)]
    )


def teams_page(session: Session) -> S.FplTeamsResponse:
    b = load_board(session)
    gw = b.gws[0] if b.gws else 0
    now = datetime.now(UTC)
    doc = get_document(session, news.key(gw)) or {}
    written, against = doc.get("clubs") or {}, doc.get("against") or {}
    clubs = []
    for d in A.club_dossiers(b.players):
        lineup = L.predict([p for p in b.players if p.team == d.team])
        pitch = arrange(lineup.xi)
        clubs.append(S.ClubDossier(
            team=d.team, fixtures=[S.ClubCell.model_validate(c) for c in d.fixtures],
            avg_fdr=d.avg_fdr,
            shapes=[S.Shape(name=name, chance=chance) for name, chance in lineup.shapes],
            probable_xi=outs(lineup.xi), others=outs(lineup.others), formation=pitch.formation,
            pitch=[[S.PitchSpot(ext_id=p.ext_id, x=x) for p, x in row] for row in pitch.rows],
            set_pieces={k: outs(v) for k, v in d.set_pieces.items()},
            doubts=outs(d.doubts), key_players=outs(d.key_players),
            news=[S.NewsLink.model_validate(a) for a in
                  news.links(written.get(d.team, []), gw, now, against.get(d.team, ()))],
        ))
    return S.FplTeamsResponse(my_ids=[p.ext_id for p in b.my_squad], clubs=clubs)


# ---- start chances --------------------------------------------------------------------------

MOVED = 0.1  # a smaller change in start chance isn't listed
LIKELY = 0.85


def starts_page(session: Session) -> S.FplStartsResponse:
    b = load_board(session)
    moved = [(p.p_start - p.start_was, p) for p in b.players if p.start_was is not None]
    up = sorted((m for m in moved if m[0] >= MOVED - 1e-9), key=lambda m: (-m[0], -m[1].proj))
    down = sorted((m for m in moved if m[0] <= -MOVED + 1e-9), key=lambda m: (m[0], -m[1].ros))
    free = [p for p in b.players if p.available and p.p_start >= LIKELY]
    order = list(FPL_ROSTER)
    return S.FplStartsResponse(
        gw=b.league.current_round if b.league else None,
        compared=bool(moved),
        squad=outs(sorted(b.my_squad, key=lambda p: (order.index(p.pos), -p.p_start))),
        risers=outs([p for _, p in up[:12]]),
        fallers=outs([p for _, p in down[:12]]),
        free=outs(sorted(free, key=lambda p: -p.proj)[:12]),
    )


def start_record(session: Session) -> S.FplStartRecord:
    """How the start chances turned out in the gameweeks since they are kept."""
    kept = sorted(((int(gw), r) for gw, r in (get_document(session, Docs.FPL_START_RECORD) or {}).items()), reverse=True)
    bands = []
    for i, lo in reversed(list(enumerate((0.0, *BANDS)))):
        n, said, did = (sum(r["bands"][i][k] for _, r in kept) for k in range(3))
        if n:
            bands.append(S.StartBand(lo=lo, players=int(n), said=round(said / n, 3), started=round(did / n, 3)))
    return S.FplStartRecord(
        weeks=[S.StartWeek(gw=gw, **{k: r[k] for k in ("places", "right", "same", "misses")}) for gw, r in kept],
        bands=bands)


# ---- optimizer ------------------------------------------------------------------------------


def waiver_times(session: Session, b: Board) -> dict[str, Any] | None:
    """When claims close and the lineup locks (`waivers_at`, `deadline`), for the
    gameweek you're planning."""
    doc = get_document(session, Docs.FPL_WAIVERS)
    return doc if isinstance(doc, dict) and b.gws and doc.get("gw") == b.gws[0] else None


def waiver_plan(b: Board, plan: Sequence[A.Claim], times: Mapping[str, Any] | None,
                later: A.Claim | None = None) -> S.WaiverPlan:
    def claim(c: A.Claim) -> S.WaiverClaim:
        return S.WaiverClaim(in_=out(c.in_), out=out(c.out), gain=c.gain, gain_all=c.gain_all, backup=c.backup)

    claims, more = [claim(c) for c in plan], claim(later) if later else None
    if not times:
        return S.WaiverPlan(claims=claims, later=more)
    order = times["order"]
    return S.WaiverPlan(
        gw=times["gw"], closes_at=times["waivers_at"], deadline=times["deadline"], managers=len(order),
        place=order.index(b.my_entry_id) + 1 if b.my_entry_id in order else None, claims=claims, later=more)


def optimizer_page(session: Session, now: datetime | None = None) -> S.FplOptimizerResponse:
    b = load_board(session)
    squad = b.my_squad
    mine = {p.ext_id for p in squad}
    gws = b.gws
    lineup = recommend(squad)
    free = [p for p in b.players if p.available and p.ext_id not in mine]
    per_gw = [
        float(sum(p.gw_xpts(i) for p in A.best_xi(squad, A._gw_score(i)).xi))
        for i in range(len(gws))
    ] if lineup else []
    times = waiver_times(session, b)
    plan = A.waiver_plan(squad, free) if lineup else []
    # Only the first claim is likely to go through. Once they have run, whoever
    # is still free is yours to add.
    closed = times is not None and datetime.fromisoformat(times["waivers_at"]) <= (now or datetime.now(UTC))
    after = recommend(A.with_pickups(squad, plan if closed else plan[:1])) if plan else None
    targets: dict[str, list[S.FplPlayer]] = {}
    for pos in ("ALL", *POS_ORDER):
        pool = [p for p in free if pos == "ALL" or p.pos == pos]
        targets[pos] = outs(A.sort_players(pool, "proj")[:30])
    return S.FplOptimizerResponse(
        gws=gws,
        squad=outs(sorted(squad, key=lambda p: (POS_ORDER.index(p.pos) if p.pos in POS_ORDER else 9,
                                                -p.horizon))),
        best_xi_totals=per_gw,
        best_xi_horizon=A.squad_horizon(squad, range(len(gws))) if lineup else 0.0,
        targets=targets,
        waivers=waiver_plan(b, plan, times, A.for_later(squad, free, plan) if lineup else None),
        lineup=lineup_view(b, lineup, (), times) if lineup else None,
        lineup_after=lineup_view(b, after, mine, times) if after else None,
        stash=outs(A.stash_candidates(b.players, mine)),
    )


# ---- rivals -----------------------------------------------------------------------------------


def _manager_out(m: A.Manager) -> S.Manager:
    return S.Manager(
        entry_id=m.entry_id, name=m.name, is_mine=m.is_mine, players=outs(m.players),
        by_pos={k: outs(v) for k, v in m.by_pos.items()},
        total_medium=m.total_medium, total_season=m.total_season,
    )


def _next_gw_points(p: FplPlayer) -> float:
    return p.gws[0].xpts if p.gws else p.proj


def rivals_page(session: Session) -> S.FplRivalsResponse:
    b = load_board(session)
    managers = b.managers()
    me = next((m for m in managers if m.is_mine), None)
    mine = {p.ext_id for p in me.players} if me else set()

    def proj(m: A.Manager) -> float:
        return sum(_next_gw_points(p) for p in A.best_xi(m.players, _next_gw_points).xi)

    rivals = sorted(
        (
            S.RivalProjection(
                entry_id=m.entry_id, name=m.name, proj=proj(m),
                diffs=outs(sorted((p for p in m.players if p.ext_id not in mine),
                                  key=lambda p: -p.ros)[:4]),
            )
            for m in managers
            if not m.is_mine
        ),
        key=lambda r: -r.proj,
    ) if me else []
    claims = A.predict_claims(managers, b.players, b.my_entry_id)
    return S.FplRivalsResponse(
        my_proj=proj(me) if me else 0.0,
        rivals=rivals,
        claims=[
            S.ClaimPrediction(rival_name=c.rival_name, weak_pos=c.weak_pos,
                              weak_starter=c.weak_starter, target=out(c.target), gain=c.gain)
            for c in claims
        ],
        managers=[_manager_out(m) for m in managers],
    )


# ---- standings ----------------------------------------------------------------------------------


def simulate_season(
    entries: Sequence[tuple[str, float, float]],
    gws_left: int,
    iters: int = 4000,
    rng: np.random.Generator | None = None,
) -> dict[str, tuple[float, float, float]] | None:
    """Monte Carlo a total-points season: each team's remaining gameweeks drawn
    from its best-XI per-GW rate (ROS ÷ GWs left) with a ~32% spread (a draft
    XI is far less boom/bust than one player). entries: (id, now, ros).
    Returns id -> (first %, top-half %, mean rank)."""
    if gws_left < 1 or len(entries) < 2 or all(ros <= 0 for _, _, ros in entries):
        return None
    rng = rng or np.random.default_rng()
    n = len(entries)
    per_gw = np.array([ros / gws_left for _, _, ros in entries])
    now = np.array([now for _, now, _ in entries])
    draws = np.maximum(0, rng.normal(per_gw, 0.32 * per_gw + 4, size=(iters, gws_left, n)))
    finals = now[None, :] + draws.sum(axis=1)
    order = np.argsort(-finals, axis=1, kind="stable")
    rank = np.empty_like(order)
    rank[np.arange(iters)[:, None], order] = np.arange(n)[None, :]
    half = math.ceil(n / 2)
    return {
        eid: (
            float((rank[:, i] == 0).mean() * 100),
            float((rank[:, i] < half).mean() * 100),
            float(rank[:, i].mean() + 1),
        )
        for i, (eid, _, _) in enumerate(entries)
    }


def standings_page(session: Session) -> S.FplStandingsResponse:
    b = load_board(session)
    managers = b.managers()
    by_entry = {m.entry_id: m for m in managers}
    is_h2h = bool(b.league and b.league.scoring == "h")
    next_gw = b.gws[0] if b.gws else 0
    gws_left = max(1, 39 - (next_gw or 1))

    base = []
    for e in b.entries:
        mg = by_entry.get(e.entry_id)
        # the bench scores nothing: fifteen players would favour deep squads
        ros = round1(A.xi_value(mg.players, "season")) if mg else 0.0
        base.append((e, ros, (e.total or 0) + ros))
    proj_order = sorted(base, key=lambda t: -t[2])
    proj_rank = {t[0].entry_id: i + 1 for i, t in enumerate(proj_order)}
    leader_final = proj_order[0][2] if proj_order else 0.0
    odds = None if is_h2h else simulate_season(
        [(e.entry_id, float(e.total or 0), ros) for e, ros, _ in base], gws_left
    )
    rows = [
        S.FplStandingRow(
            entry_id=e.entry_id, name=e.name, rank=e.rank or 0, total=e.total or 0,
            wins=e.wins, draws=e.draws, losses=e.losses, ros=ros, final_pts=final,
            proj_rank=proj_rank[e.entry_id], gap=leader_final - final, mine=e.is_mine,
            first_pct=odds[e.entry_id][0] if odds else None,
            top_half_pct=odds[e.entry_id][1] if odds else None,
            mean_rank=odds[e.entry_id][2] if odds else None,
        )
        for e, ros, final in sorted(base, key=lambda t: t[0].rank or 0)
    ]

    path = None
    me_row = next((r for r in rows if r.mine), None)
    if me_row and rows:
        ahead = sorted((r for r in rows if r.final_pts > me_row.final_pts), key=lambda r: r.final_pts)
        leader = max(rows, key=lambda r: r.final_pts)
        my_mg = by_entry.get(me_row.entry_id)
        xi_ros = [p.ros for p in A.best_xi(my_mg.players).xi] if my_mg else []
        worst = min(xi_ros) if xi_ros else 0.0
        mine_ids = {p.ext_id for p in my_mg.players} if my_mg else set()
        fa = sorted((p for p in b.players if p.available and p.ext_id not in mine_ids
                     and not p.unavailable), key=lambda p: -p.ros)
        best_fa = fa[0] if fa else None
        move = best_fa if best_fa and best_fa.ros - worst > 20 else None
        path = S.Path(
            proj_rank=me_row.proj_rank,
            to_next=js_round(ahead[0].final_pts - me_row.final_pts) if ahead else 0,
            next_name=ahead[0].name if ahead else None,
            to_leader=js_round(leader.final_pts - me_row.final_pts),
            leader_name=leader.name,
            move_name=move.name if move else None,
            move_gain=js_round(move.ros - worst) if move else None,
        )

    schedule: list[S.H2hFixture] = []
    if is_h2h:
        upcoming = session.scalars(
            select(M.Matchup)
            .where(M.Matchup.sport == "fpl", M.Matchup.finished.is_(False), M.Matchup.round >= next_gw)
            .order_by(M.Matchup.round)
            .limit(10)
        )

        def proj_gw(mg: A.Manager | None, gi: int) -> float:
            if mg is None:
                return 0.0
            return sum(p.gw_xpts(gi) for p in A.best_xi(mg.players, lambda p: p.gw_xpts(gi)).xi)

        for m in upcoming:
            gi = m.round - next_gw
            hm, am = by_entry.get(m.home_entry), by_entry.get(m.away_entry)
            hp, ap = proj_gw(hm, gi), proj_gw(am, gi)
            lean = "toss-up" if abs(hp - ap) < 4 else m.home_name if hp > ap else m.away_name
            schedule.append(S.H2hFixture(
                gw=m.round, home=m.home_name, away=m.away_name, home_proj=hp, away_proj=ap,
                mine=bool((hm and hm.is_mine) or (am and am.is_mine)), lean=lean,
            ))
    return S.FplStandingsResponse(
        is_h2h=is_h2h, gws_left=gws_left, simulated=odds is not None, rows=rows, path=path,
        schedule=schedule,
    )


# ---- trades ------------------------------------------------------------------------------------


def trade_lab(session: Session, horizon: str) -> S.FplTradeLab:
    b = load_board(session)
    managers = b.managers()
    me = next((m for m in managers if m.is_mine), None)
    rivals = [m for m in managers if not m.is_mine]
    owners = {m.entry_id: (m.name, {p.ext_id for p in m.players}) for m in rivals}
    ideas = A.trade_ideas(me.players, b.players, owners, 4, horizon) if me else []
    return S.FplTradeLab(
        horizon=horizon,  # type: ignore[arg-type]
        me=_manager_out(me) if me else None,
        rivals=[_manager_out(m) for m in rivals],
        suggestions=[
            S.FplTradeIdea(rival_name=t.rival_name, give=outs(t.give), get=outs(t.get),
                        my_gain=t.my_gain, their_gain=t.their_gain)
            for t in ideas
        ],
    )


def evaluate_trade(session: Session, give: Sequence[str], get: Sequence[str]) -> S.FplTradeEvaluation:
    b = load_board(session)
    me = next((m for m in b.managers() if m.is_mine), None)
    ev = A.evaluate_trade(
        [b.by_id[x] for x in give if x in b.by_id],
        [b.by_id[x] for x in get if x in b.by_id],
        me.players if me else [],
    )
    return S.FplTradeEvaluation.model_validate(ev)
