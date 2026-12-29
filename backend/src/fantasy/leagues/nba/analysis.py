"""NBA head-to-head points decisions: the daily lineup, a matchup's projection
and win probability, streaming adds, rest-of-season value, trades and the
playoff race.

A day's lineup is a maximum-weight assignment of the players who have a game
that day to the starting slots they're eligible for. A player is worth the
same in whichever slot he fills, so the sets of players that can all be seated
form a transversal matroid and the greedy rule is exact: take players best
first and keep each one an augmenting path can still seat.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from fantasy.leagues.nba.players import OUT_STATUS, NbaPlayer

# pro team id → {day: (opponent id, home)}
Games = Mapping[int, Mapping[int, tuple[int, bool]]]

# One game's fantasy points vary a lot: the standard deviation is about this
# share of a player's average (NBA box scores, points scoring).
GAME_CV = 0.38
# Spread a per-game model can't see over a week: minutes swings, a surprise
# rest day, a blowout. Scales the weekly standard deviation. Set so that win
# chances come true: over matchups 4 to 10 of 2026-27, teams of real players
# given 75%, 85% and 93% won 75%, 84% and 93% of the time.
WEEK_NOISE = 1.5
# Share of his team's games a player who looks healthy goes on to play, in the
# same matchups. Without it every projected score is a tenth too high.
TURNS_OUT = 0.9

# Slots in ESPN's order: specific ones first, so a player goes to his own
# position before a flexible slot and the lineup reads naturally.
SLOT_ORDER = ("PG", "SG", "SF", "PF", "C", "G", "F", "SG/SF", "G/F", "PF/C", "F/C", "UT")
# How fast an injury designation fades over the days ahead: the chance a
# player still misses a game k days out is (1 - play_prob) * RECOVERY ** k.
# Day-to-day knocks clear within days; "out" can mean a week or a month.
RECOVERY = {"DAY_TO_DAY": 0.6, "QUESTIONABLE": 0.6, "PROBABLE": 0.5, "DOUBTFUL": 0.75,
            "OUT": 0.88, "SUSPENSION": 0.9, "INJURY_RESERVE": 0.95}


def slot_list(slots: Mapping[str, int]) -> list[str]:
    """{"UT": 3, "PG": 1} → ["PG", "UT", "UT", "UT"]."""
    rank = {s: i for i, s in enumerate(SLOT_ORDER)}
    out: list[str] = []
    for s in sorted(slots, key=lambda s: (rank.get(s, len(rank)), s)):
        out += [s] * int(slots[s])
    return out


def plays(p: NbaPlayer, day: int, games: Games) -> bool:
    """He has a game that `day`, and is on his fantasy team by then."""
    return day >= p.since and day in games.get(p.pro_team_id, {})


def availability(p: NbaPlayer, ahead: int = 0) -> float:
    """Chance he plays a game `ahead` days from today, given today's tag."""
    miss = 1 - p.play_prob
    if miss <= 0:
        return 1.0
    return 1 - miss * RECOVERY.get(p.injury, 0.8) ** max(0, ahead)


def play_chance(p: NbaPlayer, ahead: int = 0) -> float:
    """`availability` for planning a matchup. Today's tag settles today; on any
    later day a player without one can still sit out."""
    return availability(p, ahead) * (TURNS_OUT if ahead > 0 else 1.0)


def game_value(p: NbaPlayer, ahead: int = 0) -> float:
    """Expected points from one game `ahead` days from today."""
    return p.fppg * availability(p, ahead)


def keep_value(p: NbaPlayer) -> float:
    """What a player is worth when healthy, per game: how drop candidates
    are picked (an injured star is not the one to cut)."""
    return p.fppg * p.durability


def future_value(p: NbaPlayer) -> float:
    """Expected points from one game weeks out: today's injury fades into the
    usual share of games missed."""
    return p.fppg * p.durability


# ---- one day ------------------------------------------------------------------------------


@dataclass(slots=True)
class Seat:
    slot: str
    player: NbaPlayer | None
    value: float = 0.0


