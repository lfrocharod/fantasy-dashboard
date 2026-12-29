"""FPL Draft board + multi-gameweek rotation planner.

A player's number is a mix of three: this file's own model, the learned model
(`fantasy.ml`) and what he has scored per gameweek this season (`_mix`).

All data from the official APIs (no scraping):
  * draft.premierleague.com/api/bootstrap-static — players, draft scoring,
    set-piece order, injury news, season xG/xA, DEFCON counts, FPL's own
    pre-season draft_rank (used as an expected-role prior).
  * draft.premierleague.com/api/event/{gw}/live — real per-GW minutes, so we
    know who is *actually* starting now (catches new signings the season
    totals haven't caught up with).
  * fantasy.premierleague.com/api/fixtures/ — the full 380-match schedule with
    official FDR (same team ids), for a horizon of gameweeks.

The chance to start is learned from who really started (`start_model.py`): recent and
season minutes, and places in his position that are free now. In the first gameweeks
it's a blend with the draft_rank role prior. An absence lasts until the return date in FPL's news
(`availability.py`), not for the rest of the season. Optional per-player overrides via the `draft.fpl.role_overrides`
setting ({"<id or web_name>": 0.0-1.0}).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from typing import Any

import httpx

from fantasy.core.joblog import reason
from fantasy.leagues.draft.types import FPL_CLUB_STRENGTH, FPL_POS, FPL_ROSTER, DraftRow
from fantasy.leagues.fpl import availability as AV
from fantasy.leagues.fpl import news_model as NM
from fantasy.leagues.fpl import start_model as SM
from fantasy.leagues.fpl import starts as ST
from fantasy.leagues.fpl.league import whose
from fantasy.leagues.fpl.news_read import Said
from fantasy.leagues.fpl.pitch import positions

_DRAFT = "https://draft.premierleague.com/api"
_CLASSIC = "https://fantasy.premierleague.com/api"
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0 Safari/537.36"

HORIZON = 6
LEAGUE_AVG_GOALS = 1.42

_SCORING = {
    "goals_scored_GKP": 10, "goals_scored_DEF": 6, "goals_scored_MID": 5, "goals_scored_FWD": 4,
    "assists": 3,
    "clean_sheets_GKP": 4, "clean_sheets_DEF": 4, "clean_sheets_MID": 1, "clean_sheets_FWD": 0,
    "goals_conceded_GKP": -1, "goals_conceded_DEF": -1, "goals_conceded_MID": 0, "goals_conceded_FWD": 0,
    "concede_limit": 2, "saves": 1, "saves_limit": 3,
    "defensive_contribution_DEF": 2, "defensive_contribution_MID": 2, "defensive_contribution_FWD": 2,
    "defensive_contribution_limit_DEF": 10, "defensive_contribution_limit_MID": 12,
    "defensive_contribution_limit_FWD": 12,
    "yellow_cards": -1, "red_cards": -3, "own_goals": -2, "penalties_missed": -2, "penalties_saved": 5,
    "bonus": 1, "long_play": 2, "short_play": 1,
}

# Every way of scoring counts with the player's own record this season, mixed with
# the average for his position. The averages, per 90 minutes, and how many matches
# each is worth next to his own come from 30,030 starts in 2022-23 to 2026-27
# (docs/fpl-projections.md).
_AVERAGE = {
    "expected_goals": {"GKP": 0.0, "DEF": 0.048, "MID": 0.151, "FWD": 0.39},
    "expected_assists": {"GKP": 0.002, "DEF": 0.052, "MID": 0.117, "FWD": 0.068},
    "defensive_contribution": {"GKP": 0.0, "DEF": 7.8, "MID": 8.7, "FWD": 4.6},
    "bps": {"GKP": 16.3, "DEF": 15.2, "MID": 17.1, "FWD": 18.4},
    "saves": {"GKP": 3.0, "DEF": 0.0, "MID": 0.0, "FWD": 0.0},
    "yellow_cards": {"GKP": 0.083, "DEF": 0.18, "MID": 0.20, "FWD": 0.146},
}
_AVERAGE_WORTH = {
    "expected_goals": 8, "expected_assists": 8, "defensive_contribution": 3, "bps": 5,
    # his own saves do predict his saves, but also a weak defence, so they count less
    "saves": 20, "yellow_cards": 40,
}
# FPL also gives assists that expected assists leave out: rebounds, penalties won
_ASSISTS_PER_XA = {"GKP": 1.0, "DEF": 1.20, "MID": 1.36, "FWD": 2.10}
# too rare for his own record to say anything: always the average, per 90 minutes
_RED_CARDS = {"GKP": 0.001, "DEF": 0.007, "MID": 0.005, "FWD": 0.003}
_OWN_GOALS = {"GKP": 0.008, "DEF": 0.009, "MID": 0.002, "FWD": 0.001}
_PENALTIES_SAVED = 0.016
_PENALTIES_TAKEN = 0.12  # a club's, per match
_PENALTY_SCORED = 0.79


def _client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": _UA}, timeout=30, follow_redirects=True)


def bootstrap(client: httpx.Client | None = None) -> dict:  # pragma: no cover - network
    c = client or _client()
    try:
        r = c.get(f"{_DRAFT}/bootstrap-static")
        r.raise_for_status()
        return r.json()
    finally:
        if client is None:
            c.close()


def fixtures_by_gw(client: httpx.Client) -> dict[int, list[dict]]:  # pragma: no cover - network
    r = client.get(f"{_CLASSIC}/fixtures/")
    r.raise_for_status()
    out: dict[int, list[dict]] = {}
    for f in r.json():
        if f.get("finished") or not f.get("event"):
            continue
        out.setdefault(int(f["event"]), []).append({
            "h": f["team_h"], "a": f["team_a"],
            "h_fdr": f.get("team_h_difficulty"), "a_fdr": f.get("team_a_difficulty"),
            "day": _day(f.get("kickoff_time")),
        })
    return out


def gameweek_matches(gw: int) -> list[dict]:  # pragma: no cover - network
    with _client() as c:
        r = c.get(f"{_CLASSIC}/fixtures/", params={"event": gw})
        r.raise_for_status()
        return r.json()


def _day(iso: str | None) -> date | None:
    return date.fromisoformat(iso[:10]) if iso else None


def match_over(element: dict, fixtures: list[dict]) -> bool:
    """Whether a player's gameweek is over: every match his club has in it has
    ended. `element` and `fixtures` are from the gameweek's live feed. FPL's
    `finished` waits for the bonus points, often a day; `finished_provisional`
    is the final whistle. False when the feed names no match for him."""
    his = {m[1] for m in element.get("explain") or []}
    clubs = {t for f in fixtures if f["id"] in his for t in (f["team_h"], f["team_a"])}
    return bool(clubs) and all(
        f.get("finished") or f.get("finished_provisional")
        for f in fixtures if clubs & {f["team_h"], f["team_a"]}
    )


def recent_games(client: httpx.Client, upto_gw: int, n: int = 3) -> dict[int, dict[int, tuple[bool, int]]]:
    """{element_id: {gw: (started, minutes)}} over the last up-to-`n` GWs. In a
    gameweek still being played, the feed has 0 minutes for everyone whose match
    is to come: those are left out, not counted as a game on the bench."""
    out: dict[int, dict[int, tuple[bool, int]]] = {}
    for gw in range(max(1, upto_gw - n), upto_gw):
        try:
            r = client.get(f"{_DRAFT}/event/{gw}/live")
            r.raise_for_status()
            data = r.json()
        except Exception:  # noqa: BLE001,S112
            continue
        els, fixtures = data.get("elements", {}), data.get("fixtures") or []
        items = els.items() if isinstance(els, dict) else ((str(e.get("id")), e) for e in els)
        for eid, e in items:
            if fixtures and "explain" in (e or {}) and not match_over(e, fixtures):
                continue
            stats = (e or {}).get("stats") or {}
            m = int(stats.get("minutes") or 0)
            started = bool(stats["starts"]) if stats.get("starts") is not None else m >= 60
            out.setdefault(int(eid), {})[gw] = (started, m)
    return out


def _num(v, d: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _rank_pstart(rank) -> float:
    """FPL's own draft_rank as an expected-role prior: an elite asset starts
    even with thin season minutes; a deep-squad name doesn't, whatever a cameo
    suggests."""
    r = _num(rank, 9999)
    if r <= 1:
        return 0.92
    for hi, p in ((25, 0.88), (60, 0.80), (110, 0.68), (170, 0.55), (250, 0.42), (360, 0.28)):
        if r <= hi:
            return p
    return 0.14


# A doubt starts less often than FPL's percentage says, since that is his chance
# of being there at all. Of regulars flagged 75, 50 and 25% in 2025-26 and the
# first 17 gameweeks of 2026-27, 48, 24 and 9% started (260, 51 and 32 cases),
# against 86% of the fit ones. These are shares of his usual start chance.
_DOUBT_START = {75: 0.55, 50: 0.28, 25: 0.10}


def _avail(el: dict, assume_fit: bool) -> float:
    """What's left of his usual start chance for the next match."""
    if assume_fit:
        return 1.0
    status = el.get("status", "a")
    if status in ("i", "s", "u", "n"):
        return 0.0
    chance = el.get("chance_of_playing_next_round")
    if chance is not None:
        return _DOUBT_START.get(int(_num(chance)), _num(chance) / 100.0)
    return 0.55 if status == "d" else 1.0


