"""Champions League pages, assembled from the database.

Ported from the old web app (lib/ucl/queries.ts and the logic that lived
inline in the page components): the player/squad/fixture queries, team
dossiers, the captaincy verdict and the pre-deadline checklist.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import Select, and_, func, select
from sqlalchemy.orm import Session, aliased

from fantasy.api.schemas import ucl as S
from fantasy.api.schemas.common import CheckItem
from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core.store import get_document
from fantasy.football.fdr import blended_rate, pos_fdr
from fantasy.football.formation import pick_formation_xi
from fantasy.football.jsmath import round1
from fantasy.leagues.ucl import rules, start_reasons
from fantasy.leagues.ucl.model.in_play import CLOSE_CALL, EARLY_CAPTAIN
from fantasy.leagues.ucl.model.projections import MIN_XG_MINUTES
from fantasy.leagues.ucl.types import Official

XG_MIN_MINUTES = MIN_XG_MINUTES  # the bar the projection model trusts a matched xG sample at
XG_MIN_MATCHES = 3
POSITIONS = ("GK", "DEF", "MID", "FWD")


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


# ---- matchday -----------------------------------------------------------------------


def current_matchday(session: Session) -> int:
    league = session.get(M.League, "ucl")
    if league and league.current_round:
        return league.current_round
    md = session.scalar(select(func.max(M.Fixture.matchday)))
    return int(md or 1)


def undrawn(session: Session) -> str | None:
    """What to say after a round until UEFA has the next one's matches: there's
    nothing to advise then. None while there is."""
    md = current_matchday(session)
    states = set(session.scalars(select(M.Fixture.status).where(M.Fixture.matchday == md)))
    if states - {"finished"}:
        return None
    md += bool(states)  # until the draw, UEFA may keep the last one as the current one
    known = session.scalar(select(func.count()).where(M.Fixture.matchday == md))
    if known or not rules.LEAGUE_PHASE < md <= rules.FINAL:
        return None
    return (f"The matches of matchday {md} ({rules.round_of(md).name}) aren't known yet. "
            "The advice comes once UEFA lists them.")


# ---- players -------------------------------------------------------------------------


def _confirmed(components: dict[str, Any] | None) -> Official | None:
    v = (components or {}).get("confirmed")
    return "start" if v == 1 else "bench" if v == -1 else "out" if v == -2 else None


def _player_row(cls: type[S.PlayerRow], r: Any, **extra: Any) -> Any:
    p, team_name = r.Player, r.team_name
    pr: M.Projection | None = r.Projection
    fm: M.PlayerForm | None = r.PlayerForm
    st: M.PlayerStat | None = r.PlayerStat
    if fm and not fm.team_ok and pr and pr.p_start > 0:
        fm = st = None  # a namesake's numbers (see pipeline._drop_namesakes)
    usable = bool(st and st.matches >= XG_MIN_MATCHES and st.minutes >= XG_MIN_MINUTES)
    comps = pr.components if pr and isinstance(pr.components, dict) else None
    conf = _confirmed(comps)
    if conf == "start":
        start_pct: float | None = 1.0
    elif conf:
        start_pct = 0.0
    else:
        start_pct = pr.p_start if pr else (fm.start_prob if fm else None)
    role = fm.role if fm else None
    row = cls(
        player_id=p.uefa_player_id,
        name=p.name,
        position=p.position,
        team_id=p.team_id,
        team_name=team_name,
        price=p.price,
        selected_pct=p.selected_pct,
        status_code=p.status_code,
        status_detail=p.status_detail,
        uefa_form=p.uefa_form,
        price_momentum=p.price_momentum,
        set_piece=p.set_piece,
        xpts=pr.xpts if pr else None,
        xpts_captain=pr.xpts_captain if pr else None,
        xpts_high=pr.xpts_high if pr else None,
        xpts_low=pr.xpts_low if pr else None,
        value=pr.value if pr else None,
        p_start=pr.p_start if pr else None,
        exp_minutes=pr.exp_minutes if pr else None,
        components=comps,
        role=role,
        role_note=fm.role_note if fm else None,
        team_ok=fm.team_ok if fm else None,
        start_prob=fm.start_prob if fm else None,
        hot_score=fm.hot_score if fm else None,
        recent_goals=fm.recent_goals if fm else None,
        recent_assists=fm.recent_assists if fm else None,
        recent_starts=fm.recent_starts if fm else None,
        recent_matches=fm.recent_matches if fm else None,
        recent_minutes=fm.recent_minutes if fm else None,
        npxg90=st.npxg90 if usable and st else None,
        xa90=st.xag90 if usable and st else None,
        xgi90=(st.npxg90 + st.xag90) if usable and st else None,
        shots90=st.shots90 if usable and st else None,
        xg_matches=st.matches if st else None,
        xg_minutes=st.minutes if st else None,
        confirmed=conf,
        start_pct=start_pct,
        start_disagreement=0.0 if conf else float((comps or {}).get("start_disagreement") or 0.0),
        leverage_role=role if role and role != p.position and role in ("FWD", "MID") else None,
        recent_goal_involvements=(
            (fm.recent_goals or 0) + (fm.recent_assists or 0)
            if fm and fm.recent_matches
            else None
        ),
        **extra,
    )
    row.start_why = start_reasons.why(row, comps)
    return row


def _player_select(
    matchday: int,
) -> Select[M.Player, str, M.Projection, M.PlayerForm, M.PlayerStat]:
    return (
        select(M.Player, M.Team.name.label("team_name"), M.Projection, M.PlayerForm, M.PlayerStat)
        .join(M.Team, M.Team.uefa_team_id == M.Player.team_id)
        .outerjoin(
            M.Projection,
            and_(
                M.Projection.player_id == M.Player.uefa_player_id,
                M.Projection.matchday == matchday,
            ),
        )
        .outerjoin(M.PlayerForm, M.PlayerForm.player_id == M.Player.uefa_player_id)
        .outerjoin(
            M.PlayerStat,
            and_(
                M.PlayerStat.player_id == M.Player.uefa_player_id,
                M.PlayerStat.scope == "combined",
            ),
        )
    )


def projected_players(
    session: Session,
    matchday: int,
    *,
    position: str | None = None,
    max_price: float | None = None,
    min_price: float | None = None,
    search: str | None = None,
    limit: int = 100,
) -> list[S.PlayerRow]:
    q = _player_select(matchday).where(M.Projection.matchday == matchday)
    if position:
        q = q.where(M.Player.position == position)
    if max_price is not None:
        q = q.where(M.Player.price <= max_price)
    if min_price is not None:
        q = q.where(M.Player.price >= min_price)
    if search:
        q = q.where(M.Player.name.ilike(f"%{search}%"))
    q = q.order_by(M.Projection.xpts.desc()).limit(limit)
    return [_player_row(S.PlayerRow, r) for r in session.execute(q)]


def all_players(session: Session, matchday: int) -> list[S.PlayerRow]:
    return [_player_row(S.PlayerRow, r) for r in session.execute(_player_select(matchday))]


def my_squad(session: Session, matchday: int) -> list[S.UclSquadRow]:
    """Your squad for a matchday with that matchday's numbers. Before you've changed
    anything for a coming matchday, that is the squad of the one before."""
    from fantasy.leagues.ucl import team

    picks = {p.player_id: p for p in team.planned(session, matchday).picks}
    out = []
    for r in session.execute(_player_select(matchday).where(M.Player.uefa_player_id.in_(picks))):
        sq = picks[r.Player.uefa_player_id]
        out.append(
            _player_row(
                S.UclSquadRow, r, is_starter=sq.is_starter, is_captain=sq.is_captain,
                is_vice=sq.is_vice, bench_order=sq.bench_order, purchase_price=sq.purchase_price,
            )
        )
    return out


def players_page(
    session: Session,
    *,
    position: str | None,
    max_price: float | None,
    search: str | None,
    limit: int,
) -> S.UclPlayersResponse:
    md = current_matchday(session)
    rows = projected_players(
        session, md, position=position, max_price=max_price, search=search, limit=limit
    )
    owned = [r.player_id for r in my_squad(session, md)]
    return S.UclPlayersResponse(matchday=md, owned_ids=owned, players=rows)


# ---- fixtures ---------------------------------------------------------------------------


def fixtures(session: Session, matchday: int) -> list[S.FixtureRow]:
    home, away = aliased(M.Team), aliased(M.Team)
    q = (
        select(M.Fixture, home, away)
        .join(home, home.uefa_team_id == M.Fixture.home_team_id)
        .join(away, away.uefa_team_id == M.Fixture.away_team_id)
        .where(M.Fixture.matchday == matchday)
        .order_by(M.Fixture.kickoff)
    )
    return [
        S.FixtureRow(
            match_id=f.uefa_match_id, matchday=f.matchday, kickoff=_iso(f.kickoff),
            status=f.status, home_team=h.name, away_team=a.name,
            home_goals=f.home_goals, away_goals=f.away_goals,
        )
        for f, h, a in session.execute(q).tuples()
    ]


def fixture_ticker(session: Session, from_md: int, ahead: int = 5) -> list[S.TickerRow]:
    """Colour-coded fixture difficulty for every club over the next matchdays."""
    home, away = aliased(M.Team), aliased(M.Team)
    q = (
        select(M.Fixture, home, away)
        .join(home, home.uefa_team_id == M.Fixture.home_team_id)
        .join(away, away.uefa_team_id == M.Fixture.away_team_id)
        .where(M.Fixture.matchday.between(from_md, from_md + ahead - 1))
        .order_by(M.Fixture.matchday, M.Fixture.kickoff)
    )
    rows: dict[int, S.TickerRow] = {}

    def ensure(t: M.Team) -> S.TickerRow:
        if t.uefa_team_id not in rows:
            rows[t.uefa_team_id] = S.TickerRow(
                team_id=t.uefa_team_id, team=t.name, code=t.code or "", cells=[], avg_difficulty=0
            )
        return rows[t.uefa_team_id]

    for f, h, a in session.execute(q).tuples():
        for own, opp, is_home in ((h, a, True), (a, h, False)):
            att = pos_fdr(opp.attack_rating, opp.defence_rating, is_home, "FWD", "ucl",
                          own.attack_rating, own.defence_rating)
            dfn = pos_fdr(opp.attack_rating, opp.defence_rating, is_home, "DEF", "ucl",
                          own.attack_rating, own.defence_rating)
            ensure(own).cells.append(
                S.TickerCell(
                    matchday=f.matchday, opp=opp.name, opp_code=opp.code or "", home=is_home,
                    difficulty=blended_rate(opp.attack_rating, opp.defence_rating, is_home),
                    att_difficulty=att.att, def_difficulty=dfn.def_, kickoff=_iso(f.kickoff),
                )
            )
    out = list(rows.values())
    for r in out:
        r.cells.sort(key=lambda c: c.matchday)
        r.avg_difficulty = sum(c.difficulty for c in r.cells) / len(r.cells) if r.cells else 0.0
    return sorted(out, key=lambda r: (r.avg_difficulty, r.team.casefold()))


def fixtures_page(session: Session, ahead: int = 5) -> S.UclFixturesResponse:
    md = current_matchday(session)
    drawn = session.scalars(select(M.Fixture.matchday).distinct().where(M.Fixture.matchday.between(md, md + ahead - 1)))
    return S.UclFixturesResponse(matchdays=sorted(drawn) or [md], rows=fixture_ticker(session, md, ahead))


def _playing(session: Session, matchday: int) -> set[int]:
    """The clubs with a match on it."""
    F = M.Fixture
    return {club for pair in session.execute(select(F.home_team_id, F.away_team_id).where(F.matchday == matchday)).tuples()
            for club in pair}


# ---- team watch ------------------------------------------------------------------------


def _start_score(p: S.PlayerRow) -> float:
    if p.confirmed in ("bench", "out"):
        return 0.0
    if p.confirmed == "start":
        return max(0.99, p.p_start if p.p_start is not None else 0.99)
    s = p.p_start if p.p_start is not None else p.start_prob
    if s is not None and s > 0:
        return s
    return max(0.12, min(0.7, (p.xpts or 0) / 6))


def _tier(atk: float, dfn: float) -> str:
    s = atk - (dfn - 1)
    if s >= 1.35:
        return "elite"
    if s >= 1.1:
        return "strong"
    if s >= 0.95:
        return "mid"
    if s >= 0.8:
        return "weak"
    return "minnow"


LIKELY = 0.65  # below this, one of the most picked players gets a warning
MOST_PICKED = 60


def starts_page(session: Session) -> S.UclStartsResponse:
    """Your squad's start chances, and the most picked players who may well not start."""
    md = current_matchday(session)
    squad = my_squad(session, md)
    mine, playing = {p.player_id for p in squad}, _playing(session, md)
    popular = sorted((p for p in all_players(session, md) if p.team_id in playing),
                     key=lambda p: (-p.selected_pct, p.name))[:MOST_PICKED]
    return S.UclStartsResponse(
        matchday=md,
        squad=sorted(squad, key=lambda p: (not p.is_starter, p.bench_order, -(p.start_pct or 0.0), p.name)),
        doubts=[p for p in popular if p.player_id not in mine and p.team_ok is not False
                and p.start_pct is not None and p.start_pct < LIKELY],
    )


