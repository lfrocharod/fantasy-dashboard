"""Parsers for UEFA Champions League Fantasy feed JSON.

Shapes below are the real 2026 feeds (competition id 90): players, teams and
fixtures.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from dateutil import parser as dateparser

from fantasy.leagues.ucl.types import (
    Fixture,
    Player,
    Position,
    Season,
    Team,
)

# UEFA's Fantasy feeds emit *naive* wall-clock times in their own timezone
# (Nyon / Zurich — CET in winter, CEST in summer). Treat them as such, not UTC,
# or every kickoff and deadline is off by an hour or two.
_UEFA_TZ = ZoneInfo("Europe/Zurich")

_SKILL_TO_POS: dict[int, Position] = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}


def _pick(d: dict, *names: str, default: Any = None) -> Any:
    for n in names:
        if n in d and d[n] not in (None, ""):
            return d[n]
    return default


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _i(v: Any, default: int = 0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _opt_i(v: Any) -> int | None:
    return _i(v) if v not in (None, "", " ") else None


def unwrap(data: Any, *keys: str, depth: int = 0) -> Any:
    """Return data['data']['value'][…] style nested content, tolerating shape drift."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and depth < 6:
        for k in keys:
            if k in data:
                got = unwrap(data[k], *keys, depth=depth + 1)
                if got not in (None, [], {}):
                    return got
        for v in data.values():
            if isinstance(v, (dict, list)):
                got = unwrap(v, *keys, depth=depth + 1)
                if isinstance(got, list) and got:
                    return got
    return data if isinstance(data, list) else []


_LIST_KEYS = ("data", "value", "playerList", "players", "list", "rest", "leaderBoardList")


def _rows(feed: Any) -> list[dict]:
    v = feed
    if isinstance(feed, dict):
        v = feed.get("data", feed)
        if isinstance(v, dict):
            v = v.get("value", v)
    if isinstance(v, list):
        return v
    return unwrap(feed, *_LIST_KEYS)


def _dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        d = dateparser.parse(str(v))
    except (ValueError, OverflowError):
        return None
    if d is None:
        return None
    # naive -> it's Zurich wall-clock; normalise everything to UTC for storage
    if d.tzinfo is None:
        d = d.replace(tzinfo=_UEFA_TZ)
    return d.astimezone(UTC)


# --------------------------------------------------------------------------


def parse_teams(feed: Any) -> dict[int, Team]:
    out: dict[int, Team] = {}
    for r in _rows(feed):
        tid = _i(_pick(r, "id", "tId", "teamId"))
        if not tid:
            continue
        out[tid] = Team(
            uefa_team_id=tid,
            name=str(_pick(r, "webName", "offName", "shortName", "tName", default=f"Team {tid}")),
            code=str(_pick(r, "countryCode", "cCode", "shortName", default="")),
        )
    return out


# UEFA's status letters, by the names its own site gives them. In the eleven
# (P), on the bench (B), has played (W) and club qualified (PQ) say nothing
# against a player's fitness. Anything new counts as a doubt.
_FIT = frozenset({"", "0", "P", "B", "W", "PQ"})
_OUT = {"NIS": "not in the squad", "E": "eliminated", "U": "unavailable", "2": "out", "3": "out"}
_FLAGS = {"I": "injured", "S": "suspended", "R": "suspended"}  # R: sent off


def _status(letter: str, active: bool, doubt: bool) -> tuple[int, str]:
    """(status code, what to call it) from UEFA's status letter."""
    if letter in _OUT or not active:
        return 2, _OUT.get(letter, "not active")
    if letter in _FIT and not doubt:
        return 0, ""
    return 1, _FLAGS.get(letter, "doubtful")