def _heard(news: Mapping[str, Any] | None, gw: int, data: dict, fixtures: list[dict]) -> dict[int, Said]:
    """What the kept articles say about each player. Never raises: the board can do without."""
    at = next((e.get("deadline_time") for e in data.get("events", {}).get("data") or [] if int(e["id"]) == gw), None)
    if not news or not at:
        return {}
    try:
        return NM.listen(news, gw, datetime.fromisoformat(at), data["teams"], data["elements"], fixtures)
    except Exception as e:  # noqa: BLE001
        print(f"[draft] fpl news skipped: {reason(e)}", flush=True)
        return {}


def _after_news(ps: float, pa: float, there: float, said: Said | None) -> tuple[float, float]:
    """(chance he starts, chance he plays) if he's fit, moved by the news. The news model
    knows the chance with the doubt about his fitness in it, `there`."""
    if not said or there <= 0:
        return ps, pa
    ps = min(NM.MOST, NM.chance(ps * there, said) / there)
    return round(ps, 3), round(min(0.99, ps + 0.13 * (1 - ps)), 3)


def _started_last(log: Mapping[int, tuple[bool, int]]) -> bool:
    """Was he in the line-up of the last gameweek his club has played?"""
    return bool(log) and log[max(log)][0]


def _depth_bump(el: dict, siblings: list[dict],
                chance: Callable[[dict], float] = lambda s: _avail(s, False)) -> float:
    """Extra start probability when a higher-ranked same-position team-mate is
    injured/doubtful (their minutes come to you). `chance`: how likely a
    team-mate is to be available for the match in question."""
    my_rank = _num(el.get("draft_rank"), 9999)
    bump = 0.0
    for s in siblings:
        if s["id"] == el["id"]:
            continue
        if _num(s.get("draft_rank"), 9999) >= my_rank:
            continue  # only players ahead of me in the pecking order
        out_prob = 1.0 - chance(s)
        if out_prob > 0.15:
            bump += 0.14 * out_prob
    return min(0.30, bump)