def teams_page(session: Session) -> S.UclTeamsResponse:
    md = current_matchday(session)
    ticker = {r.team_id: r for r in fixture_ticker(session, md, 5)}
    by_team: dict[int, list[S.PlayerRow]] = {}
    for p in all_players(session, md):
        by_team.setdefault(p.team_id, []).append(p)

    def has_tag(p: S.PlayerRow, tag: str) -> bool:
        return tag in [s.strip() for s in (p.set_piece or "").split(",")]

    out = []
    for t in session.scalars(select(M.Team).order_by(M.Team.name)):
        roster = by_team.get(t.uefa_team_id, [])
        tk = ticker.get(t.uefa_team_id)
        if ticker and not tk:
            continue  # out, or resting until the round of 16
        pool = [p for p in roster if p.team_ok is not False and p.status_code < 2]
        picked = pick_formation_xi(
            pool,
            is_gk=lambda p: p.position == "GK",
            is_def=lambda p: p.position == "DEF",
            is_mid=lambda p: p.position == "MID",
            is_fwd=lambda p: p.position == "FWD",
            score=_start_score,
        )
        out.append(
            S.TeamDossier(
                team_id=t.uefa_team_id, team=t.name, code=t.code or "",
                attack_rating=t.attack_rating, defence_rating=t.defence_rating,
                tier=_tier(t.attack_rating, t.defence_rating),
                fixtures=tk.cells if tk else [], avg_difficulty=tk.avg_difficulty if tk else 0.0,
                probable_xi=picked.xi, bench=picked.bench,
                set_pieces={
                    "pk": [p for p in roster if has_tag(p, "PK")],
                    "fk": [p for p in roster if has_tag(p, "FK")],
                    "ck": [p for p in roster if has_tag(p, "CK")],
                },
                doubts=sorted(
                    (p for p in roster if p.status_code >= 1),
                    key=lambda p: (-p.status_code, -(p.xpts or 0)),
                ),
                moved_on=[p for p in roster if p.team_ok is False],
                top_picks=sorted(
                    (p for p in roster if (p.xpts or 0) > 0), key=lambda p: -(p.xpts or 0)
                )[:5],
            )
        )
    out.sort(key=lambda d: (d.avg_difficulty, d.team.casefold()))
    return S.UclTeamsResponse(matchday=md, teams=out)


