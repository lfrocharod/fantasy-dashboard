"""The cross-league command centre: one card per league plus the alerts worth
acting on now, most urgent first. Ported from the old web app's lib/home.ts,
plus a data-freshness check per league."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fantasy import season
from fantasy.api.schemas import home as S
from fantasy.core import models as M
from fantasy.football.jsmath import js_round
from fantasy.leagues.fpl import analysis as FA
from fantasy.leagues.fpl import views as fpl_views
from fantasy.leagues.nba import views as nba_views
from fantasy.leagues.nba.players import OUT_STATUS as NBA_OUT
from fantasy.leagues.nfl import analysis as NA
from fantasy.leagues.nfl import views as nfl_views
from fantasy.leagues.nfl.players import OUT_STATUS
from fantasy.leagues.ucl import team as ucl_team
from fantasy.leagues.ucl import timing
from fantasy.leagues.ucl import views as ucl_views

# Updates come every hour through the day; a gap this long means they have stopped.
# The Champions League has one a day between matchdays.
STALE_AFTER = {"UCL": timedelta(hours=36)}
STALE = timedelta(hours=12)
# The sources that only some numbers come from. Without them a sync still
# succeeds, on what they said last, so their age is worth a note of its own.
SOURCE_STALE_AFTER = timedelta(days=7)
TONE_ORDER = {"bad": 0, "warn": 1, "accent": 2}


def _hours_until(iso: str | None) -> float | None:
    if not iso:
        return None
    return (datetime.fromisoformat(iso) - datetime.now(UTC)).total_seconds() / 3600


def _ucl(session: Session, alerts: list[S.Alert], demo: bool = False) -> S.UclHome:
    opt = ucl_views.optimizer_output(session)
    d = ucl_views.dashboard_summary(session, opt)
    captain = d["captain"]
    live = d["live"]
    live_out = None
    if live:
        cap = live.captain
        note = cap.note if cap and (cap.recommendation == "switch" or cap.effective_name is None) else None
        live_out = S.UclLive(
            matchday=live.matchday, state=live.state, secured=live.secured_points,
            projected_finish=live.projected_finish,
            played=live.played, starters=live.starters, manual_subs=len(live.manual_subs),
            captain_note=note,
        )
        if live.manual_subs:
            n = len(live.manual_subs)
            alerts.append(S.Alert(
                league="UCL", tone="warn", href="/ucl",
                text=f"Live: {n} substitution{'s' if n > 1 else ''} worth making before the next match day.",
            ))
        if note:
            alerts.append(S.Alert(league="UCL", tone="accent", text=f"Live: {note}.", href="/ucl"))
    out = S.UclHome(
        active=d["squad_size"] > 0, matchday=d["matchday"], deadline_iso=d["deadline_iso"],
        projected=js_round(d["projected"]), captain=captain, waiting=d["waiting"],
        ingest_ok=d["ingest_ok"], ingest_at=d["ingest_at"], live=live_out,
    )
    if out.active and not demo and not ucl_team.confirmed(session):
        alerts.append(S.Alert(
            league="UCL", tone="warn", href="/ucl/optimizer",
            text="Check the Champions League squad the app has for you, once. It no longer reads it from UEFA.",
        ))
    h = _hours_until(out.deadline_iso)
    due = out.active and h is not None and 0 < h < 48
    if h is not None and due:
        when = "<1h" if h < 1 else f"{js_round(h)}h"
        alerts.append(S.Alert(
            league="UCL", tone="bad" if h < 12 else "warn", href="/ucl/optimizer",
            text=f"Champions League deadline in {when} — " + (
                "pick your new squad: every transfer is free" if opt and opt.rebuild and opt.matchday == out.matchday
                else "set your XI & captain" + (f" ({captain})" if captain else "")) + ".",
        ))
    # the late-day bench tip is for the matchday whose deadline is next, not
    # the one after while a matchday is under way; the captain has to start
    late = opt.matchday_timing.live_options if opt and opt.matchday == out.matchday and opt.matchday_timing else []
    late = [n for n in late if n != captain][:3]
    if due and late:
        alerts.append(S.Alert(
            league="UCL", tone="accent", href="/ucl/optimizer",
            text=f"Bench your late-day options ({', '.join(late)}) — you can sub them in after the early games.",
        ))
    return out


def _in(hours: float) -> str:
    return "<1h" if hours < 1 else f"{js_round(hours)}h"


def _fpl(session: Session, alerts: list[S.Alert]) -> S.FplHome:
    b = fpl_views.load_board(session)
    squad = b.my_squad
    lineup = fpl_views.recommend(squad)
    injured = sum(1 for p in squad if p.unavailable)
    mine = {p.ext_id for p in squad}
    free = [p for p in b.players if p.available and p.ext_id not in mine]
    move = FA.best_pickup(squad, free) if lineup else None
    claim = S.Claim(name=move.in_.name, gain=js_round(move.gain), drop=move.out.name) if move else None
    live_doc = session.scalar(select(M.Document.payload).where(M.Document.key == "fpl.live"))
    lv = (fpl_views.live_view(live_doc, b, fpl_views.gw_projections(session, int(live_doc.get("gw") or 0)))
          if live_doc else None)
    me = next((e for e in b.entries if e.is_mine), None)
    out = S.FplHome(
        active=bool(squad),
        gw=b.gws[0] if b.gws else None,
        xi_proj=js_round(lineup.points) if lineup else 0,
        rank=me.rank if me else None,
        top_claim=claim,
        injured=injured,
        live=S.FplLiveHome(gw=lv.gw, state=lv.state, secured=lv.secured, played=lv.played,
                           starters=lv.starters)
        if lv else None,
    )
    if out.active and injured:
        alerts.append(S.Alert(
            league="FPL", tone="warn", href="/fpl",
            text=f"{injured} player{'s' if injured > 1 else ''} in your FPL squad flagged "
            "injured/doubtful — check your lineup.",
        ))
    upgrade = (f"add {claim.name}, drop {claim.drop}: +{claim.gain} projected points "
               "for your best XI next gameweek.") if claim else ""
    times = fpl_views.waiver_times(session, b) if out.active else None
    closes = _hours_until(times["waivers_at"]) if times else None
    locks = _hours_until(times["deadline"]) if times else None
    if closes is not None and 0 < closes < 24:
        alerts.append(S.Alert(
            league="FPL", tone="bad" if closes < 12 else "warn", href="/fpl/optimizer",
            text=f"FPL waivers for GW{out.gw} close in {_in(closes)}" + (f": {upgrade}" if claim else "."),
        ))
    elif claim:
        now_free = closes is not None and locks is not None and closes <= 0 < locks
        alerts.append(S.Alert(
            league="FPL", tone="accent", href="/fpl/optimizer",
            text=f"{'Free agent upgrade' if now_free else 'Waiver upgrade'}: {upgrade}",
        ))
    if locks is not None and 0 < locks < 24:
        alerts.append(S.Alert(
            league="FPL", tone="bad" if locks < 12 else "warn", href="/fpl",
            text=f"FPL deadline for GW{out.gw} in {_in(locks)} — set your lineup.",
        ))
    return out


def _nfl(session: Session, alerts: list[S.Alert]) -> S.NflHome:
    lg = nfl_views.load(session)
    roster = lg.my_roster
    lineup = NA.optimal_lineup(roster, lg.slots, 0) if roster else None
    issues = 0
    if lineup:
        start_ids = {s.player.ext_id for s in lineup.starters if s.player}
        issues += sum(
            1 for s in lineup.starters if s.player and (s.player.injury in OUT_STATUS or s.player.on_bye)
        )
        bench_best = max([0.0, *(NA.week_points(p, 0) for p in roster if p.ext_id not in start_ids)])
        start_worst = min(
            (NA.week_points(s.player, 0) for s in lineup.starters
             if s.player and s.slot not in ("K", "DST")),
            default=math.inf,
        )
        if bench_best > start_worst + 2:
            issues += 1
    opp, match = nfl_views._opponent(lg)
    score = nfl_views._live_score(lg, match)
    live = None
    if score is not None:
        live = S.NflLiveHome(mine=js_round(score.mine * 10) / 10, opp=js_round(score.opp * 10) / 10,
                             final=score.final)
    opp_lineup = NA.optimal_lineup(opp.players, lg.slots, 0) if opp and opp.players else None
    my_proj = js_round(lineup.total) if lineup else 0
    opp_proj = js_round(opp_lineup.total) if opp_lineup else None
    win_pct = nfl_views._win_pct(my_proj, opp_proj, score, roster, opp)
    mine = {p.ext_id for p in roster}
    free = [p for p in lg.players if p.available and p.ext_id not in mine]
    move = NA.best_pickup(roster, free, lg.slots, lg.weeks_left) if roster else None
    claim = S.Claim(name=move.add.name, gain=js_round(move.gain), drop=move.drop.name) if move else None
    out = S.NflHome(
        active=bool(roster), season_over=lg.season_over,
        week=lg.week if roster or lg.matchups else None, my_proj=my_proj,
        opp_name=opp.name if opp else None, opp_proj=opp_proj, win_pct=win_pct,
        lineup_issues=issues, top_claim=claim, live=live,
    )
    if lg.season_over:
        return out  # nothing left to act on
    if claim:
        alerts.append(S.Alert(
            league="NFL", tone="accent", href="/nfl/players",
            text=f"Waiver upgrade: add {claim.name}, drop {claim.drop}: +{claim.gain} projected points "
            "for your best lineup over the rest of the season.",
        ))
    if out.active and issues:
        alerts.append(S.Alert(
            league="NFL", tone="bad", href="/nfl",
            text=f"Your NFL lineup has {issues} issue{'s' if issues > 1 else ''} (a starter is "
            "OUT/on bye, or a bench player out-projects a starter).",
        ))
    if out.active and win_pct is not None and win_pct < 45:
        alerts.append(S.Alert(
            league="NFL", tone="warn", href="/nfl",
            text=f"You're the underdog vs {out.opp_name} this week ({win_pct}% win) — consider a "
            "ceiling play or a waiver move.",
        ))
    return out


def _nba(session: Session, alerts: list[S.Alert]) -> S.NbaHome:
    lg = nba_views.load(session)
    roster = lg.my_roster
    if not roster:
        return S.NbaHome(active=False, period=lg.period if lg.periods else None, days_left=0,
                         my_proj=0, opp_name=None, opp_proj=None, win_pct=None, live=None,
                         tonight=0, pickup=None)
    left = lg.days_left
    plan = lg.plan_left(roster)
    score = nba_views._score(lg, lg.period)
    start, _ = nba_views._today_moves(lg, roster)
    picks, _ = nba_views._pickups(lg, nba_views._moves(lg))
    pickup = next((p for p in picks if p.day == lg.today), None)
    live = None
    if score and (score.my_points or score.opp_points):
        live = S.NflLiveHome(mine=score.my_points, opp=score.opp_points, final=False)
    out = S.NbaHome(
        active=True, period=lg.period, days_left=len(left),
        my_proj=js_round(score.my_proj if score else plan.total),
        opp_name=score.opp_name if score else None,
        opp_proj=js_round(score.opp_proj) if score else None,
        win_pct=score.win_pct if score else None, live=live, tonight=len(start),
        pickup=S.Claim(name=pickup.add.name, gain=js_round(pickup.gain), drop=pickup.drop.name)
        if pickup else None,
    )
    when = nba_views._when(lg, lg.pinned)
    if start:
        alerts.append(S.Alert(
            league="NBA", tone="bad", href="/nba/lineup",
            text=f"{when}: start {', '.join(p.name for p in start)} — benched with a game.",
        ))
    healthy_ir = [p for p in roster if p.slot == "IR" and p.injury not in NBA_OUT]
    if healthy_ir:
        alerts.append(S.Alert(
            league="NBA", tone="bad", href="/nba/lineup",
            text=f"{healthy_ir[0].name} is healthy but on IR — activate him before ESPN blocks "
            "your other moves.",
        ))
    if out.win_pct is not None and out.win_pct < 40:
        alerts.append(S.Alert(
            league="NBA", tone="warn", href="/nba/players",
            text=f"You're the underdog vs {out.opp_name} this matchup ({out.win_pct}% win) — "
            "stream for games.",
        ))
    return out


def _quiet_sources(session: Session, now: datetime) -> dict[str, str]:
    """{league: what is old, although the league itself was just synced}."""
    form_at = session.scalar(select(func.max(M.PlayerForm.updated_at)))
    model_at = session.scalar(
        select(func.max(M.ModelPrediction.made_at))
        .where(M.ModelPrediction.sport == "fpl", M.ModelPrediction.model == "ml")
    )
    notes = {
        "UCL": (form_at, "Recent form and chance quality are from {}: Understat has stopped answering."),
        "FPL": (model_at, "The learned model's numbers are from {}: it hasn't run since."),
    }
    return {
        league: text.format(f"{at.day} {at:%B}")
        for league, (at, text) in notes.items() if at and now - at > SOURCE_STALE_AFTER
    }


def _pace(session: Session, sport: str, phase: season.Phase, by_hand: bool, now: datetime) -> str | None:
    """How often a league is updated, when that isn't every hour."""
    until: date | None = None
    if phase == "paused":
        return "no updates until " + ("you resume it in Settings" if by_hand else "the next season")
    if phase == "next":
        return "no updates until you start the new season in Settings"
    if phase == "wrapup":
        until = season.pauses(session, sport)
    elif sport == "ucl":
        gap, hourly = timing.pace(session, now)
        if gap != timing.QUIET:
            return None
        until = hourly.astimezone(season.ZONE).date() if hourly else None
    else:
        return None
    return "updates daily" + (f" until {until:%B} {until.day}" if until else "")