def _p_start(el: dict, games: int, recent: list[int], depth_bump: float,
             override: float | None, assume_fit: bool, started: Sequence[bool] = (),
             opened: float = 0.0) -> tuple[float, float]:
    """(chance he starts, chance he plays at all). Once the season says enough, it is
    the learned one (`start_model`); before that, a blend with FPL's draft rank.
    `recent`: his minutes in the last gameweeks he was available for, `started`:
    whether he started them, `opened`: places in his position now free."""
    avail = _avail(el, assume_fit)
    if override is not None:
        base = override
    elif avail <= 0:
        return 0.0, 0.0
    else:
        starts = _num(el.get("starts"))
        mins = _num(el.get("minutes"))
        rank = _rank_pstart(el.get("draft_rank"))
        recent = list(recent or [])
        rec_starts = sum(1 for m in recent if m >= 60)
        start_rate = starts / max(1, games)
        mins_rate = min(1.0, mins / (max(1, games) * 90.0))
        season = 0.7 * min(1.0, start_rate) + 0.3 * mins_rate

        if games >= SM.NEEDS and recent:
            base = SM.chance(SM.features(recent, list(started), mins, games, el.get("element_type") == 1, opened))
            depth_bump = 0.0  # `opened` stands for it
        elif games >= SM.NEEDS:
            # nothing recent to go by: back from a long absence, or new
            base = 0.68 * season + 0.32 * rank
            # an elite name with barely any sample is probably ramping back up;
            # lean on the pedigree, tentatively
            if rank >= 0.85 and starts == 0:
                base = max(base, 0.55)
            elif starts == 0 and mins < games * 25 and rank < 0.85:
                base = min(base, 0.30)
        else:
            # only 1-2 GW in: thin, but not nothing. Blend the little we have
            # with the role prior, and still respect an unambiguous pattern.
            rec = None
            if recent:
                rec = 0.7 * (rec_starts / len(recent)) + 0.3 * min(
                    1.0, sum(recent) / (len(recent) * 90.0)
                )
            base = 0.45 * (rec if rec is not None else 0.0) + 0.55 * rank
            if recent and all(m >= 60 for m in recent):
                base = max(base, 0.85)  # started every game so far
            elif recent and rec_starts == 0 and sum(recent) < 60 and rank < 0.85:
                base = min(base, 0.28)  # benched every game so far
            elif not recent and (mins >= 120 or starts >= 1):
                base = max(base, 0.45)

        base += depth_bump
    p_start = max(0.0, min(0.99, base)) * (1.0 if assume_fit else max(0.0, avail))
    p_any = min(0.99, p_start + 0.13 * (1 - p_start))
    return round(p_start, 3), round(p_any, 3)


_DUTIES = (("P", "penalties_order"), ("F", "direct_freekicks_order"),
           ("C", "corners_and_indirect_freekicks_order"))


def _classic_elements(client: httpx.Client) -> list[dict]:  # pragma: no cover - network
    """The players of FPL's main game, whose feed names the set-piece takers:
    the draft feed has the same fields, always empty."""
    try:
        r = client.get(f"{_CLASSIC}/bootstrap-static/")
        r.raise_for_status()
        return r.json().get("elements") or []
    except Exception:  # noqa: BLE001
        return []


def set_piece_takers(elements: list[dict], classic: list[dict]) -> dict[int, str]:
    """{element id: "P,C"}: who is first in line for his club's penalties (P),
    direct free kicks (F) and corners (C), passing over anyone who is out. Both
    games know a player by the same `code`."""
    orders = {e.get("code"): e for e in classic}
    out: dict[int, list[str]] = {}
    for tag, field in _DUTIES:
        first: dict[int, tuple[int, int]] = {}  # club -> (order, element id)
        for el in elements:
            order = (orders.get(el.get("code")) or {}).get(field)
            if order and el.get("status", "a") not in ("i", "s", "u", "n"):
                first[el["team"]] = min(first.get(el["team"], (99, 0)), (int(order), el["id"]))
        for _order, eid in first.values():
            out.setdefault(eid, []).append(tag)
    return {eid: ",".join(tags) for eid, tags in out.items()}


# Premier League bans: (bookings, by the club's n-th match). A total reached
# later than that no longer means a ban.
_BAN_LIMITS = ((5, 19), (10, 32), (15, 38))


def bookings_to_ban(yellows: int, match: int) -> int:
    """How many more bookings bring a ban, for a player whose club plays its
    `match`-th league match next; 99 when there's no limit left to reach."""
    return next((n - yellows for n, last in _BAN_LIMITS if yellows < n and match <= last), 99)


_BLENDED_STRENGTH: dict[str, tuple[float, float]] = {}


def _team_factor(code: str | None) -> tuple[float, float]:
    return _BLENDED_STRENGTH.get(code or "") or FPL_CLUB_STRENGTH.get(code or "", (1.0, 1.0))


def _finished_fixtures(client: httpx.Client) -> list[dict]:  # pragma: no cover - network
    try:
        r = client.get(f"{_CLASSIC}/fixtures/")
        r.raise_for_status()
        return [f for f in r.json() if f.get("finished") and f.get("team_h_score") is not None]
    except Exception:  # noqa: BLE001
        return []


def _blend_club_strength(finished: list[dict], id_to_code: dict[int, str]) -> None:
    """Move each club's (attack, defence) factor toward what the season's actual
    results say — goals for / against per game vs the league average. The weight
    on results grows with games played, so an eyeballed pre-season table gives
    way to reality by ~GW8. Populates _BLENDED_STRENGTH (empty pre-season)."""
    _BLENDED_STRENGTH.clear()
    gf: dict[str, float] = {}
    ga: dict[str, float] = {}
    gp: dict[str, int] = {}
    for f in finished:
        h, a = id_to_code.get(f.get("team_h")), id_to_code.get(f.get("team_a"))
        hs, as_ = f.get("team_h_score"), f.get("team_a_score")
        if not h or not a or hs is None or as_ is None:
            continue
        for team, sf, sa in ((h, hs, as_), (a, as_, hs)):
            gf[team] = gf.get(team, 0.0) + sf
            ga[team] = ga.get(team, 0.0) + sa
            gp[team] = gp.get(team, 0) + 1
    if not gp:
        return
    lg = max(0.6, sum(gf.values()) / max(1, sum(gp.values())))  # league goals/game
    # goals for / against over a handful of games is very noisy (one 4-0 or one
    # clean sheet swings it wildly), so shrink each observed ratio toward the
    # league mean with ~5 pseudo-games of average before it's allowed to move
    # the eyeballed prior, and cap how far a small sample can pull it.
    PSEUDO = 5.0
    for code, (p_atk, p_dfn) in FPL_CLUB_STRENGTH.items():
        n = gp.get(code, 0)
        if n == 0:
            _BLENDED_STRENGTH[code] = (p_atk, p_dfn)
            continue
        r_atk = (gf[code] + PSEUDO * lg) / ((n + PSEUDO) * lg)
        r_dfn = (ga[code] + PSEUDO * lg) / ((n + PSEUDO) * lg)
        w = min(0.6, n / 12.0)  # priors hold until ~GW7-8, not GW5
        atk = max(p_atk - 0.30, min(p_atk + 0.30, (1 - w) * p_atk + w * r_atk))
        dfn = max(p_dfn - 0.30, min(p_dfn + 0.30, (1 - w) * p_dfn + w * r_dfn))
        _BLENDED_STRENGTH[code] = (round(atk, 3), round(dfn, 3))