# ---- captaincy + checklist ----------------------------------------------------------------


def best_xi_plus_captain(rows: Sequence[S.UclSquadRow]) -> float:
    """Best eleven UEFA would allow plus the captain doubled (the flagged captain
    if he made the XI, else the top scorer)."""
    xi = pick_formation_xi(
        rows,
        is_gk=lambda r: r.position == "GK",
        is_def=lambda r: r.position == "DEF",
        is_mid=lambda r: r.position == "MID",
        is_fwd=lambda r: r.position == "FWD",
        score=lambda r: r.xpts or 0.0,
    ).xi
    base = sum(r.xpts or 0 for r in xi)
    cap = next((r for r in xi if r.is_captain), None)
    bonus = (cap.xpts or 0) if cap else max((r.xpts or 0 for r in xi), default=0.0)
    return round1(base + bonus)


def _for(opt: S.OptimizerOutput | None, matchday: int) -> S.OptimizerOutput | None:
    """The advice, unless it's about a squad you'll only have on another matchday."""
    return None if opt and opt.with_transfers and opt.matchday != matchday else opt


def _projected(squad: Sequence[S.UclSquadRow], opt: S.OptimizerOutput | None) -> float:
    return round1(opt.optimised_xpts) if opt and opt.with_transfers else best_xi_plus_captain(squad)


