"""Live-matchday state for the Champions League overview.

Once the first game of a matchday kicks off this turns the submitted squad into:

  * points **secured** so far (UEFA's `curGDPts` for players whose game is
    live/finished),
  * the **projected finish** — secured points plus xPts for the players still to
    play — after UEFA's *automatic* substitutions (a starter who ends the
    matchday with no appearance is replaced by the first eligible bench player).
    UCL Fantasy has **no vice-captain**, but the armband can be moved to a
    starter still to play, even off a captain who has already played.
  * the **changes worth making** between match days: starters to take off,
    whether they've played or not, for bench players still to play, and a new
    captain. `in_play` weighs them against UEFA's automatic subs, which any
    change switches off. None of it is possible on a matchday where every game
    kicks off together (MD8, the final).

Pure function of plain dataclasses; unit-tested in tests/test_live.py.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fantasy import MODEL_VERSION
from fantasy.leagues.ucl.model import in_play
from fantasy.leagues.ucl.model.projections import comes_on
from fantasy.leagues.ucl.types import Fixture, Player, Projection, SquadPick, Team, TeamSheet

# Starting-XI shape UEFA allows once the keeper is fixed.
_XI_MIN = {"GK": 1, "DEF": 3, "MID": 2, "FWD": 1}
_XI_MAX = {"GK": 1, "DEF": 5, "MID": 5, "FWD": 3}

_LIVE = ("live", "finished")
_PENDING = ("upcoming", "none")


def _iso(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


def _f1(x: float | None) -> str:
    """One-decimal string for prose (`6.4`, not `6.400000001`)."""
    return f"{float(x or 0):.1f}"


def _count(rows: list[dict]) -> dict[str, int]:
    c = {"GK": 0, "DEF": 0, "MID": 0, "FWD": 0}
    for r in rows:
        c[r["position"]] = c.get(r["position"], 0) + 1
    return c


def _formation_ok(counts: dict[str, int]) -> bool:
    if sum(counts.values()) != 11:
        return False
    return all(_XI_MIN[p] <= counts.get(p, 0) <= _XI_MAX[p] for p in _XI_MIN)


def _secured(r: dict) -> float:
    return float(r["actual"] or 0) if r["matchState"] in _LIVE else 0.0


def _projected(r: dict) -> float:
    if r["matchState"] == "finished":
        return float(r["actual"] or 0)
    if r["matchState"] == "live":
        # banked so far + the share of the pre-match xPts still to be earned,
        # by how much of the match is left. (A player 2 up at 20' keeps most
        # of the upside; one who's blanked to 80' keeps almost none.)
        left = max(0.0, 1.0 - min(90, r.get("minute") or 0) / 90.0)
        return float(r["actual"] or 0) + left * r["xpts"]
    return float(r["xpts"])


def _changes_by(fixtures: list[Fixture]) -> datetime | None:
    """The next match day's first kickoff, while your team can be changed: every
    match of the days that have begun is over. None during a match day, and after
    the last one."""
    begun = {f.kickoff.date() for f in fixtures if f.kickoff and f.status in _LIVE}
    if any(f.status != "finished" for f in fixtures if f.kickoff and f.kickoff.date() in begun):
        return None
    return min((f.kickoff for f in fixtures if f.kickoff and f.kickoff.date() not in begun), default=None)


def _man(r: dict) -> in_play.Man:
    waiting = r["matchState"] == "upcoming"
    return in_play.Man(
        id=r["playerId"], position=r["position"], order=r["benchOrder"], waiting=waiting,
        points=r["xpts"] if waiting else float(r["actual"] or 0),
        plays=r["_plays"] if waiting else float(bool(r["played"] or r["actual"])),
    )


def _swap_ok(out_pos: str, in_pos: str, counts: dict[str, int]) -> dict[str, int] | None:
    """Formation after replacing an `out_pos` player with an `in_pos` one, or
    None if that would be illegal. A keeper can only be swapped for a keeper."""
    if (out_pos == "GK") != (in_pos == "GK"):
        return None
    trial = dict(counts)
    trial[out_pos] = trial.get(out_pos, 0) - 1
    trial[in_pos] = trial.get(in_pos, 0) + 1
    return trial if _formation_ok(trial) else None


def build_live_state(
    players: list[Player],
    teams: dict[int, Team],
    fixtures: list[Fixture],
    projections: list[Projection],
    picks: list[SquadPick],
    matchday: int,
    *,
    subs_allowed: int = 0,  # deprecated — CL Fantasy has no per-matchday sub cap
    confirmed: dict[int, str] | None = None,
    reprojected: list[Projection] | None = None,
    sheet: TeamSheet | None = None,
) -> dict | None:
    """Returns the live-state blob, or None if the matchday hasn't started (or we
    have no squad / fixtures for it). `projections` are the frozen pre-match
    ones; `confirmed` the published team sheets ({player: "start"|"bench"}) and
    `reprojected` this run's projections, which know them: a player still to
    play whose team sheet is out is valued with those. `sheet`: what you
    changed in play, after which UEFA makes no automatic subs."""
    pmap = {p.uefa_player_id: p for p in players}
    proj = {pr.player_id: pr for pr in projections}
    confirmed = confirmed or {}
    fresh = {pr.player_id: pr for pr in reprojected or []}
    md_fx = [f for f in fixtures if f.matchday == matchday]
    if not md_fx or not picks:
        return None
    if not any(f.status in _LIVE for f in md_fx):
        return None  # nothing has kicked off yet
    changed = bool(sheet and sheet.changed)

    days = sorted({f.kickoff.date() for f in md_fx if f.kickoff})
    day_of = {d: i + 1 for i, d in enumerate(days)}
    # In-play changes (manual subs, moving the armband) happen *between* match
    # days. When the whole matchday is one slot — MD8, the final — there is no
    # gap, so nothing can be changed once it's under way.
    in_play_open = len(days) > 1

    ctx: dict[int, dict] = {}
    for f in md_fx:
        h, a = teams.get(f.home_team_id), teams.get(f.away_team_id)
        d = day_of.get(f.kickoff.date(), 1) if f.kickoff else 1
        minute = 90 if f.status == "finished" else int(getattr(f, "live_minute", 0) or 0)
        if h:
            ctx[f.home_team_id] = {"status": f.status, "kickoff": _iso(f.kickoff), "minute": minute,
                                   "opp": a.name if a else "?", "home": True, "day": d}
        if a:
            ctx[f.away_team_id] = {"status": f.status, "kickoff": _iso(f.kickoff), "minute": minute,
                                   "opp": h.name if h else "?", "home": False, "day": d}

    def mk_row(pk: SquadPick) -> dict | None:
        p = pmap.get(pk.player_id)
        if not p:
            return None
        c = ctx.get(p.team_id)
        state = c["status"] if c else "none"
        pr = proj.get(pk.player_id)
        pre = round(pr.xpts, 1) if pr else 0.0
        if state in _PENDING and pk.player_id in confirmed and pk.player_id in fresh:
            pr = fresh[pk.player_id]
        xpts = round(pr.xpts, 1) if pr else 0.0
        starts = pr.p_start if pr else 0.0
        actual = p.live_points if state in _LIVE else None
        played = bool(p.live_played)
        # Definitely didn't play: their game is over and they never featured.
        dnp = state == "finished" and not played and not actual
        return {
            "playerId": pk.player_id, "name": p.name, "position": p.position,
            "team": teams[p.team_id].name if p.team_id in teams else "",
            "opp": c["opp"] if c else None, "home": c["home"] if c else None,
            "mdDay": c["day"] if c else None, "kickoff": c["kickoff"] if c else None,
            "matchState": state, "played": played, "actual": actual, "xpts": xpts,
            "minute": c["minute"] if c else 0,
            "isStarter": pk.is_starter, "isCaptain": pk.is_captain, "isVice": pk.is_vice,
            "benchOrder": pk.bench_order, "dnp": dnp, "effRole": None,
            "confirmed": confirmed.get(pk.player_id), "_pre": pre,
            "_plays": starts + (1.0 - starts) * comes_on(starts),
        }

    rows = [r for pk in picks if (r := mk_row(pk))]
    by_id = {r["playerId"]: r for r in rows}
    starters = [r for r in rows if r["isStarter"]]
    bench = sorted((r for r in rows if not r["isStarter"]), key=lambda r: r["benchOrder"])

    # ---- UEFA automatic substitutions --------------------------------------
    xi_ids = {r["playerId"] for r in starters}
    counts = _count(starters)
    auto: list[dict] = []
    used: set[int] = set()
    # none at all once the team was changed in play: UEFA won't make them
    for s in [] if changed else sorted((r for r in starters if r["dnp"]), key=lambda r: -r["xpts"]):
        for b in bench:
            if b["playerId"] in used or b["dnp"]:
                continue
            trial = _swap_ok(s["position"], b["position"], counts)
            if trial is None:
                continue
            counts = trial
            xi_ids.discard(s["playerId"])
            xi_ids.add(b["playerId"])
            used.add(b["playerId"])
            s["effRole"], b["effRole"] = "auto-out", "auto-in"
            auto.append({"outName": s["name"], "outPos": s["position"],
                         "inName": b["name"], "inPos": b["position"],
                         "reason": f"{s['name']} did not feature"})
            break

    # ---- changes between match days -----------------------------------
    changes_by = _changes_by(md_fx)
    cap = next((r for r in rows if r["isCaptain"]), None)
    vice = next((r for r in rows if r["isVice"]), None)  # shown as "(V)" only
    plan = in_play.Plan(captain=cap["playerId"] if cap else None)
    if changes_by:
        plan = in_play.best_changes(
            [_man(r) for r in starters], [_man(r) for r in bench], plan.captain,
            in_play.MAX_SWAPS - (sheet.in_play_subs if sheet else 0), auto_subs_on=not changed)
    manual = [{
        "outName": by_id[off.id]["name"], "outPos": off.position,
        "outActual": None if off.waiting else off.points, "outXpts": round(off.points, 1),
        "inName": by_id[on.id]["name"], "inPos": on.position, "inXpts": round(on.points, 1),
        "gain": round(on.points - off.points, 1),
        "reason": (None if off.waiting else "he didn't play" if not off.plays else
                   "UEFA doesn't allow it if he was sent off" if off.points < 0 else None),
    } for off, on in plan.swaps]

    # ---- captain ------------------------------------------------------
    cap_eff, cap_note, cap_switch, cap_rec = cap, None, None, None
    cap_locked = True
    if cap:
        later = sorted((r for r in rows if r["matchState"] == "upcoming" and r is not cap),
                       key=lambda r: -r["xpts"]) if in_play_open else []
        cap_locked = not later
        played, held = cap["matchState"] in _LIVE, _projected(cap)
        new = by_id[plan.captain] if plan.captain not in (None, cap["playerId"]) else None
        rival = next((r for r in later if r["isStarter"]), None)
        if new:
            cap_rec = "switch"
            cap_switch = {
                "toPlayerId": new["playerId"], "toName": new["name"], "toXpts": new["xpts"],
                "fromName": cap["name"], "fromXpts": round(held, 1), "gain": round(new["xpts"] - held, 1),
            }
            edge = f"+{_f1(new['xpts'] - held)}"
            if any(off.id == cap["playerId"] for off, _ in plan.swaps):
                cap_note = f"CHANGE the (C): {cap['name']} goes off, so double {new['name']} ({_f1(new['xpts'])} proj)"
            elif played:
                cap_note = (f"CHANGE the (C): {cap['name']} keeps {held:.0f} as base — double {new['name']} "
                            f"({_f1(new['xpts'])} proj) instead, {edge}")
            else:
                cap_note = (f"CHANGE the (C): {cap['name']} ({_f1(held)}) → {new['name']} "
                            f"({_f1(new['xpts'])}) — {edge} projected, neither has kicked off")
        elif later and not changes_by:
            cap_rec = "keep"
            cap_note = (f"(C) on {cap['name']}" + (f": {cap['actual'] or 0:.0f} so far" if played else "")
                        + ". Once today's matches are over you can still give it to someone who plays later")
        elif later:
            cap_rec = "keep"
            cap_note = f"KEEP the (C) on {cap['name']}"
            if rival and rival["xpts"] - held >= in_play.WORTH_IT:
                cap_note += (f" — moving it to {rival['name']} (+{_f1(rival['xpts'] - held)}) would switch off "
                             f"UEFA's automatic subs, worth about {_f1(plan.auto_subs)}")
            elif rival and played:
                cap_note += (f" — {held:.0f} banked (×2 = {held * 2:.0f}) "
                             + (f"already beats {rival['name']}'s {_f1(rival['xpts'])} projection"
                                if held >= rival["xpts"] else
                                f"against {rival['name']}'s {_f1(rival['xpts'])} projection: too close to change it"))
            elif rival:
                cap_note += (f" — still your top projection, {_f1(held - rival['xpts'])} clear of {rival['name']}"
                             if held >= rival["xpts"] else f" — {rival['name']} is too close to change it")
        elif not in_play_open and cap["matchState"] in _PENDING:
            cap_rec = "locked"
            cap_note = (
                f"(C) on {cap['name']} is locked — every game kicks off together, so "
                "the armband can't be moved once the matchday is under way"
            )
        elif cap["dnp"]:
            cap_eff, cap_rec = None, "locked"
            cap_note = (
                f"{cap['name']} didn't feature and no one's left to move the armband to "
                "— no captain double this matchday"
            )
        else:
            cap_rec = "locked"
            top = max(starters, key=lambda r: r["xpts"], default=None)
            hind = (
                f" (model's top pick was {top['name']})"
                if top and top["playerId"] != cap["playerId"]
                and top["xpts"] - cap["xpts"] >= in_play.WORTH_IT else ""
            )
            cap_note = f"{cap['name']}: {(cap['actual'] or 0) * 2} pts (×2), locked in{hind}"

    # ---- points --------------------------------------------------------
    eff_xi = [by_id[i] for i in xi_ids]
    secured_pts = sum(_secured(r) for r in eff_xi)
    proj_pts = sum(_projected(r) for r in eff_xi)
    if cap_eff and cap_eff["playerId"] in xi_ids:
        secured_pts += _secured(cap_eff)
        proj_pts += _projected(cap_eff)
    pre_match = sum(r["_pre"] for r in starters) + (cap["_pre"] if cap else 0.0)

    for r in rows:
        if r["effRole"] is None:
            r["effRole"] = "start" if r["isStarter"] else "bench"
        del r["_pre"], r["_plays"]

    all_done = all(f.status == "finished" for f in md_fx)
    return {
        "matchday": matchday,
        "generatedAt": datetime.now(UTC).isoformat(),
        "modelVersion": MODEL_VERSION,
        "state": "finished" if all_done else "live",
        "starters": len(starters),
        "played": sum(1 for r in starters if r["played"]),
        "toPlay": sum(1 for r in eff_xi if r["matchState"] in _PENDING),
        "securedPoints": round(secured_pts, 1),
        "projectedFinish": round(proj_pts, 1),
        "preMatchProjection": round(pre_match, 1),
        "benchSlots": len(bench),
        # false when the whole matchday is a single kickoff slot (MD8, the
        # final): nothing can be changed once it's under way.
        "inPlayOpen": in_play_open,
        "maxManualSubs": in_play.MAX_SWAPS,
        # until when the changes can be made; none while a match day is on
        "changesBy": _iso(changes_by),
        "changesGain": round(plan.gain, 1),  # all of them together, without the automatic subs
        "autoSubsWorth": round(plan.auto_subs, 1),
        # subs you made in play, which switch UEFA's automatic ones off
        "inPlaySubs": sheet.in_play_subs if sheet else 0,
        "autoSubsOff": changed,
        "fixtures": [
            {"matchId": f.uefa_match_id,
             "home": teams[f.home_team_id].name if f.home_team_id in teams else "?",
             "away": teams[f.away_team_id].name if f.away_team_id in teams else "?",
             "homeGoals": f.home_goals, "awayGoals": f.away_goals,
             "status": f.status, "kickoff": _iso(f.kickoff)}
            for f in sorted(md_fx, key=lambda f: f.kickoff or datetime.max.replace(tzinfo=UTC))
        ],
        "squad": rows,
        "autoSubs": auto,
        "manualSubs": manual,
        "captain": None if not cap else {
            "playerId": cap["playerId"], "name": cap["name"], "actual": cap["actual"],
            "matchState": cap["matchState"], "xpts": cap["xpts"], "locked": cap_locked,
            "effectivePlayerId": cap_eff["playerId"] if cap_eff else None,
            "effectiveName": cap_eff["name"] if cap_eff else None,
            "viceName": vice["name"] if vice else None,
            "switch": cap_switch, "note": cap_note,
            # "keep" | "switch" | "locked" — the stick-or-move verdict.
            "recommendation": cap_rec,
        },
    }