def parse_players(feed: Any, played: Mapping[int, int] | None = None) -> tuple[list[Player], dict[int, Team]]:
    """`played`: matches each club has finished this season, for `minutes_prior`."""
    players: list[Player] = []
    teams: dict[int, Team] = {}
    # per player: (penalty attempts signal, goals) — used after the loop to rank
    # each club's likely first-choice penalty taker.
    pen_signal: dict[int, tuple[float, int]] = {}
    raw_minutes: dict[int, float] = {}  # uefa_player_id -> UEFA-competition minutes
    for r in _rows(feed):
        pid = _i(_pick(r, "id", "pId", "playerId"))
        if not pid:
            continue
        tid = _i(_pick(r, "tId", "teamId"))
        if tid and tid not in teams:
            teams[tid] = Team(
                uefa_team_id=tid,
                name=str(_pick(r, "tName", default=f"Team {tid}")),
                code=str(_pick(r, "cCode", default="")),
            )

        status_code, detail = _status(
            str(_pick(r, "pStatus", default="")).strip().upper(),
            active=_i(_pick(r, "isActive", default=1)) != 0,
            doubt=str(_pick(r, "qStatus", default="")).strip() not in ("", "0"),
        )

        price = _f(_pick(r, "value", "price"))
        last_pts = _i(_pick(r, "totPts", "totalPoints"))
        last_mins = _f(_pick(r, "minsPlyd", "minutesPlayed"))
        t_in = _f(_pick(r, "mTransferIn", "transferIn"))
        t_out = _f(_pick(r, "mTransferOut", "transferOut"))
        net = t_in - t_out
        momentum = round(math.tanh(net / 8000.0), 3)
        pos = _SKILL_TO_POS.get(_i(_pick(r, "skill")), "MID")
        # Penalty-taker signal: missing a penalty is near-proof you're on them.
        # (`pS` is a keeper's penalties saved; the feed doesn't say who scored one.)
        goals = _i(_pick(r, "gS", "goalsScored"))
        pen_signal[pid] = (_f(_pick(r, "pM", "penaltyMiss")), goals)

        # Live matchday state: `curGDPts` is points banked so far this matchday,
        # `isPlayed`/`teamPlayed` whether they've featured. Both are 0 outside a
        # live/finished matchday, so we only trust them when a fixture says so.
        live_pts_raw = _pick(r, "curGDPts", "gdPoints", "gdPts")
        live_played = bool(
            _i(_pick(r, "isPlayed", "isplayed", default=0))
            or _i(_pick(r, "teamPlayed", "teamPlyd", default=0))
        )

        players.append(
            Player(
                uefa_player_id=pid,
                name=str(_pick(r, "latinName", "pFName", "pDName", "pName", default=f"Player {pid}")),
                team_id=tid,
                position=pos,
                price=price,
                uefa_total_points=last_pts,
                uefa_form=_f(_pick(r, "avgPlayerPts", "pForm")),  # points per match, for display
                selected_pct=_f(_pick(r, "selPer", "selectedBy")),
                price_momentum=momentum,
                status_code=status_code,
                status_detail=detail,
                live_points=_opt_i(live_pts_raw),
                live_played=live_played,
                season=Season(
                    minutes=last_mins, goals=goals, assists=_f(_pick(r, "assist")),
                    from_outside=_f(_pick(r, "gOB")), penalties_won=_f(_pick(r, "pE")),
                    recoveries=_f(_pick(r, "bR")), saves=_f(_pick(r, "saves")),
                ),
            )
        )
        raw_minutes[pid] = last_mins

    _mark_penalty_takers(players, pen_signal)
    _set_minutes_prior(players, raw_minutes, played or {})
    return players, teams


def _set_minutes_prior(players: list[Player], raw_minutes: dict[int, float], played: Mapping[int, int]) -> None:
    """How much of his club's Champions League football each player has played.

    UEFA's minutes start again every season, so after one matchday an ever-present
    has 90. Before the first one they're last season's total, which is set against
    a near-ever-present at the same club (the 3rd-most-played squad member, so one
    freak total can't set the bar). With no minutes at all every prior is 0 and the
    model falls back on its other signals."""
    # matches in UEFA's totals: a few keepers never miss a minute. The feed can
    # be a matchday behind the results.
    counted = math.ceil(max(raw_minutes.values(), default=0.0) / 90.0)
    for p in players:
        p.club_matches = min(played.get(p.team_id, 0), counted)
        if p.club_matches:
            p.minutes_prior = round(min(1.0, raw_minutes.get(p.uefa_player_id, 0.0) / (90.0 * p.club_matches)), 3)
    if any(p.club_matches for p in players):
        return
    by_club: dict[int, list[float]] = {}
    for p in players:
        by_club.setdefault(p.team_id, []).append(raw_minutes.get(p.uefa_player_id, 0.0))
    club_ref: dict[int, float] = {}
    for tid, arr in by_club.items():
        top = sorted(arr, reverse=True)
        ref = top[2] if len(top) >= 3 else (top[0] if top else 0.0)
        # floor so an early-knockout club (few games played) doesn't inflate
        # every squad member toward "nailed".
        club_ref[tid] = max(ref, 900.0)
    for p in players:
        rm = raw_minutes.get(p.uefa_player_id, 0.0)
        ref = club_ref.get(p.team_id, 0.0)
        p.minutes_prior = round(min(1.0, rm / ref), 3) if ref > 0 and rm > 0 else 0.0


