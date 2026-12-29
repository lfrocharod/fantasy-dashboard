"""Per-player expected-points (xPts) model for one matchday.

Pure function of plain dataclasses + params, so it unit-tests without a DB or
network. See tests/test_projections.py.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable

from fantasy import MODEL_VERSION
from fantasy.leagues.ucl import scoring
from fantasy.leagues.ucl.model.params import ModelParams
from fantasy.leagues.ucl.sources.blend import Signal, compose
from fantasy.leagues.ucl.types import Player, PlayerStat, Position, Projection, Team

# The UCL pages show no xGI/90 rate for a matched xG sample below this: it's too
# small, or the match is a bad one.
MIN_XG_MINUTES = 200.0

Chances = dict[int, float]  # points -> how likely they are


def _counts(mean: float, shape: float = 1e6) -> list[float]:
    """Chances of 0, 1, 2, … A small `shape` spreads them wider than a Poisson count."""
    out = [(1.0 + mean / shape) ** -shape]
    for k in range(1, 16):
        out.append(out[-1] * (shape + k - 1) / k * mean / (mean + shape))
    out[-1] += 1.0 - sum(out)
    return out


def _points(counts: Iterable[float], worth: Callable[[int], int]) -> Chances:
    out: Chances = defaultdict(float)
    for n, chance in enumerate(counts):
        out[worth(n)] += chance
    return out


def _mean(chances: Chances) -> float:
    return sum(points * chance for points, chance in chances.items())


def _together(parts: Iterable[Chances]) -> Chances:
    """Chances of the parts' sum."""
    out: Chances = {0: 1.0}
    for part in parts:
        total: Chances = defaultdict(float)
        for x, p in out.items():
            for y, q in part.items():
                total[x + y] += p * q
        out = total
    return out


def _percentile(chances: Chances, share: float) -> float:
    """The points `share` of the outcomes stay below, each score spread over the
    half point on either side so that close players still differ."""
    left = share
    for points in sorted(chances):
        if chances[points] >= left:
            return points - 0.5 + left / chances[points]
        left -= chances[points]
    return max(chances, default=0) + 0.5


# What a start brings, by position, from all 2,322 starts of matchdays 1 to 6 in
# 2026/27 (UEFA's match statistics): how long it lasts, how often it reaches 60
# minutes, and what cards, own goals and penalties missed or given away cost.
# After six matches nobody's own record of those says anything yet.
START_MINUTES: dict[Position, float] = {"GK": 89.0, "DEF": 85.0, "MID": 79.0, "FWD": 76.0}
PLAYS_60: dict[Position, float] = {"GK": 0.99, "DEF": 0.95, "MID": 0.92, "FWD": 0.91}
MISTAKES: dict[Position, float] = {"GK": 0.05, "DEF": 0.23, "MID": 0.20, "FWD": 0.14}
SUB_MINUTES = 20.0

# A player's own numbers count, mixed with what's usual for his position and
# price. `*_WORTH` is how many matches the usual counts for: the less a number is
# down to chance, the sooner his own takes over. All of it is measured on
# matchdays 1 to 6 of 2026/27, each predicted from the ones before it.

# Balls recovered in 90 minutes. Midfielders differ most: some 1, others over 7.
RECOVERIES: dict[Position, float] = {"GK": 0.0, "DEF": 5.2, "MID": 3.5, "FWD": 1.3}
RECOVERIES_WORTH: dict[Position, float] = {"GK": 1.0, "DEF": 5.6, "MID": 1.6, "FWD": 5.0}
# A keeper's saves, next to what the fixture says. Penalties are too rare to tell
# keepers apart: 4 saved in 216 matches.
SAVES_WORTH = 12.0
PENALTIES_SAVED = 0.018