def _own_rate(el: dict, pos: str, stat: str, extra: float = 0.0) -> float:
    """His `stat` per 90 minutes this season, mixed with the average for his position
    (plus `extra`), which is worth `_AVERAGE_WORTH` matches."""
    worth = _AVERAGE_WORTH[stat]
    return (worth * (_AVERAGE[stat][pos] + extra) + _num(el.get(stat))) / (worth + _num(el.get("minutes")) / 90.0)


def _every(mean: float, n: float) -> float:
    """How often a point for every full `n` comes, for a count with this mean (Poisson):
    two goals conceded cost one point, three don't cost one and a half."""
    term = below = math.exp(-mean)  # the chance of 0, then of fewer than k
    total, k = 0.0, 1
    while k <= 12 * n:
        if k % n == 0:
            total += 1.0 - below
        term *= mean / k
        below += term
        k += 1
    return total


def _reaches(mean: float, limit: float) -> float:
    """The chance that a count with this mean gets to `limit`. Defensive contributions
    vary more from match to match than a Poisson count (negative binomial, shape 12)."""
    shape = 12.0
    p = shape / (shape + mean)
    term = below = p**shape
    for k in range(1, int(limit)):
        term *= (shape + k - 1) / k * (1.0 - p)
        below += term
    return max(0.0, 1.0 - below)


def _bonus(pos: str, bps: float) -> float:
    """Bonus points in a start, from his bonus system points (BPS) per 90 minutes."""
    high = max(0.0, bps - 18.0)
    if pos == "GKP":
        return 0.25
    if pos == "FWD":
        return max(0.0, 0.031 * bps - 0.04)
    return max(0.0, 0.0136 * bps + 0.0407 * high if pos == "DEF" else 0.023 * bps + 0.0263 * high - 0.127)


def _gw_projection(
    el: dict, pos: str, sc: dict, own_code: str, opp_code: str, is_home: bool,
    p_start: float, p_any: float,
) -> tuple[float, float, dict]:
    """(xpts, clean_sheet_prob, components) for one player in one fixture."""
    if p_any <= 0:
        opp_atk, own_def = _team_factor(opp_code)[0], _team_factor(own_code)[1]
        conc = max(0.05, LEAGUE_AVG_GOALS * opp_atk * own_def)
        return 0.0, round(math.exp(-conc), 3), {}
    xmins = p_start * 80 + (p_any - p_start) * 24
    mf = xmins / 90.0

    _own_atk, own_def = _team_factor(own_code)
    opp_atk, opp_def = _team_factor(opp_code)
    ha = 1.12 if is_home else 1.0 / 1.12

    taker = "P" in (el.get("duties") or "")
    xg90 = _own_rate(el, pos, "expected_goals", _PENALTIES_TAKEN * _PENALTY_SCORED if taker else 0.0)
    xa90 = _own_rate(el, pos, "expected_assists") * _ASSISTS_PER_XA[pos]
    off_factor = max(0.35, opp_def * ha)
    exp_g = xg90 * mf * off_factor
    exp_a = xa90 * mf * off_factor
    g_pts = exp_g * sc[f"goals_scored_{pos}"]
    a_pts = exp_a * sc["assists"]

    app_pts = p_any * sc["short_play"] + p_start * 0.86 * (sc["long_play"] - sc["short_play"])

    conc = max(0.05, LEAGUE_AVG_GOALS * opp_atk * own_def * (1.0 / ha))
    cs_prob = math.exp(-conc)
    p60 = p_start * 0.86
    cs_pts = p60 * cs_prob * sc[f"clean_sheets_{pos}"]
    conc_pts = 0.0
    if sc[f"goals_conceded_{pos}"]:
        conc_pts = p60 * _every(conc, sc["concede_limit"]) * sc[f"goals_conceded_{pos}"]

    save_pts = 0.0
    if pos == "GKP":
        saves = _own_rate(el, pos, "saves") * math.sqrt(conc / LEAGUE_AVG_GOALS)
        save_pts = mf * (_every(saves, sc["saves_limit"]) * sc["saves"] + _PENALTIES_SAVED * sc["penalties_saved"])

    dc_pts = 0.0
    limit = sc.get(f"defensive_contribution_limit_{pos}", 0)
    dc_award = sc.get(f"defensive_contribution_{pos}", 0)
    if limit and dc_award:
        dc_pts = p_start * _reaches(_own_rate(el, pos, "defensive_contribution") * 0.94, limit) * dc_award

    bonus_pts = p_start * _bonus(pos, _own_rate(el, pos, "bps")) * sc["bonus"]
    disc_pts = mf * (
        _own_rate(el, pos, "yellow_cards") * sc["yellow_cards"]
        + _RED_CARDS[pos] * sc["red_cards"]
        + _OWN_GOALS[pos] * sc["own_goals"]
        + (_PENALTIES_TAKEN * (1 - _PENALTY_SCORED) * sc["penalties_missed"] if taker else 0.0)
    )

    total = g_pts + a_pts + app_pts + cs_pts + conc_pts + save_pts + dc_pts + bonus_pts + disc_pts

    # per-fixture spread. Goals/assists are Poisson counts (var = mean), scaled by
    # their point value; a clean sheet is one Bernoulli trial; appearance points
    # are near-certain; bonus/DEFCON/saves carry ~40% relative noise. The band is
    # asymmetric — a haul is further from the mean than a blank.
    gw, aw = sc[f"goals_scored_{pos}"], sc["assists"]
    cs_hit = p_start * 0.86 * cs_prob
    var = (
        exp_g * gw * gw
        + exp_a * aw * aw
        + cs_hit * (1.0 - cs_hit) * (sc[f"clean_sheets_{pos}"] ** 2)
        + (0.42 * (bonus_pts + dc_pts + save_pts)) ** 2
        + (0.12 * app_pts) ** 2
    )
    sd = var**0.5
    lo = max(0.0, total - 0.85 * sd)
    hi = total + 1.2 * sd

    comp = {
        "goals": round(g_pts, 2), "assists": round(a_pts, 2), "appearance": round(app_pts, 2),
        "clean_sheet": round(cs_pts, 2), "conceded": round(conc_pts, 2), "saves": round(save_pts, 2),
        "defcon": round(dc_pts, 2), "bonus": round(bonus_pts, 2), "discipline": round(disc_pts, 2),
        "xmins": round(xmins, 0), "lo": round(lo, 2), "hi": round(hi, 2),
    }
    return max(0.0, total), round(cs_prob, 3), comp