def _freshness(
    session: Session, alerts: list[S.Alert], active: dict[str, bool], demo: bool = False
) -> list[S.Freshness]:
    now = datetime.now(UTC)
    phases, by_hand = season.phases(session, now), season.by_hand(session)
    quiet = _quiet_sources(session, now)
    ucl_at = session.scalar(select(func.max(M.Player.updated_at)))
    board = {
        sport: at
        for sport, at in session.execute(
            select(M.DraftPlayer.sport, func.max(M.DraftPlayer.updated_at)).group_by(M.DraftPlayer.sport)
        ).tuples()
    }
    out = []
    for tag, at in (("UCL", ucl_at), ("FPL", board.get("fpl")), ("NFL", board.get("nfl")),
                    ("NBA", board.get("nba"))):
        phase = phases[tag.lower()]
        # the demo's dataset is frozen on purpose: old data there isn't a fault
        stale = bool(not demo and phase == "active" and active[tag] and at
                     and now - at > STALE_AFTER.get(tag, STALE))
        out.append(S.Freshness(
            league=tag, updated_at=at.isoformat() if at else None, stale=stale,  # type: ignore[arg-type]
            pace=_pace(session, tag.lower(), phase, tag.lower() in by_hand, now),
            note=quiet.get(tag) if phase == "active" else None, season=phase, by_hand=tag.lower() in by_hand,
            result=season.result(session, tag.lower()) if phase != "active" else None,
        ))
        if stale and at:
            hours = js_round((now - at).total_seconds() / 3600)
            alerts.append(S.Alert(
                league=tag, tone="warn", href="/settings",  # type: ignore[arg-type]
                text=f"{tag} data is {hours}h old — its updates have stopped.",
            ))
    return out