# Attacking threat: the points his goals and assists should bring in 90 minutes,
# from his chances in the league (xG without penalties, and xA). The usual is a
# base, and this much for each €1m above €4m.
USUAL_THREAT: dict[Position, tuple[float, float]] = {
    "GK": (0.0, 0.0), "DEF": (0.68, 0.21), "MID": (0.86, 0.50), "FWD": (1.80, 0.38),
}
THREAT_WORTH = 12.0
# Goals and assists in six Champions League matches are mostly luck: counting one
# of them like a league match made the projections worse.
UCL_MATCH_WORTH = 0.3
# What a start then brings against an average side in goals, assists and the match
# award: a base, this much for each €1m above €4m, and for each point of threat.
ATTACK: dict[Position, tuple[float, float, float]] = {
    "GK": (0.015, 0.0, 0.0), "DEF": (-0.22, 0.0, 1.22), "MID": (-0.47, 0.14, 1.10), "FWD": (-1.43, 0.24, 1.04),
}
# how those points split into goals and assists (the rest is the match award)
ATTACK_SPLIT: dict[Position, tuple[float, float]] = {
    "GK": (0.0, 1.0), "DEF": (0.55, 0.32), "MID": (0.55, 0.32), "FWD": (0.67, 0.23),
}
# How much of the opponent's strength those points feel.
OPPONENT_WEIGHT = 0.8
# Goals a side scored in a match while all this was measured.
MEASURED_GOALS = 1.85
# Goals spread wider than a Poisson count: at 1.85 a match, sides kept a clean
# sheet in 20% of theirs, not 16%. One player's goals spread wider still.
TEAM_GOALS_SHAPE, PLAYER_GOALS_SHAPE = 5.0, 2.6
# Saves a keeper makes for each goal expected against him.
SAVES_PER_GOAL = 1.84


# An official lineup, as a projection's parts keep it (0: it isn't out).
OFFICIAL = {"start": 1.0, "bench": -1.0, "out": -2.0}


def comes_on(p_start: float) -> float:
    """Chance that someone who doesn't start comes on: half the time for a player
    who often starts, hardly ever for one who never does."""
    return 0.0 if p_start <= 0 else min(0.53, max(0.03, 1.9 * (p_start - 0.07)))


# This season's Champions League minutes say most about who starts there. Each
# match a club has played counts as one, and everything else together as two.
# For a keeper that's half a match: he's first choice or he isn't. (On matchdays
# 2 to 6 of 2026/27 anything from 1 to 3 does about as well for the others.)
OTHER_SIGNALS_WORTH: dict[Position, float] = {"GK": 0.5, "DEF": 2.0, "MID": 2.0, "FWD": 2.0}

# How much his chance to start in the league now counts, where it's known (English
# clubs, see sources/premier_league.py). On matchdays 2 to 6 of 2026/27 (some 130
# players of 5 clubs) it brought the start chances closer to what happened on all
# five. From 0.2 to 0.4 does about as well; the older the last Champions League
# match, the more it should count, and before matchday 7 that's six weeks.
LEAGUE_NOW_WORTH = 0.3

# What a flag takes off a player's start chance on the day of a match. It fades
# for matches further off: of the 353 players flagged before matchdays 4 to 6 of
# 2026/27, 7% started that matchday (14% of their usual chance), 25% started the
# next (47%) and 30% the one after (56%).
_FLAG_COST = {"injured": 0.85, "doubtful": 0.5}
_RECOVERY_DAYS = 28.0


def fitness(player: Player, days_ahead: float = 0.0, next_match: bool = True) -> float:
    """The share of his usual start chance a player keeps for a match this far off."""
    if player.status_code != 1:
        return float(player.status_code == 0)
    if player.status_detail == "suspended":
        return 0.0 if next_match else 1.0
    cost = _FLAG_COST.get(player.status_detail, _FLAG_COST["doubtful"])
    return 1.0 - cost * math.exp(-max(0.0, days_ahead) / _RECOVERY_DAYS)