def best_lineup(
    players: Sequence[NbaPlayer], value: Callable[[NbaPlayer], float], slots: Sequence[str],
) -> tuple[list[Seat], list[NbaPlayer]]:
    """The highest-value lineup (seats in `slots` order) and the players with
    value who didn't fit — games lost to the bench."""
    cands = sorted((p for p in players if value(p) > 0), key=lambda p: (-value(p), p.ext_id))
    owner: list[int | None] = [None] * len(slots)
    seated: list[NbaPlayer] = []
    elig: list[list[int]] = []
    benched: list[NbaPlayer] = []

    def place(ci: int, seen: set[int]) -> bool:  # Kuhn's augmenting path
        for si in elig[ci]:  # an open slot first, so nobody is shuffled needlessly
            if owner[si] is None:
                owner[si] = ci
                return True
        for si in elig[ci]:
            if si in seen:
                continue
            seen.add(si)
            prev = owner[si]
            if prev is not None and place(prev, seen):
                owner[si] = ci
                return True
        return False  # nothing was changed on the way down

    for p in cands:
        seated.append(p)
        elig.append([i for i, s in enumerate(slots) if s in p.slots])
        if not place(len(seated) - 1, set()):
            seated.pop()
            elig.pop()
            benched.append(p)
    seats = [
        Seat(slot, seated[o], value(seated[o])) if o is not None else Seat(slot, None)
        for slot, o in zip(slots, owner, strict=True)
    ]
    return seats, benched


# ---- a matchup period ---------------------------------------------------------------------


@dataclass(slots=True)
class DayPlan:
    day: int
    seats: list[Seat]
    benched: list[NbaPlayer]  # had a game but no seat
    idle: list[NbaPlayer]  # no game (or on IR)

    @property
    def points(self) -> float:
        return sum(s.value for s in self.seats)

    @property
    def variance(self) -> float:
        return sum((GAME_CV * s.value) ** 2 for s in self.seats)

    @property
    def started(self) -> int:
        return sum(1 for s in self.seats if s.player is not None)

    @property
    def open_slots(self) -> int:
        return sum(1 for s in self.seats if s.player is None)


@dataclass(slots=True)
class WeekPlan:
    days: list[DayPlan]

    @property
    def total(self) -> float:
        return sum(d.points for d in self.days)

    @property
    def variance(self) -> float:
        return sum(d.variance for d in self.days)

    @property
    def games(self) -> int:
        return sum(d.started for d in self.days)

    @property
    def lost(self) -> int:
        return sum(len(d.benched) for d in self.days)

    @property
    def open_slots(self) -> int:
        return sum(d.open_slots for d in self.days)


def _valuer(ahead: int) -> Callable[[NbaPlayer], float]:
    def value(p: NbaPlayer) -> float:
        return p.fppg * play_chance(p, ahead)

    return value


def plan_days(
    roster: Sequence[NbaPlayer], days: Sequence[int], games: Games, slots: Sequence[str],
    today: int | None = None, first_slots: Sequence[str] | None = None,
    first_roster: Sequence[NbaPlayer] | None = None,
) -> WeekPlan:
    """The best lineup for each day. Players on IR can't start; an injury tag
    weighs less the further ahead the day is, and nobody is certain to play. `first_slots` are the slots still
    open on the first day, when some are held by players whose game has begun, and
    `first_roster` the team that day, before moves that count from the next."""
    start = days[0] if today is None and days else (today or 0)
    out = []
    for d in days:
        team = first_roster if d == start and first_roster is not None else roster
        active = [p for p in team if p.slot != "IR" and plays(p, d, games)]
        seats, benched = best_lineup(
            active, _valuer(d - start), first_slots if d == start and first_slots is not None else slots)
        playing = {p.ext_id for p in active}
        out.append(DayPlan(d, seats, benched, [p for p in team if p.ext_id not in playing]))
    return WeekPlan(out)


def win_prob(my_points: float, my_plan: WeekPlan, opp_points: float, opp_plan: WeekPlan) -> int:
    """Chance (0-100) to win the matchup: banked points plus each side's
    projection, with the remaining games' spread on both sides."""
    margin = (my_points + my_plan.total) - (opp_points + opp_plan.total)
    var = (my_plan.variance + opp_plan.variance) * WEEK_NOISE**2
    if var <= 0:
        return 100 if margin > 0 else 0 if margin < 0 else 50
    p = 0.5 * (1 + math.erf(margin / math.sqrt(2 * var)))
    return max(1, min(99, round(100 * p)))