def captaincy_verdict(
    captains: S.CaptainAnalysis,
    squad_ids: set[int],
    current_captain_id: int | None,
    current_captain: S.CaptainCandidate | None = None,
) -> S.CaptaincyVerdict | None:
    """The armband as a KEEP / CHANGE / SET call on expected points. `pick` is the
    captain to have: on KEEP, the one you've set."""
    cands = [c for c in captains.candidates if c.player_id in squad_ids]
    if not cands:
        return None

    def in_squad(c: S.CaptainCandidate | None) -> S.CaptainCandidate | None:
        return c if c and c.player_id in squad_ids else None

    diff = in_squad(captains.differential_pick)
    def worth(c: S.CaptainCandidate) -> float:
        return c.ev + (2 * EARLY_CAPTAIN if c.early else 0.0)

    pick = max(cands, key=worth)
    top = max(cands, key=lambda c: c.ev)
    why = "highest expected points" if pick.ev >= top.ev else (
        f"he plays first: if it goes badly, {top.name} can still take the armband")
    current = next((c for c in cands if c.player_id == current_captain_id), None)
    if current is None and current_captain_id is not None and current_captain is not None:
        # a captain is set but the model didn't shortlist him: still judge the move
        current = current_captain
    rec: Literal["keep", "change", "set"]
    if current is None:
        rec = "set"
    elif pick.player_id != current.player_id and round(worth(pick) - worth(current), 2) >= 2 * CLOSE_CALL:
        rec = "change"
    else:
        rec = "keep"
        if pick.player_id != current.player_id:
            pick, why = current, f"too close to call with {pick.name}"
    return S.CaptaincyVerdict(
        recommendation=rec, pick=pick, current=current, why=why,
        differential=diff if diff and diff.player_id != pick.player_id else None,
        rows=sorted(cands, key=lambda c: -c.ev)[:4],
    )