def compose_start(
    player: Player, stat: PlayerStat | None, form, confirmed: str | None = None, fit: float | None = None,
) -> tuple[float, float, str]:
    """Blend every start-probability signal we have into one number.

    Returns (p_start, disagreement, why). Sources, in rough order of trust:
      * uefa_minutes     — his share of the club's Champions League minutes this
                           season, each match counting as one
      * league_start     — for the English clubs, his chance to start in the
                           league now, on top of all the others
      * recent_form      — starts / minutes in the last few league matches
      * understat_mins   — domestic-league minutes share
      * a flat 0.70 prior anchors players we know nothing about.
    `fit` scales the result down for an injury or a doubt (see `fitness`).
    """
    fit = fitness(player) if fit is None else fit
    if player.status_code >= 2 and confirmed != "start":
        return 0.0, 0.0, "ruled out"

    # An official lineup is ground truth — it beats every model signal.
    if confirmed == "out":
        return 0.0, 0.0, "not in the official squad"
    if confirmed == "start":
        return (0.9 if player.status_code == 1 else 0.99), 0.0, "confirmed XI"
    if confirmed == "bench":
        return 0.03, 0.0, "confirmed benched"

    sigs: list[Signal] = []
    rm = getattr(form, "recent_matches", 0) if form is not None else 0
    has_form = rm >= 2
    solid_form = rm >= 4  # enough games to override a season-long role prior
    if has_form:
        start_rate = form.recent_starts / rm
        rate = 0.65 * start_rate + 0.35 * min(1.0, form.recent_minutes / (rm * 90.0))
        # confidence scales with SAMPLE SIZE — a 2-game sample is weak evidence,
        # a 5-game one is strong. (Kane on 2 domestic games shouldn't outweigh
        # a season of being Bayern's nailed starter.)
        sigs.append(Signal("recent_form", rate, confidence=min(0.9, 0.22 + 0.14 * rm)))
    mp = getattr(player, "minutes_prior", 0.0) or 0.0
    if has_form:
        if rm >= 3 and form.recent_starts == rm:
            # a perfect record on a cheap player who never featured in this
            # competition last season is often reserve/academy form matched to
            # a similar name — trust it much less.
            conf = 0.45 if (mp == 0 and player.price and player.price < 5.5) else 0.9
            sigs.append(Signal("settled_xi", 0.965, confidence=conf))
        elif rm >= 3 and start_rate <= 0.34:
            sigs.append(Signal("settled_xi", 0.22, confidence=0.75))
    if mp > 0 and not player.club_matches:
        # last season's competition minutes as a role prior. Give it real weight
        # unless we have a solid recent-form sample that supersedes it.
        conf = 0.22 if solid_form else (0.42 if has_form else 0.50)
        sigs.append(Signal("uefa_minutes", mp, confidence=conf))
    if stat and stat.matches > 0 and not solid_form:
        sigs.append(
            Signal("understat_mins", min(1.0, stat.minutes / (stat.matches * 90.0)),
                   confidence=min(0.5, 0.28 + 0.04 * stat.matches))
        )
    # price is a coarse role prior: a premium-priced player is almost always a
    # starter. In CL Fantasy a €9m+ price tag = a genuine star, so weight it
    # hard for that bracket — it rescues Kane / Mbappé / Haaland when the
    # domestic-form scrape is thin or stale.
    if player.price:
        premium = player.price >= 9.0
        sigs.append(
            Signal("price_role", min(0.96, 0.30 + 0.06 * player.price),
                   confidence=(0.5 if premium else 0.25) if has_form else (0.6 if premium else 0.42))
        )
    # floor-priced, zero competition minutes, no recent form -> a deep-squad /
    # academy body. Without this they sit at the ~0.6 prior and clutter the
    # predicted XI above thin-data first-teamers. Barely-owned €5-5.5 bodies on
    # a club we already have form for (so their blank is real, not un-scraped)
    # get the same treatment — that's the Cardozo / Yáñez / Assomo bracket.
    owned = (getattr(player, "selected_pct", 0.0) or 0.0)
    if not has_form and mp == 0 and player.price and (
        player.price <= 4.5 or (player.price <= 5.5 and owned < 1.0)
    ):
        sigs.append(Signal("deep_squad", 0.18, confidence=0.55))

    settled = any(s.source == "settled_xi" for s in sigs)
    c = compose(
        sigs,
        prior=0.68,
        prior_weight=0.0 if settled else (0.05 if has_form else 0.12),
        lo=0.05,
        hi=0.98,
    )
    if c is None:
        base = 0.70
        disagree, why = 0.0, "prior only"
    else:
        base, disagree, why = c.value, c.disagreement, c.why()
    if n := player.club_matches:
        others = OTHER_SIGNALS_WORTH[player.position]
        base = (n * mp + others * base) / (n + others)
        why = f"uefa_minutes {mp:.2f} over {n}, {why}"
    if player.league_start is not None:
        base += LEAGUE_NOW_WORTH * (player.league_start - base)
        why = f"league now {player.league_start:.2f}, {why}"
    if fit < 1:
        base *= fit
        why += f" · {player.status_detail or 'doubtful'}"
    return round(base, 3), disagree, why