def games_in(p: NbaPlayer, days: Iterable[int], games: Games) -> int:
    team = games.get(p.pro_team_id, {})
    return sum(1 for d in days if d in team)


def ros_value(p: NbaPlayer, days: Sequence[int], games: Games) -> float:
    """Fantasy points still to come over `days` (from today to the end of the
    regular season): per-game rate × each game's chance he plays it — today's
    injury fading, then the usual share of games missed."""
    if not days:
        return 0.0
    team = games.get(p.pro_team_id, {})
    played = sum(availability(p, d - days[0]) for d in days if d in team)
    return p.fppg * p.durability * played


# ---- streaming ----------------------------------------------------------------------------


def pickup_cap(limit: int | None, per_game_day: bool, game_days: int) -> int | None:
    """Pickups allowed in a matchup. ESPN's limit is either per matchup or,
    with its per-scoring-period switch on, per NBA game day in the matchup:
    seven in an ordinary week, more in the long opening one, fewer when the
    schedule thins out (the All-Star break, NBA Cup nights)."""
    if limit is None:
        return None
    return limit * game_days if per_game_day else limit


@dataclass(slots=True)
class Stream:
    add: NbaPlayer
    drop: NbaPlayer
    gain: float  # matchup points gained over the days left
    games: int  # the add's games over those days
    ros_delta: float  # rest-of-season value, add minus drop (negative: a pure stream)


def streams(
    roster: Sequence[NbaPlayer], free_agents: Sequence[NbaPlayer], days: Sequence[int],
    games: Games, slots: Sequence[str], ros: Callable[[NbaPlayer], float],
    limits: Mapping[str, int] | None = None, n_adds: int = 30, n_drops: int = 3,
    first_slots: Sequence[str] | None = None,
) -> list[Stream]:
    """Add/drop pairs that raise this matchup's projection: each free agent with
    games left, swapped for whichever of your least valuable players gains the
    most. Waiver-wire players are left out (claims don't clear in time)."""
    if not days:
        return []
    base = plan_days(roster, days, games, slots, first_slots=first_slots).total
    droppable = [p for p in roster if p.droppable and p.slot != "IR"]
    drops = sorted(droppable, key=lambda p: (keep_value(p), p.ext_id))[:n_drops]
    adds = sorted(
        (p for p in free_agents
         if p.status != "WAIVERS" and p.play_prob > 0 and games_in(p, days, games) > 0),
        key=lambda p: (-p.fppg * games_in(p, days, games), p.ext_id),
    )[:n_adds]
    out = []
    for a in adds:
        best: Stream | None = None
        for d in drops:
            after = [p for p in roster if p.ext_id != d.ext_id] + [a]
            cap = (limits or {}).get(a.pos)
            if cap is not None and sum(1 for p in after if p.pos == a.pos) > cap:
                continue
            gain = plan_days(after, days, games, slots, first_slots=first_slots).total - base
            if best is None or gain > best.gain:
                best = Stream(a, d, gain, games_in(a, days, games), ros(a) - ros(d))
        if best is not None and best.gain >= 1:
            out.append(best)
    out.sort(key=lambda s: (-s.gain, s.add.ext_id))
    return out


# a pickup that adds less isn't worth one of the few you have
MIN_PICKUP_GAIN = 8.0


@dataclass(slots=True)
class Pickup:
    day: int  # he's on your team from this day on
    add: NbaPlayer
    drop: NbaPlayer
    gain: float  # matchup points on top of the pickups chosen before it


