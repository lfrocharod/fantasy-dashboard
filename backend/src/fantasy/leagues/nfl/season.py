"""In-season NFL: current rosters, weekly + rest-of-season projections, matchup
ratings, schedule and standings from the ESPN Fantasy API (+ FantasyPros weekly
and ROS expert-consensus ranks).

Reuses the draft cookies. Writes a `draft_players` board (sport=nfl) whose `raw`
carries the in-season fields, plus `draft.nfl.*` settings for schedule /
standings / my roster / current week.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence

import httpx

from fantasy.core.joblog import reason
from fantasy.core.text import normalise
from fantasy.leagues.draft.types import ESPN_POS, ESPN_SLOT, DraftRow
from fantasy.leagues.nfl import espn as espn_nfl
from fantasy.leagues.nfl import fantasypros, nflverse

_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0 Safari/537.36"
_BASE = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons"

# NFL team id -> (pass-defence, rush-defence) generosity multipliers, mean ~1.0.
# >1 = gives up more fantasy points than average (good to attack). Eyeballed
# pre-season and never refit: it colours the fixture grids, and adjusts a
# week's points only when ESPN hasn't projected that week (its own
# projections already price the opponent in).
NFL_DEF: dict[int, tuple[float, float]] = {
    1: (1.05, 1.10), 2: (0.95, 0.92), 3: (0.90, 0.95), 4: (1.02, 1.08), 5: (1.10, 1.05),
    6: (0.98, 1.00), 7: (1.05, 1.02), 8: (1.00, 0.95), 9: (0.92, 0.90), 10: (1.08, 1.10),
    11: (1.00, 1.05), 12: (0.95, 0.98), 13: (1.02, 1.00), 14: (1.05, 1.08), 15: (1.10, 1.12),
    16: (1.05, 1.02), 17: (1.08, 1.10), 18: (1.00, 0.95), 19: (0.90, 0.88), 20: (1.05, 1.05),
    21: (0.95, 0.92), 22: (1.08, 1.05), 23: (1.00, 1.02), 24: (0.92, 0.95), 25: (1.05, 1.10),
    26: (0.95, 0.90), 27: (1.10, 1.08), 28: (1.02, 1.00), 29: (0.98, 0.95), 30: (1.05, 1.05),
    33: (1.08, 1.10), 34: (1.00, 0.98),
}
_POS_USES_RUSH = {"RB"}


def _client(espn_s2: str, swid: str) -> httpx.Client:
    swid = swid if swid.startswith("{") else "{" + swid + "}"
    return httpx.Client(headers={"User-Agent": _UA}, cookies={"espn_s2": espn_s2, "SWID": swid},
                        timeout=45, follow_redirects=True)


def _num(v, d: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def fetch_league(year: int, league_id: str, espn_s2: str, swid: str) -> dict:  # pragma: no cover - network
    with _client(espn_s2, swid) as c:
        r = c.get(
            f"{_BASE}/{year}/segments/0/leagues/{league_id}",
            params=[("view", v) for v in
                    ("mSettings", "mTeam", "mRoster", "mMatchup", "mMatchupScore", "mStatus")],
        )
        r.raise_for_status()
        return r.json()


def _team_name(t: dict) -> str:
    return t.get("name") or f"{t.get('location', '')} {t.get('nickname', '')}".strip() or f"Team {t.get('id')}"


def parse_league(data: dict) -> dict:
    status = data.get("status", {})
    week = status.get("currentMatchupPeriod") or status.get("latestScoringPeriod") or 1
    sett = data.get("settings", {})
    ss = sett.get("scheduleSettings", {})
    reg = int(ss.get("matchupPeriodCount") or 14)
    playoff_teams = int(ss.get("playoffTeamCount") or 4)
    rounds = 2 if playoff_teams <= 4 else 3
    playoff_weeks = list(range(reg + 1, reg + 1 + rounds))
    # ESPN's `playoffSeedingRule` names the SEEDING TIE-BREAKER, not the primary
    # rule — nearly every league seeds by head-to-head record and uses this only
    # to break ties. Default to record; the web has a toggle to override.
    seeding_tiebreak = ss.get("playoffSeedingRule") or "TOTAL_POINTS_SCORED"
    seeding_rule = "H2H_RECORD"

    slots: dict[str, int] = {}
    for sid, n in sett.get("rosterSettings", {}).get("lineupSlotCounts", {}).items():
        lbl = ESPN_SLOT.get(int(sid))
        if lbl and n and lbl not in ("BE", "IR"):
            slots[lbl] = slots.get(lbl, 0) + int(n)

    teams = {t["id"]: _team_name(t) for t in data.get("teams", [])}

    rosters: dict[int, list[int]] = {}
    slot_of: dict[int, int] = {}
    owner_of: dict[int, int] = {}
    for t in data.get("teams", []):
        for e in t.get("roster", {}).get("entries", []) or []:
            pid = e.get("playerId") or e.get("playerPoolEntry", {}).get("id")
            if not pid:
                continue
            rosters.setdefault(t["id"], []).append(pid)
            slot_of[pid] = e.get("lineupSlotId")
            owner_of[pid] = t["id"]

    schedule = []
    for m in data.get("schedule", []) or []:
        h, a = m.get("home", {}).get("teamId"), m.get("away", {}).get("teamId")
        if h and a:
            schedule.append({
                "week": m.get("matchupPeriodId"),
                "home": h, "away": a,
                "home_name": teams.get(h, ""), "away_name": teams.get(a, ""),
                "home_pts": _side_points(m.get("home", {})),
                "away_pts": _side_points(m.get("away", {})),
                "winner": m.get("winner"),
            })

    return {
        "week": int(week), "reg_weeks": reg, "playoff_weeks": playoff_weeks,
        "playoff_teams": playoff_teams, "seeding_rule": seeding_rule,
        "seeding_tiebreak": seeding_tiebreak,
        "slots": slots, "teams": teams,
        "rosters": rosters, "slot_of": slot_of, "owner_of": owner_of,
        "schedule": schedule,
    }


def weeks_to_play(week: int, last_week: int, decided: Sequence[bool]) -> range:
    """The fantasy weeks still to play, through the league's final. `decided`:
    whether each of the final week's matchups has a winner (ESPN stays on that
    week once the season is over)."""
    if decided and all(decided) and week >= last_week:
        return range(0)
    return range(week, last_week + 1)


def _ros_points(projs: dict[int, float], this_week: float, season_proj: float,
                left: Sequence[int]) -> float:
    """Projected points over the weeks `left`: ESPN's own weekly projections
    when it has them all, else a share of its season total or this week's rate."""
    if not left:
        return 0.0
    if all(w in projs for w in left):
        return round(sum(projs[w] for w in left), 1)
    from_season = season_proj * len(left) / 17.0
    from_week = this_week * len(left) * 0.95  # slight taper for byes/injuries
    return round(max(from_season, from_week), 1)