def _as_candidate(r: S.UclSquadRow | None) -> S.CaptainCandidate | None:
    if r is None:
        return None
    x = r.xpts or 0.0
    return S.CaptainCandidate(
        player_id=r.player_id, name=r.name, team=r.team_name, position=r.position,
        ev=round(2 * x, 2), ceiling=round(2 * (r.xpts_high or x), 2),
        floor=round(2 * (r.xpts_low or x), 2), owned=round(r.selected_pct, 1),
    )


def captain_call(
    squad: Sequence[S.UclSquadRow], opt: S.OptimizerOutput | None,
) -> S.CaptaincyVerdict | None:
    """The one answer to "who should be captain", for every place that names him."""
    ids = {p.player_id for p in (squad if not opt or not opt.with_transfers else (*opt.best_xi, *opt.bench))}
    cap = next((r for r in squad if r.is_captain and r.player_id in ids), None)  # if he stays
    return captaincy_verdict(
        opt.captains if opt and opt.captains else S.CaptainAnalysis(),
        ids,
        cap.player_id if cap else None,
        current_captain=_as_candidate(cap),
    )


def new_squad_text(opt: S.OptimizerOutput) -> str:
    return (f"Pick a new squad for matchday {opt.matchday}: every transfer is free, and {len(opt.transfers)} "
            f"changes bring {round(opt.optimised_xpts - opt.baseline_xpts)} points more")