def pickup_plan(
    roster: Sequence[NbaPlayer], free_agents: Sequence[NbaPlayer], days: Sequence[int],
    games: Games, slots: Sequence[str], ros: Callable[[NbaPlayer], float], n_moves: int,
    limits: Mapping[str, int] | None = None, first_slots: Sequence[str] | None = None,
    locked: Container[str] = (), n_adds: int = 30, n_drops: int = 5,
) -> tuple[list[Pickup], WeekPlan]:
    """All pickups of a matchup, each on the day it pays most, and the lineups
    they lead to. `streams` tries one swap, made now. Here one spot can go
    through several hands, each player leaving once his games are over. The
    best next pickup joins the plan until `n_moves` are used or it adds too
    little.

    What a pickup costs after this matchup counts against it: the points for
    the rest of the season that the spot's first player has over its last one.
    They count in full down to what free agents always offer, and a tenth
    below that, since you can get those back any day."""
    free = [p for p in free_agents
            if p.status != "WAIVERS" and p.play_prob > 0 and games_in(p, days, games) > 0]
    worth = {p.ext_id: ros(p) for p in (*roster, *free)}
    usual = sorted((worth[p.ext_id] for p in free), reverse=True)[:5]
    level = sum(usual) / len(usual) if usual else 0.0
    spare = {p.ext_id for p in sorted((p for p in roster if p.droppable and p.slot != "IR"),
                                      key=lambda p: (keep_value(p), p.ext_id))[:n_drops]}
    taken: set[str] = set()
    first_in: dict[str, str] = {}  # who had the spot of each player picked up
    kept: dict[tuple[int, frozenset[str]], float] = {}
    out: list[Pickup] = []

    def team_on(d: int, plan: Iterable[Pickup]) -> list[NbaPlayer]:
        team = {p.ext_id: p for p in roster}
        for p in sorted(plan, key=lambda p: p.day):
            if p.day <= d:
                del team[p.drop.ext_id]
                team[p.add.ext_id] = p.add
        return list(team.values())

    def points(d: int, team: Sequence[NbaPlayer]) -> float:
        key = d, frozenset(p.ext_id for p in team if p.slot != "IR" and plays(p, d, games))
        if key not in kept:
            kept[key] = plan_days(team, [d], games, slots, days[0], first_slots).total
        return kept[key]

    def allowed(team: Sequence[NbaPlayer], pos: str) -> bool:
        cap = (limits or {}).get(pos)
        return cap is None or sum(p.pos == pos for p in team) <= cap

    def cost(first: str, last: str) -> float:
        above = max(0.0, worth[first] - max(level, worth[last]))
        return above + 0.1 * max(0.0, min(level, worth[first]) - worth[last])

    def best_pickup() -> tuple[float, Pickup] | None:
        best: tuple[float, Pickup] | None = None
        teams = {d: team_on(d, out) for d in days}
        for day in days:
            for drop in teams[day]:
                if drop.ext_id not in spare or (day == days[0] and drop.ext_id in locked):
                    continue
                # his days, up to a pickup planned for his spot later
                his = [d for d in days if d >= day and drop in teams[d]]
                others = {d: [p for p in teams[d] if p is not drop] for d in his}
                now = sum(points(d, teams[d]) for d in his)
                first = first_in.get(drop.ext_id, drop.ext_id)
                adds = sorted((p for p in free if p.ext_id not in taken and games_in(p, his, games) > 0),
                              key=lambda p: (-p.fppg * games_in(p, his, games), p.ext_id))[:n_adds]
                for a in adds:
                    if not all(allowed([*others[d], a], a.pos) for d in his):
                        continue
                    gain = net = sum(points(d, [*others[d], a]) for d in his) - now
                    if his[-1] == days[-1]:  # he'd be the one to keep the spot
                        net += cost(first, drop.ext_id) - cost(first, a.ext_id)
                    if best is None or net > best[0]:
                        best = net, Pickup(day, a, drop, gain)
        return best

    def move(p: Pickup) -> None:
        """To the day it pays most, now that others share its spot."""
        lo = max((q.day for q in out if q.add is p.drop), default=days[0] - 1)
        hi = min((q.day for q in out if q.drop is p.add), default=days[-1] + 1)
        start = p.day, sum(points(d, team_on(d, out)) for d in days)
        best = start
        for day in days:
            if not lo < day < hi or (day == days[0] and p.drop.ext_id in locked):
                continue
            p.day = day
            teams = [team_on(d, out) for d in days]
            total = sum(points(d, t) for d, t in zip(days, teams, strict=True))
            if total > best[1] + 1e-9 and all(allowed(t, p.add.pos) for t in teams):
                best = day, total
        p.day = best[0]
        p.gain += best[1] - start[1]

    while len(out) < n_moves:
        best = best_pickup()
        if best is None or best[0] < MIN_PICKUP_GAIN:
            break
        new = best[1]
        for p in out:
            if p.drop is new.drop:  # planned for later: by then the new player has the spot
                p.drop = new.add
        out.append(new)
        taken.add(new.add.ext_id)
        spare.add(new.add.ext_id)
        first_in[new.add.ext_id] = first_in.get(new.drop.ext_id, new.drop.ext_id)
        for p in out:
            move(p)
    out.sort(key=lambda p: p.day)
    return out, WeekPlan([plan_days(team_on(d, out), [d], games, slots, days[0], first_slots).days[0] for d in days])