def _fdr_from_strength(opp_code: str, is_home: bool) -> int:
    atk, dfn = _team_factor(opp_code)
    raw = 0.55 * (atk - 1) + 0.55 * (1 - dfn) + (-0.35 if is_home else 0.35)
    return max(1, min(5, round(3 + 2.2 * raw)))


def _scale_fdr(raw: float) -> int:
    return max(1, min(5, round(3 + 2.2 * raw)))


def _pos_fdr(
    pos: str, opp_code: str, is_home: bool, own_code: str = ""
) -> tuple[int, int, int]:
    """Position-aware fixture difficulty, 1 (easy) .. 5 (hard).

    Returns (attack_fdr, defence_fdr, position_fdr):
      * attack_fdr  — how hard to get GOALS / ASSISTS: the opponent's defensive
        solidity, eased if YOUR side is a strong attack.
      * defence_fdr — how hard to keep a CLEAN SHEET: the opponent's attacking
        threat, eased if YOUR side defends well.
      * position_fdr — the blend that matters for this position under FPL scoring.
    """
    atk, dfn = _team_factor(opp_code)
    own_atk, own_dfn = _team_factor(own_code) if own_code else (1.0, 1.0)
    # venue swing: worth ~1/3 of an FDR point, not 3/4 (the old ±0.32 made every
    # away trip read as "hard" regardless of who it was against).
    ha = -0.15 if is_home else 0.15
    raw_att = 1.25 * (1.0 - dfn) - 0.45 * (own_atk - 1.0) + ha
    raw_def = 1.25 * (atk - 1.0) + 0.45 * (own_dfn - 1.0) + ha
    if pos == "GKP":
        blend = raw_def
    elif pos == "DEF":
        blend = 0.66 * raw_def + 0.34 * raw_att
    elif pos == "MID":
        blend = 0.76 * raw_att + 0.24 * raw_def
    else:  # FWD
        blend = raw_att
    return _scale_fdr(raw_att), _scale_fdr(raw_def), _scale_fdr(blend)


def _rank_output(rank, pos: str) -> float:
    """Rough expected points/90 by FPL draft_rank — a fallback for players with
    too few minutes for a real rate (new signings, injury returnees)."""
    r = _num(rank, 9999)
    tier = (6.0 if r <= 8 else 5.2 if r <= 20 else 4.6 if r <= 45
            else 4.0 if r <= 90 else 3.4 if r <= 160 else 2.8 if r <= 280 else 2.2)
    return tier * (0.82 if pos in ("GKP", "DEF") else 1.0)


def _anchor_fix_mult(pos: str, opp_code: str, own_code: str, is_home: bool) -> float:
    """Fixture multiplier for the season-rate anchor, ~1.0 = neutral. Uses the
    SAME position-aware attack/defence read as `_pos_fdr`, so a GK/DEF facing the
    league's hottest attack is downgraded (their points are clean sheets) and a
    MID/FWD facing a leaky defence is upgraded — not just 'opponent concedes a
    lot', which is all the old anchor looked at and which barely moved a
    defender's number for a game against a great attacking side."""
    atk, dfn = _team_factor(opp_code)
    own_atk, own_dfn = _team_factor(own_code) if own_code else (1.0, 1.0)
    hm = 0.15 if is_home else -0.15
    # sign convention here: positive raw = EASY fixture (multiplier > 1).
    raw_att = -1.25 * (1.0 - dfn) + 0.45 * (own_atk - 1.0) + hm  # leaky opp / strong us = easy
    raw_def = -1.25 * (atk - 1.0) - 0.45 * (own_dfn - 1.0) + hm  # weak opp attack / solid us = easy
    if pos == "GKP":
        raw = raw_def
    elif pos == "DEF":
        raw = 0.62 * raw_def + 0.38 * raw_att
    elif pos == "MID":
        raw = 0.72 * raw_att + 0.28 * raw_def
    else:  # FWD
        raw = raw_att
    return max(0.55, min(1.45, 1.0 + 0.62 * raw))


def _anchor(el: dict, pos: str, ppg: float, frm: float, opp_code: str, is_home: bool,
            p_start: float, games: int = 6, own_code: str = "") -> float:
    """Season scoring-rate fallback. For GK/DEF the raw ppg is a poor early-season
    signal (clean sheets haven't accrued), so weight it lightly — the structural
    model already values a strong defence. For MID/FWD, ppg+form carry the
    attacking output the model can under-rate. When there's barely a sample,
    fall back to an expected output from FPL's own draft ranking."""
    fix_mult = _anchor_fix_mult(pos, opp_code, own_code, is_home)
    rot = 0.28 + 0.72 * p_start
    # A 3-GW ppg is barely a sample — a promoted club on a clean-sheet streak can
    # read 8.0. Regress it toward the player's own role expectation (FPL's
    # draft_rank), giving the raw rate full trust only by ~GW10.
    rank_base = _rank_output(el.get("draft_rank"), pos)
    trust = min(1.0, games / 10.0)
    ppg_r = trust * ppg + (1.0 - trust) * rank_base
    # `form` is a 4-game average — mostly noise at GW3, only worth ~30% weight by
    # GW12 — and it can't run away from the larger-sample `ppg`. This stops a
    # single haul inflating a player's value (and a quiet run deflating it).
    form_w = 0.14 + 0.16 * min(1.0, games / 12.0)
    frm_c = max(ppg_r - 2.5, min(ppg_r + 3.5, frm))
    base = ((1.0 - form_w) * ppg_r + form_w * frm_c) * fix_mult * rot
    if pos in ("GKP", "DEF"):
        base *= 0.7
    if _num(el.get("minutes")) < 200:
        base = max(base, rank_base * rot * (0.85 + 0.15 * fix_mult))
    return base