def _side_points(side: dict) -> float:
    """A matchup side's points: ESPN's running total while the week is on
    (`totalPointsLive`, with the mMatchupScore view), its total otherwise."""
    live = side.get("totalPointsLive")
    return round(_num(live if live is not None else side.get("totalPoints")), 1)


def game_state(event: dict) -> dict:
    """An NFL game from the public scoreboard: kickoff, "pre" / "in" / "post",
    and the share of it still to play."""
    st = (event.get("status") or {})
    state = str((st.get("type") or {}).get("state") or "pre")
    left = 1.0 if state == "pre" else 0.0
    if state == "in":
        period = int(_num(st.get("period"), 1))
        clock = _num(st.get("clock"), 0.0)  # seconds left in the quarter
        left = max(0.0, min(1.0, ((4 - min(period, 4)) * 900 + clock) / 3600))
    return {"kickoff": event.get("date"), "state": state, "left": round(left, 3)}


def parse_standings(data: dict, seeding_rule: str = "H2H_RECORD") -> list[dict]:
    out = []
    for t in data.get("teams", []):
        rec = t.get("record", {}).get("overall", {})
        out.append({
            "team_id": t["id"], "name": _team_name(t),
            "wins": rec.get("wins", 0), "losses": rec.get("losses", 0), "ties": rec.get("ties", 0),
            "pf": round(_num(rec.get("pointsFor")), 1), "pa": round(_num(rec.get("pointsAgainst")), 1),
            "streak": rec.get("streakLength", 0), "streak_type": rec.get("streakType", ""),
        })
    if seeding_rule == "TOTAL_POINTS_SCORED":
        return sorted(out, key=lambda r: (-r["pf"], -r["wins"]))
    return sorted(out, key=lambda r: (-r["wins"], -r["pf"]))