# ---- trades -------------------------------------------------------------------------------


class SeasonLineups:
    """A roster's points over `days` counting only the games its best lineup
    starts each day: a player who'd sit behind better ones adds nothing. A
    player on IR counts for the chance he's back by then. Rosters one trade
    apart share most days, so each day's lineups are kept."""

    def __init__(self, days: Sequence[int], games: Games, slots: Sequence[str]) -> None:
        self.days, self.games, self.slots = days, games, slots
        self._kept: dict[tuple[int, frozenset[str]], float] = {}

    def points(self, roster: Sequence[NbaPlayer]) -> float:
        total = 0.0
        for ahead, d in enumerate(self.days):
            playing = [p for p in roster if plays(p, d, self.games)]
            key = (d, frozenset(p.ext_id for p in playing))
            if key not in self._kept:
                worth = {p.ext_id: p.durability * game_value(p, ahead) for p in playing}
                seats, _ = best_lineup(playing, lambda p, w=worth: w[p.ext_id], self.slots)  # type: ignore[misc]
                self._kept[key] = sum(s.value for s in seats)
            total += self._kept[key]
        return total



@dataclass(slots=True)
class TradeEval:
    my_ros: float  # change in your best lineups' points to the season's end, roster moves included
    my_week: float  # change in this matchup's projection
    their_ros: float  # their change, as they'd see it (their_value)
    my_playoff_games: int  # change in your players' games in the fantasy playoffs
    roster_moves: list[str]
    warnings: list[str]
    verdict: str


# free agents tried for a spot a trade opens, best rest-of-season value first
TRADE_FILLS = 12
# swaps per rival tried in your lineups, best on paper first
TRADE_TRIES = 12


# games into a season after which managers judge a player on it
KNOWN_AFTER = 10


def their_value(p: NbaPlayer, days: Iterable[int], games: Games, asked: bool = False) -> float:
    """How another manager sees a player: his average this season once he's played
    a while, ESPN's preseason projection until then. Few sell a slow starter
    cheaply, so one you ask for (`asked`) counts at his projection if that's
    higher. How often he sits out is left out: it isn't on his page."""
    view = p.fppg_proj or p.fppg
    if p.gp_now >= KNOWN_AFTER:
        view = max(p.fppg_now, p.fppg_proj) if asked else p.fppg_now
    return view * games_in(p, days, games)