def pre_deadline_checklist(
    squad: Sequence[S.UclSquadRow], opt: S.OptimizerOutput | None, verdict: S.CaptaincyVerdict | None,
    playing: Collection[int] | None = None,
) -> list[CheckItem]:
    """`playing`: the clubs with a match on this matchday, in the knockout rounds not all of yours."""
    if opt and opt.rebuild:
        return [CheckItem(ok=False, text=f"{new_squad_text(opt)} — see Optimizer", href="/ucl/optimizer")]
    checks: list[CheckItem] = []
    cap = next((r for r in squad if r.is_captain), None)
    change = verdict is not None and verdict.recommendation == "change"
    if opt and opt.with_transfers and verdict and (not cap or cap.player_id != verdict.pick.player_id):
        change, text = True, f"Captain after the suggested transfers: {verdict.pick.name}"
    elif cap and verdict and change:
        text = f"Captain is {cap.name} — model prefers {verdict.pick.name}"
    else:
        text = f"Captain set ({cap.name})" if cap else "No captain set"
    checks.append(CheckItem(ok=cap is not None and not change, text=text))
    starters = [r for r in squad if r.is_starter]

    def flagged(r: S.UclSquadRow) -> bool:
        if r.confirmed:
            return r.confirmed != "start"
        return (r.status_code or 0) >= 1 or (r.start_pct if r.start_pct is not None else 1) < 0.5

    idle = [r for r in starters if playing is not None and r.team_id not in playing]
    if idle:
        checks.append(CheckItem(ok=False, text=f"{len(idle)} starter(s) without a match: " + ", ".join(r.name for r in idle)))
    flags = [r for r in starters if r not in idle and flagged(r)]
    checks.append(CheckItem(
        ok=not flags,
        text=f"{len(flags)} starter(s) benched / injured / rotation risk: "
        + ", ".join(r.name for r in flags)
        if flags else "No injury or rotation flags in your XI",
    ))
    full = len(starters) >= 11
    checks.append(CheckItem(ok=full, text="Full XI selected" if full else f"Only {len(starters)} starters set"))
    timing = opt.matchday_timing if opt else None
    # the captain has to start
    names = {r.name for r in squad if not verdict or r.player_id != verdict.pick.player_id}
    live_opts = [n for n in (timing.live_options if timing else []) if n in names]
    if timing and timing.days > 1 and live_opts:
        checks.append(CheckItem(
            ok=True,
            text=f"Bench your day-{timing.days} players as live options: {', '.join(live_opts[:3])}",
        ))
    if opt and opt.transfers:
        checks.append(CheckItem(
            ok=False, text=f"{len(opt.transfers)} transfer(s) suggested — see Optimizer",
            href="/ucl/optimizer",
        ))
    return checks


# ---- documents -----------------------------------------------------------------------------


def optimizer_output(session: Session) -> S.OptimizerOutput | None:
    doc = get_document(session, Docs.UCL_OPTIMIZER)
    return S.OptimizerOutput.model_validate(doc) if doc else None


def live_state(session: Session) -> S.LiveState | None:
    doc = get_document(session, Docs.UCL_LIVE_STATE)
    if not doc or not isinstance(doc.get("squad"), list):
        return None
    return S.LiveState.model_validate(doc)


def live_history(session: Session, matchday: int) -> list[S.LiveSnapshotPoint]:
    """The in-play graph, first kickoff to final whistle. Snapshots taken after
    the matchday finished add nothing, so the graph stops at the first one."""
    rows = session.scalars(
        select(M.LiveSnapshot)
        .where(M.LiveSnapshot.matchday == matchday)
        .order_by(M.LiveSnapshot.captured_at)
        .limit(400)
    )
    out: list[S.LiveSnapshotPoint] = []
    for r in rows:
        out.append(S.LiveSnapshotPoint(
            captured_at=r.captured_at.isoformat(), secured=r.secured, projected=r.projected,
            pre_match=r.pre_match, state=r.state,
        ))
        if r.state == "finished":
            break
    return out


# ---- overview ----------------------------------------------------------------------------