def _weekly_projs(player: dict, year: int) -> dict[int, float]:
    """ESPN's own projection for every week of `year` it has published (0 on
    a bye). Its stats list holds earlier seasons too, under the same week
    numbers: without the season check, last year's week 6 stood in for this
    year's."""
    out: dict[int, float] = {}
    for s in player.get("stats", []) or []:
        if (s.get("seasonId") == year and s.get("statSourceId") == 1
                and s.get("statSplitTypeId") == 1 and s.get("scoringPeriodId")):
            out[int(s["scoringPeriodId"])] = round(_num(s.get("appliedTotal")), 1)
    return out


def _pro_schedule(year: int, weeks: list[int],
                  states: dict[str, dict] | None = None,
                  state_week: int | None = None) -> dict[int, dict[str, tuple[str, bool]]]:  # pragma: no cover - network
    """{week: {team_abbr: (opponent_abbr, is_home)}} from the public scoreboard,
    and `states` filled with {team_abbr: game_state} for `state_week`. The site
    API 403s on a full desktop UA — a short one gets through."""
    out: dict[int, dict[str, tuple[str, bool]]] = {}
    with httpx.Client(headers={"User-Agent": "Mozilla/5.0"}, timeout=20, follow_redirects=True) as c:
        for wk in weeks:
            ev = []
            for _try in range(3):
                try:
                    r = c.get(
                        "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard",
                        params={"week": wk, "seasontype": 2, "year": year},
                    )
                    if r.status_code == 200:
                        ev = r.json().get("events", [])
                        break
                except Exception:  # noqa: BLE001,S110
                    pass
            if not ev:
                continue
            wm: dict[str, tuple[str, bool]] = {}
            for e in ev:
                comp = (e.get("competitions") or [{}])[0]
                cs = comp.get("competitors", [])
                if len(cs) != 2:
                    continue
                h = next((x for x in cs if x.get("homeAway") == "home"), cs[0])
                a = next((x for x in cs if x.get("homeAway") == "away"), cs[1])
                ha, aa = h["team"]["abbreviation"], a["team"]["abbreviation"]
                wm[ha] = (aa, True)
                wm[aa] = (ha, False)
                if states is not None and wk == state_week:
                    states[ha] = states[aa] = game_state({**e, "status": comp.get("status") or e.get("status")})
            out[wk] = wm
    return out


def _matchup_rating(opp_abbr: str, uses_rush: bool, sched_ids: dict[str, int]) -> tuple[str, int]:
    """(opponent abbr display, 1 easy … 5 hard) from the static defence prior."""
    oid = sched_ids.get(opp_abbr)
    pa, ra = NFL_DEF.get(oid or -1, (1.0, 1.0))
    gen = ra if uses_rush else pa  # >1 = generous defence = good matchup
    raw = (gen - 1.0)
    fdr = max(1, min(5, round(3 - raw * 9)))  # generous D -> low number (easy)
    return opp_abbr, fdr