def evaluate_trade(
    roster: Sequence[NbaPlayer], give: Sequence[NbaPlayer], get: Sequence[NbaPlayer],
    free_agents: Sequence[NbaPlayer], week_days: Sequence[int], ros_days: Sequence[int],
    playoff_days: Sequence[int], games: Games, slots: Sequence[str],
) -> TradeEval:
    def ros(p: NbaPlayer) -> float:
        return ros_value(p, ros_days, games)

    lineups = SeasonLineups(ros_days, games, slots)
    moves: list[str] = []
    give_ids = {p.ext_id for p in give}
    after = [p for p in roster if p.ext_id not in give_ids] + list(get)
    extra = len(get) - len(give)
    if extra > 0:  # roster's full: cut the weakest players who aren't in the deal
        get_ids = {p.ext_id for p in get}
        for _ in range(extra):
            # whoever your lineups miss least; cutting from IR frees no active spot
            cuts = [p for p in after if p.ext_id not in get_ids and p.droppable and p.slot != "IR"]
            if not cuts:
                break
            cut = min(cuts, key=lambda p: (-lineups.points([q for q in after if q is not p]),
                                           keep_value(p), p.ext_id))
            after = [p for p in after if p is not cut]
            moves.append(f"drop {cut.name} to make room")
    elif extra < 0:  # open spots: fill them from free agency
        pool = sorted((p for p in free_agents if p.play_prob > 0),
                      key=lambda p: (-ros(p), p.ext_id))[:TRADE_FILLS - extra]
        for _ in range(min(-extra, len(pool))):
            fill = max(pool, key=lambda p: (lineups.points([*after, p]), ros(p)))
            pool.remove(fill)
            after.append(fill)
            moves.append(f"add {fill.name} with the open spot")
    gain = lineups.points(after) - lineups.points(roster)

    week = (plan_days(after, week_days, games, slots).total
            - plan_days(roster, week_days, games, slots).total) if week_days else 0.0
    price = sum(their_value(p, ros_days, games, asked=True) for p in get)
    theirs = sum(their_value(p, ros_days, games) for p in give) - price
    po_games = (sum(games_in(p, playoff_days, games) for p in get)
                - sum(games_in(p, playoff_days, games) for p in give))

    warnings = []
    for p in get:
        if p.injury in OUT_STATUS:
            warnings.append(f"{p.name} is {p.injury.replace('_', ' ').lower()}")
        if p.gp_now >= 8 and p.fppg_proj and p.fppg_now > 1.25 * p.fppg_proj:
            warnings.append(f"{p.name} is running {p.fppg_now:.0f} a game against a "
                            f"{p.fppg_proj:.0f} projection — buying near the peak")
    for p in give:
        if p.gp_now >= 8 and p.fppg_proj and p.fppg_now < 0.8 * p.fppg_proj:
            warnings.append(f"{p.name} is below his {p.fppg_proj:.0f} projection — "
                            "selling low")
    weeks_left = max(1.0, len(ros_days) / 7)
    per_week = gain / weeks_left
    if per_week >= 15 and theirs >= -0.04 * max(1.0, price):
        verdict = "Clear win, and it looks fair on paper — propose it."
    elif per_week >= 15:
        verdict = "A win for you, but lopsided on their numbers — expect a counter."
    elif per_week <= -15:
        verdict = "You lose rest-of-season points — pass unless you need this week."
    elif po_games >= 2 and per_week > -5:
        verdict = "About even now, more games when the playoffs come — worth it."
    else:
        verdict = "Roughly even."
    return TradeEval(my_ros=gain, my_week=week, their_ros=theirs, my_playoff_games=po_games,
                     roster_moves=moves, warnings=warnings, verdict=verdict)


@dataclass(slots=True)
class TradeIdea:
    rival_id: int
    give: NbaPlayer
    get: NbaPlayer
    my_gain: float
    their_gain: float


def trade_ideas(
    mine: Sequence[NbaPlayer], rivals: Mapping[int, Sequence[NbaPlayer]], ros_days: Sequence[int],
    games: Games, slots: Sequence[str], per_rival: int = 2, limit: int = 8,
) -> list[TradeIdea]:
    """One-for-one swaps that add points to your lineups for the rest of the
    season (not just to your roster: see SeasonLineups) while looking
    even (or better) for them on the averages they see (their_value). Your two
    best players stay off the table."""
    def ros(p: NbaPlayer) -> float:
        return ros_value(p, ros_days, games)

    core = {p.ext_id for p in sorted(mine, key=lambda p: -ros(p))[:2]}
    offer = [p for p in mine if p.ext_id not in core and p.injury not in OUT_STATUS]
    lineups = SeasonLineups(ros_days, games, slots)
    now = lineups.points(mine)
    out = []
    for rid, theirs in rivals.items():
        swaps = []
        for g in offer:
            for t in theirs:
                if t.injury in OUT_STATUS:
                    continue
                price = their_value(t, ros_days, games, asked=True)
                their_gain = their_value(g, ros_days, games) - price
                if their_gain >= -0.02 * price:
                    swaps.append((ros(t) - ros(g), their_gain, g, t))
        swaps.sort(key=lambda x: (-x[0], x[3].ext_id, x[2].ext_id))
        ideas = []
        for _, their_gain, g, t in swaps[:TRADE_TRIES]:
            mine_gain = lineups.points([p for p in mine if p.ext_id != g.ext_id] + [t]) - now
            if mine_gain >= max(40.0, 0.04 * ros(g)):
                ideas.append(TradeIdea(rid, g, t, mine_gain, their_gain))
        ideas.sort(key=lambda i: (-i.my_gain, i.get.ext_id))
        out += ideas[:per_rival]
    out.sort(key=lambda i: (-i.my_gain, i.rival_id, i.get.ext_id))
    return out[:limit]