def fit_lineup(chances: list[float], places: int) -> list[float]:
    """Start chances for one club's players, lowered until they add up to the
    places there are (1 keeper, 10 others). Judged one by one they add up to
    more: two keepers at 70% each. Everyone's odds shrink by the same factor,
    so sure starters barely move and the doubtful ones give way."""
    if sum(chances) <= places:
        return chances
    lo, hi = 0.0, 1.0
    for _ in range(40):
        k = (lo + hi) / 2
        fitted = [p * k / (1 - p + p * k) for p in chances]
        lo, hi = (k, hi) if sum(fitted) < places else (lo, k)
    return [round(p, 3) for p in fitted]


def threat(player: Player, stat: PlayerStat | None) -> float:
    """Points his goals and assists should bring in 90 minutes (see USUAL_THREAT)."""
    goal, assist, season = scoring.GOAL_POINTS[player.position], scoring.ASSIST_POINTS, player.season
    base, per_million = USUAL_THREAT[player.position]
    points, matches = THREAT_WORTH * max(0.0, base + per_million * (player.price - 4.0)), THREAT_WORTH
    if stat and stat.minutes >= MIN_XG_MINUTES:
        points += stat.minutes / 90.0 * (goal * stat.npxg90 + assist * stat.xag90)
        matches += stat.minutes / 90.0
    points += UCL_MATCH_WORTH * (goal * season.goals + assist * season.assists
                                 + scoring.GOAL_FROM_OUTSIDE * season.from_outside
                                 + scoring.PENALTY_WON * season.penalties_won)
    return points / (matches + UCL_MATCH_WORTH * season.minutes / 90.0)


def _mixed(usual: float, worth: float, own_total: float, minutes: float) -> float:
    """What to expect in 90 minutes, the usual counting for `worth` matches."""
    return (usual * worth + own_total) / (worth + minutes / 90.0)


def _opponent_factor(opp: Team, is_home: bool, params: ModelParams) -> float:
    """How much this fixture inflates/deflates attacking output: leaky opponent
    and home advantage push it up."""
    ha = params.home_adv if is_home else 1.0 / params.home_adv
    return max(0.2, opp.defence_rating * ha)


def _team_conceded_xg(team: Team, opp: Team, is_home: bool, params: ModelParams) -> float:
    ha = (1.0 / params.home_adv) if is_home else params.home_adv
    return max(0.05, params.league_avg_goals * opp.attack_rating * team.defence_rating * ha)