# How much the model above counts next to the season-rate anchor. On gameweeks 7 to 17
# of 2026-27 it beat the anchor at every position; the anchor keeps a share for
# what FPL's own draft rank knows about someone who has hardly played.
_MODEL_SHARE = 0.8


def _blend_gw(el, pos, sc, own_code, oc, ish, ps, pa, ppg, frm, games=6):
    """One fixture: structural model blended with the season-rate anchor."""
    model, cs, cmp = _gw_projection(el, pos, sc, own_code, oc, ish, ps, pa)
    anchor = _anchor(el, pos, ppg, frm, oc, ish, ps, games, own_code)
    x = _MODEL_SHARE * model + (1 - _MODEL_SHARE) * anchor if anchor > 0 else model
    return round(x, 2), cs, _moved(cmp, model, x)


def _moved(cmp: dict, old: float, new: float) -> dict:
    """The same spread, around another number."""
    return {**cmp, "lo": round(max(0.0, new - (old - cmp.get("lo", old))), 2),
            "hi": round(new + (cmp.get("hi", old) - old), 2)}


def _per_match(told: Mapping[int, float], gws: Sequence[int], kind: Sequence[float]) -> list[float | None]:
    """The learned model's numbers per gameweek, shared out over the matches in
    `gws` by how kind each one is. After the gameweeks it covers, the level it
    gave him stays."""
    share: Counter[int] = Counter()
    for gw, k in zip(gws, kind, strict=True):
        share[gw] += k
    told = {gw: x for gw, x in told.items() if gw in share}
    if not told:
        return [None] * len(gws)
    level = sum(told.values()) / sum(share[gw] for gw in told)
    return [k * (told[gw] / share[gw] if gw in told else level) for gw, k in zip(gws, kind, strict=True)]


def _mix(own: float, season: float, learned: float | None, games: int) -> float:
    """A fit player's points in one match, from three views of him: this file's
    number, his points per gameweek this season and the learned model's number,
    if it has one.

    The weights did best on gameweeks 7-14 of 2026-27, and for the learned model
    against the season also on 2022-23 to 2025-26. There, what his season says
    keeps gaining weight until about ten gameweeks are played."""
    w = min(1.0, games / 10.0)
    if learned is None:
        return (own + w * season) / (1.0 + w)
    return (own + w * season + 2.0 * learned) / (3.0 + w)


def build(next_gw: int, roster: dict[str, int], teams: int, league_id: str | None,
          horizon: int = HORIZON, role_overrides: dict | None = None,
          learned: Mapping[int, Mapping[str, float]] | None = None,
          news: Mapping[str, Any] | None = None,
          ) -> list[DraftRow]:  # pragma: no cover - network
    """Build the whole board. The season's results temporarily re-tune club
    strengths (`_BLENDED_STRENGTH`); that is cleared afterwards so a build has
    no lasting side effects on anything else in the process. `learned`: the
    learned model's points, {gameweek: {player: points}}. `news`: the
    articles kept for `next_gw`."""
    try:
        return _build(next_gw, roster, teams, league_id, horizon, role_overrides, learned or {}, news)
    finally:
        _BLENDED_STRENGTH.clear()