# ---- the playoff race ---------------------------------------------------------------------


def team_period(roster: Sequence[NbaPlayer], days: Iterable[int], games: Games,
                capacity: int) -> tuple[float, float]:
    """(mean, variance) of a team's points over a future period. Each day takes
    the best `capacity` players with a game — slot eligibility rarely binds
    over a full roster, and this keeps the season simulation fast."""
    mean = var = 0.0
    for d in days:
        vals = sorted((future_value(p) for p in roster if p.slot != "IR" and plays(p, d, games)),
                      reverse=True)[:capacity]
        mean += sum(vals)
        var += sum((GAME_CV * v) ** 2 for v in vals)
    return mean, var * WEEK_NOISE**2


@dataclass(slots=True)
class Standing:
    team_id: int
    wins: int
    losses: int
    ties: int
    points_for: float


@dataclass(slots=True)
class Odds:
    team_id: int
    playoff_pct: float
    top_seed_pct: float
    proj_wins: float
    proj_pf: float


def sim_playoffs(
    standings: Sequence[Standing],
    remaining: Sequence[tuple[int, int, int]],  # (period, home, away)
    period_mean: Mapping[tuple[int, int], tuple[float, float]],  # (team, period) → (mean, var)
    playoff_teams: int, strength_sd: float = 0.0, sims: int = 4000, seed: int = 20261020,
) -> list[Odds]:
    """Monte Carlo over the regular season left: each matchup is two normal
    draws, scaled by a per-season shock to each team's strength (`strength_sd`:
    injuries, trades and projections being wrong — a projection is not a
    certainty); seeding is wins, then points for."""
    ids = [s.team_id for s in standings]
    idx = {t: i for i, t in enumerate(ids)}
    rng = np.random.default_rng(seed)
    shock = (rng.normal(1.0, strength_sd, (sims, len(ids))) if strength_sd > 0
             else np.ones((sims, len(ids))))
    wins = np.tile(np.array([s.wins + 0.5 * s.ties for s in standings], dtype=float), (sims, 1))
    pf = np.tile(np.array([s.points_for for s in standings], dtype=float), (sims, 1))
    for period, h, a in remaining:
        if h not in idx or a not in idx:
            continue
        mh, vh = period_mean.get((h, period), (0.0, 0.0))
        ma, va = period_mean.get((a, period), (0.0, 0.0))
        sh = (rng.normal(mh, math.sqrt(vh), sims) if vh > 0 else np.full(sims, mh)) * shock[:, idx[h]]
        sa = (rng.normal(ma, math.sqrt(va), sims) if va > 0 else np.full(sims, ma)) * shock[:, idx[a]]
        wins[:, idx[h]] += sh > sa
        wins[:, idx[a]] += sa > sh
        pf[:, idx[h]] += sh
        pf[:, idx[a]] += sa
    # rank by wins, then points for (pf is far below 1e6 a season)
    order = np.argsort(-(wins * 1e6 + pf), axis=1)
    rank = np.empty_like(order)
    rows = np.arange(sims)[:, None]
    rank[rows, order] = np.arange(len(ids))[None, :]
    return [
        Odds(team_id=t, playoff_pct=round(100 * float(np.mean(rank[:, i] < playoff_teams)), 1),
             top_seed_pct=round(100 * float(np.mean(rank[:, i] == 0)), 1),
             proj_wins=round(float(np.mean(wins[:, i])), 1),
             proj_pf=round(float(np.mean(pf[:, i])), 0))
        for t, i in idx.items()
    ]