def build(year: int, league_id: str, espn_s2: str, swid: str, scoring: str,
          my_team_id: int | None) -> tuple[list[DraftRow], dict]:  # pragma: no cover - network
    lg = fetch_league(year, league_id, espn_s2, swid)
    L = parse_league(lg)
    standings = parse_standings(lg, L["seeding_rule"])
    week = L["week"]

    raw_players = espn_nfl.fetch_players(year, total=500, page=200)
    # weeks 1-14 covers every possible bye + gives the full 32-team set;
    # week..week+3 covers the near-term matchup ratings.
    games_now: dict[str, dict] = {}  # this week's NFL games: kickoff, state, share left
    sched = _pro_schedule(year, sorted(set(range(1, 15)) | set(range(week, week + 4))),
                          states=games_now, state_week=week)
    bye_by_abbr = _bye_index(sched)
    abbr_to_id = {v: k for k, v in _PRO_ABBR.items()}

    # FantasyPros weekly + ROS ranks
    fp_week, fp_ros = {}, {}
    try:
        fp_week = _fp_index(fantasypros.fetch_weekly(scoring, week))
    except Exception as e:  # noqa: BLE001
        print(f"[draft] FP weekly skipped: {reason(e)}", flush=True)
    try:
        fp_ros = _fp_index(fantasypros.fetch_ros(scoring))
    except Exception as e:  # noqa: BLE001
        print(f"[draft] FP ROS skipped: {reason(e)}", flush=True)

    # usage: snap share / target share / opportunity (nflverse, best-effort).
    # nflverse only cuts a season's release once games have been played. Pin it
    # with NFLVERSE_SEASON, else use the league year, else (very early season /
    # no data yet) fall back to last year's usage as a prior.
    usage_stale = False
    try:
        pin = os.environ.get("NFLVERSE_SEASON")
        uses_season = int(pin) if pin else year
        usage = nflverse.fetch_usage(uses_season)
        if not usage and not pin and week <= 3:
            uses_season = year - 1
            usage = nflverse.fetch_usage(uses_season)
            usage_stale = bool(usage)
        print(f"[draft] nflverse usage ({uses_season}"
              f"{' — last season, prior only' if usage_stale else ''}): "
              f"{len(usage)} players", flush=True)
    except Exception as e:  # noqa: BLE001
        usage = {}
        print(f"[draft] nflverse usage skipped: {reason(e)}", flush=True)

    # expected fantasy points / expected TDs / points-over-expected
    # (ffopportunity opportunity model). Same season-release timing as usage.
    try:
        exp_season = int(os.environ["NFLVERSE_SEASON"]) if os.environ.get("NFLVERSE_SEASON") else year
        expected = nflverse.fetch_expected(exp_season)
        if not expected and not os.environ.get("NFLVERSE_SEASON") and week <= 3:
            expected = nflverse.fetch_expected(year - 1)
        print(f"[draft] ffopportunity expected pts: {len(expected)} players", flush=True)
    except Exception as e:  # noqa: BLE001
        expected = {}
        print(f"[draft] ffopportunity expected pts skipped: {reason(e)}", flush=True)

    last_week = max(L["playoff_weeks"] or [L["reg_weeks"]])
    left = weeks_to_play(week, last_week, [
        m["winner"] in ("HOME", "AWAY", "TIE") for m in L["schedule"] if m["week"] == last_week
    ])
    pool: list[tuple[dict, dict, str, str, float, dict[int, float], float, float]] = []
    for pe in raw_players:
        p = pe.get("player", pe)
        pos = ESPN_POS.get(p.get("defaultPositionId"), "")
        if not p.get("id") or pos not in ("QB", "RB", "WR", "TE", "K", "DST"):
            continue
        team_abbr = _PRO_ABBR.get(p.get("proTeamId"), "")
        # not on an NFL roster (proTeamId 0 / unknown) -> not a real fantasy
        # option; drop entirely. DSTs always have a team.
        if not team_abbr and pos != "DST":
            continue
        season_proj = espn_nfl._season_proj(p.get("stats", []), year)
        projs = _weekly_projs(p, year)
        # ESPN's own projection already prices in the opponent; its season
        # total spread over 17 games only stands in when there's none
        espn_wk = projs[week] if week in projs else round(season_proj / 17.0, 1)
        espn_ros = _ros_points(projs, espn_wk, season_proj, left)
        pool.append((pe, p, pos, team_abbr, season_proj, projs, espn_wk, espn_ros))

    # each position's projections, best first: what the experts' ranks are worth
    wk_by_pos: dict[str, list[float]] = {}
    ros_by_pos: dict[str, list[float]] = {}
    for _pe, _p, pos, _t, _s, _projs, espn_wk, espn_ros in pool:
        wk_by_pos.setdefault(pos, []).append(espn_wk)
        ros_by_pos.setdefault(pos, []).append(espn_ros)
    for d in (wk_by_pos, ros_by_pos):
        for vals in d.values():
            vals.sort(reverse=True)

    rows: list[DraftRow] = []
    for pe, p, pos, team_abbr, season_proj, projs, espn_wk, espn_ros in pool:
        pid = p["id"]
        name = p.get("fullName", "")
        pro_team = p.get("proTeamId")
        own = p.get("ownership", {}) or {}
        key = _fp_key(name, pos, team_abbr)
        rec_w, rec_r = fp_week.get(key), fp_ros.get(key)
        wk_proj, ros_proj = espn_wk, espn_ros
        expert_wk = _rank_points(wk_by_pos, pos, _pos_rank(rec_w))
        if expert_wk is not None:
            wk_proj = round(0.6 * espn_wk + 0.4 * expert_wk, 1)
        expert_ros = _rank_points(ros_by_pos, pos, _pos_rank(rec_r))
        if expert_ros is not None:
            ros_proj = round(0.55 * espn_ros + 0.45 * expert_ros, 1)

        bye = bye_by_abbr.get(team_abbr) or p.get("byeWeek") or _bye_for(pro_team)
        inj = _norm_inj(p.get("injuryStatus"))
        u = usage.get((nflverse.norm_name(name), team_abbr), {})
        xp = expected.get((nflverse.norm_name(name), team_abbr), {})
        uses_rush = pos in _POS_USES_RUSH
        # this week's opponent + a run of the next few weeks' matchups
        wk_opps = []
        for wk in range(week, week + 4):
            m = sched.get(wk, {}).get(team_abbr)
            if wk == bye:
                wk_opps.append({"week": wk, "opp": "BYE", "home": None, "fdr": 0})
            elif m:
                opp, fdr = _matchup_rating(m[0], uses_rush, abbr_to_id)
                wk_opps.append({"week": wk, "opp": opp, "home": m[1], "fdr": fdr})
            else:
                wk_opps.append({"week": wk, "opp": "", "home": None, "fdr": 0})
        this_wk = wk_opps[0]
        rows.append(DraftRow(
            sport="nfl", ext_id=str(pid), name=name, team=team_abbr,
            positions=[pos], primary_pos=pos,
            proj_points=wk_proj, adp=_num(pe.get("draftAuctionValue")) or 0.0,
            provider_rank=int(_num((rec_r or {}).get("rank_ecr"))) or None,
            ecr_rank=int(_num((rec_r or {}).get("rank_ecr"))) or None,
            ecr_tier=int(_num((rec_r or {}).get("tier"))) or None,
            injury_status=inj,
            outlook="",
            owner=str(L["owner_of"].get(pid, "")) if L["owner_of"].get(pid) else "",
            owner_name=L["teams"].get(L["owner_of"].get(pid), ""),
            available=pid not in L["owner_of"],
            next_opp=(f"{'vs' if this_wk['home'] else '@'} {this_wk['opp']}"
                      if this_wk["opp"] and this_wk["opp"] not in ("", "BYE") else this_wk["opp"]),
            next_fdr=this_wk["fdr"],
            form=round(own.get("percentOwned", 0.0), 1),
            minutes=0,
            raw={
                "weekProj": wk_proj, "rosProj": ros_proj, "seasonProj": season_proj,
                # ESPN's matchup-aware projections for the weeks the matchups cover
                "weekProjs": {str(w): projs[w] for w in range(week, week + 4) if w in projs},
                "game": games_now.get(team_abbr),
                "bye": bye, "pctOwned": round(own.get("percentOwned", 0.0), 1),
                "pctStarted": round(own.get("percentStarted", 0.0), 1),
                "injury": inj,
                "slot": ESPN_SLOT.get(L["slot_of"].get(pid), ""),
                "ownerTeamId": L["owner_of"].get(pid),
                "ownerName": L["teams"].get(L["owner_of"].get(pid), ""),
                "week": week, "onBye": bye == week,
                "matchups": wk_opps, "usesRush": uses_rush,
                "snapPct": u.get("snap_pct"), "snapTrend": u.get("snap_trend"),
                "targetShare": u.get("target_share"), "wopr": u.get("wopr"),
                "touches": u.get("touches"), "usageGames": u.get("games", 0),
                "usageStale": usage_stale if u else False,
                "xfpG": xp.get("xfp_g"), "xtdG": xp.get("xtd_g"),
                "fpOE": xp.get("fp_oe_g"), "expGames": xp.get("games", 0),
            },
        ))

    _vor(rows, L["slots"], len(L["teams"]) or 10)
    rows.sort(key=lambda r: (-(r.raw or {}).get("rosProj", 0), -(r.proj_points or 0)))

    meta = {
        "week": week, "reg_weeks": L["reg_weeks"], "playoff_weeks": L["playoff_weeks"],
        "playoff_teams": L["playoff_teams"], "seeding_rule": L["seeding_rule"],
        "slots": L["slots"], "teams": L["teams"], "schedule": L["schedule"],
        "standings": standings,
        "my_roster": [str(x) for x in L["rosters"].get(my_team_id or -1, [])],
        "my_team_id": my_team_id,
    }
    return rows, meta