def data_age(session: Session) -> list[S.Freshness]:
    """When each league's data last landed, for that league's own pages."""
    return _freshness(session, [], dict.fromkeys(("UCL", "FPL", "NFL", "NBA"), True))


def summary(session: Session, demo: bool = False) -> S.HomeSummary:
    """In demo mode (a frozen, read-only dataset) the stale-data and
    expired-login alerts are left out: neither is something a visitor can act on."""
    alerts: list[S.Alert] = []
    ucl = _ucl(session, alerts, demo)
    fpl = _fpl(session, alerts)
    nfl = _nfl(session, alerts)
    nba = _nba(session, alerts)
    fresh = _freshness(session, alerts, {"UCL": ucl.active, "FPL": fpl.active, "NFL": nfl.active,
                                         "NBA": nba.active}, demo)
    # a finished season asks nothing of you, except to start the next one
    phase = {f.league: f.season for f in fresh}
    alerts = [a for a in alerts if phase[a.league] == "active"] + [
        S.Alert(league=lg, tone="accent", href="/settings", text=f"The new {lg} season is open. Start it in Settings.")
        for lg, p in phase.items() if p == "next"]
    # most urgent first; stable within a tone so the order above still reads
    alerts.sort(key=lambda a: TONE_ORDER[a.tone])
    return S.HomeSummary(ucl=ucl, fpl=fpl, nfl=nfl, nba=nba, alerts=alerts, freshness=fresh)