def overview(session: Session) -> S.UclOverview:
    md = current_matchday(session)
    league = session.get(M.League, "ucl")
    live = live_state(session)
    # the live document may be for a just-finished matchday during the
    # roll-over window: key its history off its own matchday, and
    # everything about the squad (opponents, fixtures) off the current one
    live_md = live.matchday if live else md
    squad = my_squad(session, md)
    fx = fixtures(session, md)
    opt = _for(optimizer_output(session), md)
    deadline = _iso(league.deadline) if league else None
    waiting = undrawn(session)
    if not squad or (waiting and not (fx and live)):
        return S.UclOverview(
            matchday=md, deadline_iso=deadline, has_squad=bool(squad), waiting=waiting, cards=None, live=live,
            live_history=live_history(session, live_md) if live and squad else [], captaincy=None, checklist=[],
            squad=[], fixtures_matchday=md, fixtures=fx,
        )

    ctx: dict[str, tuple[str, bool, M.Team, M.Team]] = {}
    teams = {t.uefa_team_id: t for t in session.scalars(select(M.Team))}
    for f in session.scalars(select(M.Fixture).where(M.Fixture.matchday == md)):
        h, a = teams.get(f.home_team_id), teams.get(f.away_team_id)
        if h and a:
            ctx[h.name] = (a.name, True, a, h)
            ctx[a.name] = (h.name, False, h, a)

    verdict = captain_call(squad, opt)
    best = max(squad, key=lambda r: r.xpts or 0)
    captain_id = verdict.pick.player_id if verdict else best.player_id  # maybe someone still to buy
    rows: list[S.SquadTableRow] = []
    for pos in POSITIONS:
        for r in sorted((r for r in squad if r.position == pos), key=lambda r: -(r.xpts or 0)):
            c = ctx.get(r.team_name)
            opponent = None
            if c:
                opp_name, is_home, opp, own = c
                d = pos_fdr(opp.attack_rating, opp.defence_rating, is_home, r.position, "ucl",
                            own.attack_rating, own.defence_rating)
                opponent = S.Opponent(
                    name=opp_name, home=is_home,
                    fdr=S.FixtureDifficulty(att=d.att, def_=d.def_, pos=d.pos),
                )
            rows.append(S.SquadTableRow(
                **r.model_dump(), opponent=opponent,
                recommended_captain=r.player_id == captain_id,
            ))
    return S.UclOverview(
        matchday=md,
        deadline_iso=deadline,
        has_squad=True,
        waiting=waiting,
        cards=S.OverviewCards(
            proj_total=_projected(squad, opt),
            with_transfers=bool(opt and opt.with_transfers),
            captain_pick_name=verdict.pick.name if verdict else best.name,
            captain_pick_xpts=verdict.pick.ev / 2 if verdict else best.xpts,
            squad_value=round(sum(r.price for r in squad), 1),
        ),
        live=live,
        live_history=live_history(session, live_md) if live else [],
        captaincy=verdict,
        checklist=pre_deadline_checklist(squad, opt, verdict, _playing(session, md)),
        squad=rows,
        fixtures_matchday=md,
        fixtures=fx,
    )


def give_armband(xi: Sequence[S.OptPlayer | S.SquadPick], captain: int) -> None:
    """Mark `captain` in the recommended XI; the optimizer's own pick backs him up."""
    his = next((p for p in xi if p.player_id == captain), None)
    if his and not his.is_captain:
        for p in xi:
            p.is_captain, p.is_vice = p is his, p.is_captain


def optimizer_page(session: Session) -> S.UclOptimizerResponse:
    waiting = undrawn(session)
    opt = None if waiting else optimizer_output(session)
    if opt and not opt.pre_season:
        opt.captaincy = captain_call(my_squad(session, opt.matchday), opt)
        if opt.captaincy:
            give_armband(opt.best_xi, opt.captaincy.pick.player_id)
            if opt.rebuild and opt.ideal_squad:
                give_armband(opt.ideal_squad.squad, opt.captaincy.pick.player_id)
    graded = get_document(session, Docs.UCL_CALIBRATION)
    return S.UclOptimizerResponse(
        available=opt is not None, waiting=waiting, output=opt,
        calibration=S.Calibration.model_validate(graded) if graded else None)


# ---- for the home page ------------------------------------------------------------------------


def dashboard_summary(session: Session, opt: S.OptimizerOutput | None) -> dict[str, Any]:
    md = current_matchday(session)
    opt = _for(opt, md)
    league = session.get(M.League, "ucl")
    squad = my_squad(session, md)
    run = session.scalars(select(M.IngestRun).order_by(M.IngestRun.started_at.desc()).limit(1)).first()
    live = live_state(session)
    verdict = captain_call(squad, opt)
    return {
        "matchday": md,
        "captain": verdict.pick.name if verdict else None,
        "deadline_iso": _iso(league.deadline) if league else None,
        "squad_size": len(squad),
        "projected": _projected(squad, opt),
        "waiting": undrawn(session) is not None,
        "ingest_ok": run.ok if run else None,
        "ingest_at": _iso(run.finished_at or run.started_at) if run else None,
        "live": live,
    }