_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "v"})
# FantasyPros' team codes where ESPN's differ
_FP_TEAM = {"JAC": "JAX", "WAS": "WSH"}


def _fp_key(name: str, pos: str, team: str) -> str:
    """How a player is matched across ESPN and FantasyPros: the name without a
    suffix (FantasyPros' "Patrick Mahomes II" is ESPN's "Patrick Mahomes"), a
    defence by its team ("Kansas City Chiefs" is "Chiefs D/ST")."""
    if pos == "DST":
        return f"dst:{_FP_TEAM.get(team, team)}"
    return " ".join(t for t in normalise(name).split() if t not in _SUFFIXES)


def _fp_index(rows: list[dict]) -> dict[str, dict]:
    return {
        _fp_key(r.get("player_name", ""), r.get("player_position_id", ""),
                r.get("player_team_id", "")): r
        for r in rows
    }


def _pos_rank(rec: dict | None) -> int | None:
    """FantasyPros' rank within the position: "QB2" -> 2."""
    m = re.fullmatch(r"[A-Z]+(\d+)", str((rec or {}).get("pos_rank") or ""))
    return int(m.group(1)) if m else None


def _rank_points(by_pos: dict[str, list[float]], pos: str, rank: int | None) -> float | None:
    """An expert rank in points: the k-th ranked player at a position is worth
    the k-th best projection there (`by_pos`: each position's, best first).
    Ranks within a position, not overall, where a QB's rank says more about
    draft scarcity than about points."""
    vals = by_pos.get(pos) or []
    return vals[rank - 1] if rank and rank <= len(vals) else None