def project_player(
    player: Player,
    stat: PlayerStat | None,
    team: Team,
    opponent: Team,
    is_home: bool,
    matchday: int,
    params: ModelParams,
    *,
    form=None,
    confirmed: str | None = None,
    start_chance: float | None = None,
) -> Projection:
    """`start_chance` replaces the player's own estimate (see `fit_lineup`)."""
    pos: Position = player.position
    if confirmed == "out" or (player.status_code >= 2 and confirmed != "start"):
        return blank_projection(player, matchday, confirmed)
    # Transferred away / not at this club any more -> not a real option. A
    # confirmed lineup overrides a stale "wrong club" form match.
    if form is not None and not form.team_ok and not confirmed:
        return blank_projection(player, matchday)

    p_start, start_disagree, _start_why = compose_start(player, stat, form, confirmed)
    if start_chance is not None:
        p_start = start_chance
    p_any = p_start + (1.0 - p_start) * comes_on(p_start)
    p60 = p_start * PLAYS_60[pos]
    exp_minutes = p_start * START_MINUTES[pos] + (p_any - p_start) * SUB_MINUTES
    starts = exp_minutes / START_MINUTES[pos]  # minutes counted in full starts

    # points in a full start, part by part
    conceded = _team_conceded_xg(team, opponent, is_home, params)
    against = _counts(conceded, TEAM_GOALS_SHAPE)
    opp_factor = _opponent_factor(opponent, is_home, params)
    base, per_million, per_threat = ATTACK[pos]
    attack = max(0.0, base + per_million * (player.price - 4.0) + per_threat * threat(player, stat))
    attack *= params.league_avg_goals / MEASURED_GOALS
    attack *= 1.0 + OPPONENT_WEIGHT * (opp_factor - 1.0)
    from_goals, from_assists = ATTACK_SPLIT[pos]
    clean, goal, assist = scoring.CLEAN_SHEET_POINTS[pos], scoring.GOAL_POINTS[pos], scoring.ASSIST_POINTS
    per_pair = scoring.GOALS_CONCEDED_PENALTY if pos in ("GK", "DEF") else 0
    award = attack * (1.0 - from_goals - from_assists) / scoring.MOTM_POINTS
    season, full = player.season, START_MINUTES[pos] / 90.0
    recovered = full * _mixed(RECOVERIES[pos], RECOVERIES_WORTH[pos], season.recoveries, season.minutes)

    def in_play(share: float) -> dict[str, Chances]:
        """What a player collects as he goes, for this share of a full start."""
        return {
            "goals": _points(_counts(share * attack * from_goals / goal, PLAYER_GOALS_SHAPE), lambda n: goal * n),
            "assists": _points(_counts(share * attack * from_assists / assist, PLAYER_GOALS_SHAPE), lambda n: assist * n),
            "award": {0: 1.0 - share * award, scoring.MOTM_POINTS: share * award},
            "recoveries": _points(_counts(share * recovered), lambda n: n // scoring.RECOVERIES_PER_POINT),
            "cards": {0: 1.0 - share * MISTAKES[pos], scoring.YELLOW_CARD: share * MISTAKES[pos]},
        }

    whole = in_play(1.0)
    defence = _points(against, lambda n: clean if n == 0 else n // scoring.GOALS_CONCEDED_PER_PENALTY * per_pair)
    saves: Chances = {0: 1.0}
    if pos == "GK":
        saved = _mixed(SAVES_PER_GOAL * conceded, SAVES_WORTH, season.saves, season.minutes)
        saves = _together([_points(_counts(saved), lambda n: n // scoring.SAVES_PER_POINT),
                           {0: 1.0 - PENALTIES_SAVED, scoring.PENALTY_SAVE_POINTS: PENALTIES_SAVED}])
    parts = {name: starts * _mean(chances) for name, chances in whole.items()} | {
        "appearance": p_any * scoring.PTS_PLAYED_UP_TO_60
        + p60 * (scoring.PTS_PLAYED_60_PLUS - scoring.PTS_PLAYED_UP_TO_60),
        "clean_sheet": p60 * against[0] * clean,
        "conceded": p60 * (_mean(defence) - against[0] * clean),
        "saves": p60 * _mean(saves),
    }
    xpts = sum(parts.values())

    # Floor and ceiling: 15% of the outcomes fall below the one, 15% above the other.
    outcomes: Chances = defaultdict(float, {0: 1.0 - p_any})
    short = (starts - p60) / (p_any - p60) if p_any > p60 else 0.0
    for chance, points, scored in (
        (p60, scoring.PTS_PLAYED_60_PLUS, [*whole.values(), defence, saves]),
        (p_any - p60, scoring.PTS_PLAYED_UP_TO_60, in_play(short).values()),
    ):
        for total, p in _together(scored).items():
            outcomes[points + total] += chance * p

    price = player.price if player.price > 0 else 1e9
    xpts_r = round(xpts, 2)
    return Projection(
        player_id=player.uefa_player_id,
        matchday=matchday,
        p_start=p_start,
        exp_minutes=round(exp_minutes, 1),
        xpts=xpts_r,
        xpts_captain=round(2.0 * xpts_r, 2),
        value=round(xpts / price, 4),
        xpts_high=round(max(xpts, _percentile(outcomes, 0.85)), 2),
        xpts_low=round(min(xpts, max(0.0, _percentile(outcomes, 0.15))), 2),
        components={name: round(points, 2) for name, points in parts.items()} | {
            "cs_prob": round(against[0], 3),
            "opp_factor": round(opp_factor, 3),
            "start_disagreement": round(start_disagree, 3),
            # for the reason (start_reasons.py)
            "minutes_share": round(player.minutes_prior, 3),
            "club_matches": float(player.club_matches),
            **({} if player.league_start is None else {"league_start": round(player.league_start, 2)}),
            "confirmed": OFFICIAL.get(confirmed or "", 0.0),
        },
    )


def blank_projection(player: Player, matchday: int, confirmed: str | None = None) -> Projection:
    return Projection(
        player_id=player.uefa_player_id,
        matchday=matchday,
        p_start=0.0,
        exp_minutes=0.0,
        xpts=0.0,
        xpts_captain=0.0,
        value=0.0,
        xpts_high=0.0,
        xpts_low=0.0,
        components={"note": 0.0, "confirmed": OFFICIAL.get(confirmed or "", 0.0)},
    )


def model_version() -> str:
    return MODEL_VERSION


__all__ = ["blank_projection", "model_version", "project_player"]