def _mark_penalty_takers(players: list[Player], pen_signal: dict[int, tuple[float, int]]) -> None:
    """Best-guess first-choice penalty taker per club: whoever has direct penalty
    evidence (missed one), breaking ties on goals scored. Only a hint."""
    by_club: dict[int, list[Player]] = {}
    for p in players:
        by_club.setdefault(p.team_id, []).append(p)
    for squad in by_club.values():
        ranked = sorted(
            squad,
            key=lambda p: (pen_signal.get(p.uefa_player_id, (0.0, 0))[0],
                           pen_signal.get(p.uefa_player_id, (0.0, 0))[1]),
            reverse=True,
        )
        if not ranked:
            continue
        top = ranked[0]
        sig, _g = pen_signal.get(top.uefa_player_id, (0.0, 0))
        if sig > 0:
            top.set_piece = "PK"
            if len(ranked) > 1 and pen_signal.get(ranked[1].uefa_player_id, (0.0, 0))[0] > 0:
                ranked[1].set_piece = "PK2"


@dataclass(slots=True)
class MatchdayInfo:
    matchday: int
    deadline: datetime | None
    is_current: bool
    # in-matchday substitutions the game allows, and how many roll over
    subs_allowed: int = 3
    subs_carry: int = 0


def parse_fixtures(
    feed: Any, fallback_md: int = 1
) -> tuple[list[Fixture], dict[int, Team], list[MatchdayInfo]]:
    fixtures: list[Fixture] = []
    teams: dict[int, Team] = {}
    md_info: list[MatchdayInfo] = []

    for md in _rows(feed):
        md_id = _i(_pick(md, "mdId", "matchday", "gameday"), fallback_md)
        md_info.append(
            MatchdayInfo(
                matchday=md_id,
                deadline=_dt(_pick(md, "deadline")),
                # tri-state: 2 = already played, 1 = the open matchday, 0 = future.
                # Only 1 is "current" — truthiness would flag every finished MD too.
                is_current=_i(_pick(md, "mdIsCurrent", "gdIsCurrent")) == 1,
                subs_allowed=_i(_pick(md, "subsAllowed", "subAllowed"), 3) or 3,
                subs_carry=_i(_pick(md, "maxSubsCf", "subsCf", "subCarryFwd"), 0),
            )
        )
        for m in md.get("match", []) if isinstance(md, dict) else []:
            mid = _i(_pick(m, "mId", "matchId", "id"))
            if not mid:
                continue
            ht, at = _i(_pick(m, "htId")), _i(_pick(m, "atId"))
            if not (ht and at):
                continue  # not drawn yet
            for tid, nm, cc in (
                (ht, _pick(m, "htName", default=f"Team {ht}"), _pick(m, "htCCode", default="")),
                (at, _pick(m, "atName", default=f"Team {at}"), _pick(m, "atCCode", default="")),
            ):
                if tid and tid not in teams:
                    teams[tid] = Team(uefa_team_id=tid, name=str(nm), code=str(cc))
            status_raw = str(_pick(m, "matchStatus", default="0"))
            status = (
                "finished" if status_raw in ("2", "3")
                else "live" if _i(_pick(m, "isLive")) or status_raw == "1"
                else "upcoming"
            )
            fixtures.append(
                Fixture(
                    uefa_match_id=mid,
                    matchday=md_id,
                    home_team_id=ht,
                    away_team_id=at,
                    kickoff=_dt(_pick(m, "dateTime", "dateTimeLock")),
                    status=status,
                    home_goals=_opt_i(_pick(m, "htScore")),
                    away_goals=_opt_i(_pick(m, "atScore")),
                )
            )
    return fixtures, teams, md_info


def current_matchday(md_info: Iterable[MatchdayInfo], default: int = 1) -> int:
    cur = [m for m in md_info if m.is_current]
    if cur:
        return cur[0].matchday
    future = sorted(
        (m for m in md_info if m.deadline and m.deadline > datetime.now(UTC)),
        key=lambda m: m.deadline,  # type: ignore[arg-type,return-value]
    )
    if future:
        return future[0].matchday
    allmd = [m.matchday for m in md_info]
    return max(allmd) if allmd else default