def _vor(rows: list[DraftRow], slots: dict[str, int], teams: int) -> None:
    by_pos: dict[str, list[DraftRow]] = {}
    for r in rows:
        by_pos.setdefault(r.primary_pos, []).append(r)
    flex = slots.get("FLEX", 0) * teams
    for pos, lst in by_pos.items():
        lst.sort(key=lambda r: -(r.raw or {}).get("rosProj", 0))
        if pos in ("K", "DST"):
            demand = teams * 1.7  # streamed weekly — replacement is well past the starters
        else:
            demand = slots.get(pos, 0) * teams + (
                flex * 0.4 if pos in ("RB", "WR") else flex * 0.2 if pos == "TE" else 0
            )
        idx = max(0, min(len(lst) - 1, round(demand) - 1))
        repl = (lst[idx].raw or {}).get("rosProj", 0.0) if lst else 0.0
        for r in lst:
            r.vbd = round((r.raw or {}).get("rosProj", 0.0) - repl, 1)


_PRO_ABBR = {
    1: "ATL", 2: "BUF", 3: "CHI", 4: "CIN", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET",
    9: "GB", 10: "TEN", 11: "IND", 12: "KC", 13: "LV", 14: "LAR", 15: "MIA", 16: "MIN",
    17: "NE", 18: "NO", 19: "NYG", 20: "NYJ", 21: "PHI", 22: "ARI", 23: "PIT", 24: "LAC",
    25: "SF", 26: "SEA", 27: "TB", 28: "WSH", 29: "CAR", 30: "JAX", 33: "BAL", 34: "HOU",
}
# Last-ditch fallback only (used if the live schedule fetch fails). Bye weeks
# change every season — the real source is _bye_index() off the pro schedule.
_BYE = {
    1: 5, 2: 7, 3: 5, 4: 10, 5: 9, 6: 10, 7: 12, 8: 8, 9: 5, 10: 10, 11: 11, 12: 10,
    13: 8, 14: 8, 15: 12, 16: 6, 17: 14, 18: 11, 19: 14, 20: 9, 21: 9, 22: 8, 23: 5,
    24: 12, 25: 14, 26: 8, 27: 9, 28: 12, 29: 14, 30: 8, 33: 7, 34: 6,
}


def _bye_for(pro_team: int | None) -> int:
    return _BYE.get(pro_team or -1, 0)


def _bye_index(sched: dict[int, dict[str, tuple[str, bool]]]) -> dict[str, int]:
    """{team_abbr: bye_week} — the first scheduled week in which a team has no
    game. Authoritative for the actual season, unlike a hardcoded table."""
    all_teams: set[str] = set()
    for wm in sched.values():
        all_teams |= set(wm)
    out: dict[str, int] = {}
    for wk in sorted(sched):
        missing = all_teams - set(sched[wk])
        for t in missing:
            out.setdefault(t, wk)
    return out


# ESPN injury designations -> the small set the app reasons about.
_NORM_INJ = {
    "ACTIVE": "ACTIVE", "": "ACTIVE",
    "QUESTIONABLE": "QUESTIONABLE", "DAY_TO_DAY": "QUESTIONABLE",
    "DOUBTFUL": "DOUBTFUL",
    "OUT": "OUT",
    "INJURY_RESERVE": "IR", "IR": "IR",
    "PHYSICALLY_UNABLE_TO_PERFORM": "IR", "PUP": "IR",
    "NON_FOOTBALL_INJURY": "IR", "NFI": "IR", "NON_FOOTBALL_ILLNESS": "IR",
    "SUSPENSION": "SUSPENSION",
}


def _norm_inj(v: str | None) -> str:
    return _NORM_INJ.get((v or "").upper(), (v or "ACTIVE").upper())