def _build(next_gw: int, roster: dict[str, int], teams: int, league_id: str | None,
           horizon: int, role_overrides: dict | None,
           learned: Mapping[int, Mapping[str, float]],
           news: Mapping[str, Any] | None = None) -> list[DraftRow]:  # pragma: no cover - network
    role_overrides = role_overrides or {}
    with _client() as c:
        data = bootstrap(c)
        fx = fixtures_by_gw(c)
        _blend_club_strength(_finished_fixtures(c),
                             {t["id"]: t["short_name"] for t in data["teams"]})
        cur_gw = data.get("events", {}).get("current") or (next_gw - 1)
        log = recent_games(c, cur_gw + 1, ST.LOOKBACK)
        rec = {eid: {gw: m for gw, (_, m) in g.items() if gw > cur_gw - 3} for eid, g in log.items()}
        duties = set_piece_takers(data["elements"], _classic_elements(c))
        for el in data["elements"]:
            el["duties"] = duties.get(el["id"], "")
        ownership: dict[int, int] = {}
        owner_names: dict[int, str] = {}
        locked: set[int] = set()
        if league_id:
            from fantasy.leagues.fpl import league as fpl_league

            try:
                ownership, owner_names, locked = fpl_league.fetch_ownership(c, league_id)
            except Exception as e:  # noqa: BLE001
                print(f"[draft] fpl ownership skipped: {reason(e)}", flush=True)

    sc = dict(_SCORING)
    sc.update({k: v for k, v in (data.get("settings", {}).get("scoring", {}) or {}).items()
               if k in _SCORING})
    club = {t["id"]: t["short_name"] for t in data["teams"]}
    # completed gameweeks = everything before the one we're picking for
    games = max(1, next_gw - 1)
    gw_list = list(range(next_gw, next_gw + horizon))

    # depth charts: {(team, element_type): [elements]}
    depth: dict[tuple, list] = {}
    for el in data["elements"]:
        depth.setdefault((el["team"], el["element_type"]), []).append(el)

    def _override_for(el: dict) -> float | None:
        v = role_overrides.get(str(el["id"])) or role_overrides.get(el.get("web_name", ""))
        if v is None:
            return None
        if isinstance(v, str):
            return {"start": 0.85, "bench": 0.15, "out": 0.0}.get(v.lower())
        return max(0.0, min(1.0, float(v)))

    # each club's remaining matches in order, and every player's chance of being
    # available for each of them
    today = min((f["day"] for f in fx.get(next_gw, []) if f["day"]), default=None) or date.today()
    matches: dict[int, list[tuple[int, dict]]] = {t: [] for t in club}
    for gw in sorted(g for g in fx if g >= next_gw):
        for f in sorted(fx[gw], key=lambda f: f["day"] or today):
            matches[f["h"]].append((gw, f))
            matches[f["a"]].append((gw, f))
    deadlines = {
        int(e["id"]): d for e in data.get("events", {}).get("data") or []
        if int(e["id"]) < next_gw and (d := _day(e.get("deadline_time")))
    }
    # whose match in the current gameweek is still to come: he's judged on the
    # gameweeks before it
    waiting = {el["id"] for el in data["elements"]
               if cur_gw < next_gw and cur_gw not in rec.get(el["id"], {})}
    missed = {
        el["id"]: AV.missed_gws(
            el, {gw: d for gw, d in deadlines.items() if gw != cur_gw or el["id"] not in waiting},
            rec.get(el["id"], {}),
        )
        for el in data["elements"]
    }
    chances = {
        el["id"]: AV.play_chances(
            el, _avail(el, False), [(gw == next_gw, f["day"] or today) for gw, f in matches[el["team"]]],
            today, missed=len(missed[el["id"]]),
        )
        for el in data["elements"]
    }

    mates = {
        key: [ST.Mate(str(el["id"]), el.get("web_name") or "",
                      {gw: s for gw, (s, _) in log.get(el["id"], {}).items() if gw not in missed[el["id"]]},
                      out=_avail(el, False) <= 0)
              for el in els]
        for key, els in depth.items()
    }

    heard = _heard(news, next_gw, data, fx.get(next_gw, []))

    rows: list[DraftRow] = []
    for el in data["elements"]:
        pos = FPL_POS.get(el["element_type"], "MID")
        own_code = club.get(el["team"], "")
        ppg = _num(el.get("points_per_game"))
        frm = _num(el.get("form"))
        mins_seen = _num(el.get("minutes"))
        # his role is judged on the gameweeks he was there for
        out_gws = missed[el["id"]]
        fit_log = [x for gw, x in sorted(log.get(el["id"], {}).items()) if gw not in out_gws]
        r_mins, r_started = [m for _, m in fit_log], [s for s, _ in fit_log]
        seen = max(1, games - len(out_gws) - (el["id"] in waiting))
        siblings = depth.get((el["team"], el["element_type"]), [])
        ovr = _override_for(el)
        chance = chances[el["id"]]
        said = heard.get(el["id"]) if ovr is None else None

        # each remaining match, and how kind it is to him next to the average one
        run = [(gw, f["h"] == el["team"], club.get(f["a"] if f["h"] == el["team"] else f["h"], ""))
               for gw, f in matches[el["team"]]]
        kind = [_anchor_fix_mult(pos, oc, own_code, ish) for _, ish, oc in run]
        kind = [k * len(kind) / sum(kind) for k in kind]
        season = _num(el.get("total_points")) / seen
        # the learned model can't tell an injury from being dropped: it has no
        # say on someone who has just sat gameweeks out
        told = {} if out_gws else {gw: x[ext] for gw, x in learned.items() if (ext := str(el["id"])) in x}
        says = _per_match(told, [gw for gw, *_ in run], kind)

        # every remaining match: projected if he's fit, then times the chance he is
        by_gw: dict[int, list[tuple]] = {}
        own_next = 0.0  # what this file's model alone says
        bump = opened = 0.0  # for the next match
        for i, (gw, ish, oc) in enumerate(run):
            bump_i = _depth_bump(el, siblings, lambda s, i=i: chances[s["id"]][i])
            opened_i = sum(1.0 - chances[s["id"]][i] for s in siblings
                           if s["id"] != el["id"] and _started_last(log.get(s["id"], {})))
            if i == 0:
                bump, opened = bump_i, opened_i
            ps, pa = _p_start(el, seen, r_mins, bump_i, ovr, True, r_started, opened_i)
            if i == 0 and gw == next_gw:
                ps, pa = _after_news(ps, pa, chance[i], said)
            own_x, cs, c = _blend_gw(el, pos, sc, own_code, oc, ish, ps, pa, ppg, frm, games)
            if gw == next_gw:
                own_next += chance[i] * own_x
            fit_x = round(_mix(own_x, season * kind[i], says[i], games), 2)
            by_gw.setdefault(gw, []).append((chance[i], fit_x, cs, _moved(c, own_x, fit_x), oc, ish))
        fit_ps, _ = _p_start(el, seen, r_mins, bump, ovr, True, r_started, opened)
        there = chance[0] if chance else _avail(el, False)
        now_ps, _ = _after_news(fit_ps, 0.0, there, said)
        p_start = round(now_ps * there, 3)
        p_any = min(0.99, p_start + 0.13 * (1 - p_start)) if p_start > 0 else 0.0

        gws, fit_gws = [], []
        for gw in gw_list:
            if gw not in by_gw:
                gws.append({"gw": gw, "opp": "", "home": None, "fdr": 0,
                            "xpts": 0.0, "lo": 0.0, "hi": 0.0, "cs": 0.0})
                fit_gws.append(0.0)
                continue
            gx = fx_x = gcs = glo = ghi = 0.0
            opps = []
            off_fdr = att_fdr = def_fdr = 3
            for ch, fit_x, cs, c, oc, ish in by_gw[gw]:
                x = ch * fit_x
                gx += x
                fx_x += fit_x
                if ch > 0:
                    glo += max(0.0, x - (fit_x - c.get("lo", fit_x)))
                    ghi += x + (c.get("hi", fit_x) - fit_x)
                gcs = max(gcs, cs)
                att_fdr, def_fdr, off_fdr = _pos_fdr(pos, oc, ish, own_code)
                opps.append(f"{oc} ({'H' if ish else 'A'})")
            gws.append({"gw": gw, "opp": " + ".join(opps),
                        "home": by_gw[gw][0][5], "fdr": off_fdr,
                        "fdrAtt": att_fdr, "fdrDef": def_fdr,
                        "xpts": round(gx, 2), "lo": round(glo, 2), "hi": round(ghi, 2),
                        "cs": gcs})
            fit_gws.append(round(fx_x, 2))

        next_x = gws[0]["xpts"] if gws else 0.0
        horizon_x = round(sum(g["xpts"] for g in gws), 2)
        fit_next = fit_gws[0] if fit_gws else next_x
        fit_horizon = round(sum(fit_gws), 2)

        # rest-of-season: every remaining GW (lightweight — just sum xpts)
        ros_x = sum(ch * fit_x for ms in by_gw.values() for ch, fit_x, *_ in ms)
        ros_gws = len(by_gw)
        share_ros = sum(chance) / len(chance) if chance else 1.0
        near = [ch for gw, ms in by_gw.items() if gw in gw_list for ch, *_ in ms]
        share_near = sum(near) / len(near) if near else 1.0
        # regress the per-GW rate toward a positional baseline the further out we
        # look — a current hot/cold run shouldn't be extrapolated flat for ~30 GW.
        if ros_gws >= 4:
            rot = 0.28 + 0.72 * fit_ps
            pos_base = {"GKP": 3.5, "DEF": 3.7, "MID": 4.1, "FWD": 4.4}[pos] * rot * share_ros
            shrink = 0.22 * min(1.0, ros_gws / 24.0)
            per_gw = ros_x / ros_gws
            ros_x = ((1.0 - shrink) * per_gw + shrink * pos_base) * ros_gws
        ros_x = round(ros_x, 1)

        # yellow-card / suspension watch
        yc = int(_num(el.get("yellow_cards")))
        yc_to_ban = bookings_to_ban(yc, 39 - len(matches[el["team"]]))
        yc90 = round(_num(el.get("yellow_cards")) / max(1.0, mins_seen / 90.0), 2)

        comp: dict = {}
        cs0 = gws[0]["cs"] if gws else 0.0
        first = next((f for f in fx.get(next_gw, []) if el["team"] in (f["h"], f["a"])), None)
        if first:
            ish = first["h"] == el["team"]
            oc = club.get(first["a"] if ish else first["h"], "")
            _m, cs0, comp = _gw_projection(el, pos, sc, own_code, oc, ish, p_start, p_any)

        unavailable = el.get("status", "a") in ("i", "s", "u", "n") or (
            el.get("chance_of_playing_next_round") is not None
            and _num(el.get("chance_of_playing_next_round")) < 75
        )
        gone = AV.absence(el, today)
        group = mates[(el["team"], el["element_type"])]
        start_why = ST.why(
            el, next(m for m in group if m.ext_id == str(el["id"])), group,
            missed=len(out_gws), override=ovr is not None,
            opened_by=[m for m in group if m.out and m.ext_id != str(el["id"])
                       and _started_last(log.get(int(m.ext_id), {}))],
            lineups=(said.named, said.left_out) if said else (0, 0),
        )
        rows.append(DraftRow(
            sport="fpl", ext_id=str(el["id"]),
            name=el.get("web_name") or f"{el.get('first_name','')} {el.get('second_name','')}".strip(),
            team=own_code, positions=[pos], primary_pos=pos,
            proj_points=round(next_x, 2),
            adp=_num(el.get("draft_rank")) or 9999,
            provider_rank=el.get("draft_rank"),
            injury_status=el.get("status", "a"),
            outlook=el.get("news") or "",
            **whose(el["id"], ownership, owner_names, locked),
            set_piece=el["duties"],
            next_opp=gws[0]["opp"] if gws else "",
            next_fdr=int(gws[0]["fdr"]) if gws else 0,
            form=frm, minutes=int(mins_seen),
            raw={
                "gws": gws, "horizon_xpts": horizon_x, "cs_prob": round(cs0, 3),
                "components": comp, "own_next": round(own_next, 2),
                "fit_next": fit_next, "fit_horizon": fit_horizon, "unavailable": bool(unavailable),
                "ros_xpts": ros_x, "ros_gws": ros_gws,
                "ros_ppg": round(ros_x / ros_gws, 2) if ros_gws else 0.0,
                "yellows": yc, "yc_to_ban": yc_to_ban, "yc90": yc90,
                "susp_risk": yc_to_ban <= 1,
                "p_start": round(p_start, 2),
                "start_why": start_why,
                "role": positions().get(el.get("code") or 0, ""),
                "started": [gw for gw, (s, _) in sorted(log.get(el["id"], {}).items()) if s],
                # while he's out: how much of each window he should be there
                # for, his start chance when fit, and when we expect him
                "avail_near": round(share_near, 3), "avail_ros": round(share_ros, 3),
                "fit_start": round(fit_ps, 2),
                "weeks_out": round((gone.back - today).days / 7, 1) if gone and gone.back else None,
                "return_note": gone.note if gone else "",
                "return_assumed": bool(gone and gone.assumed),
                "ppg": ppg, "total_points": el.get("total_points"),
                # the Champions League part looks him up by this
                "full_name": f"{el.get('first_name', '')} {el.get('second_name', '')}".strip(),
                "ict": _num(el.get("ict_index")),
                # Season, Premier-League-scoped advanced stats, all per 90 so
                # they compare across players regardless of minutes.
                "ict90": round(_num(el.get("ict_index")) / max(1.0, mins_seen / 90.0), 1),
                "inf90": round(_num(el.get("influence")) / max(1.0, mins_seen / 90.0), 1),
                "cre90": round(_num(el.get("creativity")) / max(1.0, mins_seen / 90.0), 1),
                "thr90": round(_num(el.get("threat")) / max(1.0, mins_seen / 90.0), 1),
                "xgi90": round(_num(el.get("expected_goal_involvements")) /
                               max(1.0, mins_seen / 90.0), 2),
                "xgc90": round(_num(el.get("expected_goals_conceded")) /
                               max(1.0, mins_seen / 90.0), 2),
                "starts": int(_num(el.get("starts"))),
            },
        ))

    _compute_vbd(rows, roster or FPL_ROSTER, teams)
    rows.sort(key=lambda r: (-(r.raw or {}).get("horizon_xpts", 0), -(r.proj_points or 0)))
    return rows


def _compute_vbd(rows: list[DraftRow], roster: dict[str, int], teams: int) -> None:
    by_pos: dict[str, list[DraftRow]] = {}
    for r in rows:
        by_pos.setdefault(r.primary_pos, []).append(r)
    for pos, lst in by_pos.items():
        lst.sort(key=lambda r: -(r.raw or {}).get("horizon_xpts", 0))
        demand = max(1, round(roster.get(pos, 3) * teams * 0.7))
        idx = max(0, min(len(lst) - 1, demand - 1))
        repl = (lst[idx].raw or {}).get("horizon_xpts", 0.0) if lst else 0.0
        for r in lst:
            r.vbd = round((r.raw or {}).get("horizon_xpts", 0.0) - repl, 2)
