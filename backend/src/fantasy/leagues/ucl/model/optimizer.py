"""Formation-constrained best XI, transfers and squads from scratch.

Inputs are plain dicts/dataclasses of already-projected players, so this is
unit-testable without a DB. See tests/test_optimizer.py.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from fantasy.leagues.ucl import rules
from fantasy.leagues.ucl.model.in_play import EARLY_CAPTAIN, EARLY_START
from fantasy.leagues.ucl.model.swaps import Market, Swaps
from fantasy.leagues.ucl.model.xi import best_xi as eleven
from fantasy.leagues.ucl.rules import (
    SQUAD_QUOTA,
    SQUAD_SIZE,
    UNLIMITED,
    XI_MAX,
    XI_MIN,
    XI_SIZE,
)
from fantasy.leagues.ucl.types import Position

# Score a player for XI selection. Defaults to this-matchday xPts; the transfer
# planner passes `.hx` (the horizon-decayed sum) so a swap is judged over the
# whole planning window, not one matchday multiplied by a constant.
_Score = Callable[["OptPlayer"], float]


def _XPTS(p: OptPlayer) -> float:  # noqa: N802 - used as a default score fn
    return p.xpts


def _HX(p: OptPlayer) -> float:  # noqa: N802
    return p.hx


CLEAR_WIN = 0.6  # points each transfer has to add


@dataclass(slots=True)
class OptPlayer:
    player_id: int
    name: str
    team: str
    club_id: int
    position: Position
    price: float
    xpts: float
    owned: bool = False
    # sum of xpts across the planning horizon (for from-scratch squad building);
    # falls back to xpts when not set.
    horizon_xpts: float | None = None

    @property
    def hx(self) -> float:
        return self.horizon_xpts if self.horizon_xpts is not None else self.xpts


def _as_row(p: OptPlayer, **extra) -> dict:
    row = {
        "playerId": p.player_id,
        "name": p.name,
        "team": p.team,
        "position": p.position,
        "xpts": round(p.xpts, 2),
    }
    row.update(extra)
    return row


def best_xi(
    squad: list[OptPlayer], score: _Score = _XPTS, *, max_per_club: int | None = None,
) -> tuple[list[OptPlayer], list[OptPlayer], str, float]:
    """Pick the 11 starters maximising summed `score` within UEFA formation
    limits. Returns (starters, bench, formation, xi_score). `max_per_club` is
    for picking from everyone: a squad already keeps to it, and needs no solver."""
    if max_per_club is None:
        return eleven(squad, score)
    rows = [([1.0] * len(squad), XI_SIZE, XI_SIZE)]
    rows += [([p.position == pos for p in squad], XI_MIN[pos], XI_MAX[pos]) for pos in XI_MIN]
    rows += [([p.club_id == club for p in squad], 0, max_per_club) for club in {p.club_id for p in squad}]
    starters = _choose(squad, score, rows)
    bench = [p for p in squad if p not in starters]
    counts = {pos: sum(1 for p in starters if p.position == pos) for pos in ("DEF", "MID", "FWD")}
    formation = f"{counts['DEF']}-{counts['MID']}-{counts['FWD']}"
    xi_score = sum(score(p) for p in starters)
    return starters, bench, formation, xi_score


def _choose(
    among: Sequence[OptPlayer], score: _Score, rows: Iterable[tuple[Sequence[float], float, float]],
) -> list[OptPlayer]:
    """The players with the highest total score that keep to every row: (how much
    each player counts, at least, at most). Empty when nobody's choice does."""
    import highspy  # a solver inside this process: Vercel has no other program to run

    if not among:
        return []
    h = highspy.Highs()
    h.silent()
    for p in among:
        h.addVar(0, 1)
        h.changeColCost(h.numVariables - 1, -score(p))  # it minimises
        h.changeColIntegrality(h.numVariables - 1, highspy.HighsVarType.kInteger)
    for counts, low, high in rows:
        used = [i for i, n in enumerate(counts) if n]
        h.addRow(low, high, len(used), used, [float(counts[i]) for i in used])
    h.run()
    if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
        return []
    return [p for p, x in zip(among, h.getSolution().col_value, strict=True) if x > 0.5]


def _bench_sorted(bench: list[OptPlayer]) -> list[OptPlayer]:
    gk = [p for p in bench if p.position == "GK"]
    outfield = sorted((p for p in bench if p.position != "GK"), key=lambda p: -p.xpts)
    return outfield + gk  # outfield subs first, keeper last


def captain_pick(starters: list[OptPlayer], early: Collection[int] = ()) -> tuple[int | None, int | None]:
    ranked = sorted(starters, key=lambda p: -p.xpts - (EARLY_CAPTAIN if p.player_id in early else 0.0))
    cap = ranked[0].player_id if ranked else None
    vice = ranked[1].player_id if len(ranked) > 1 else None
    return cap, vice


def xi_plus_captain(squad: list[OptPlayer]) -> float:
    return _score_squad(squad)


def _score_squad(squad: list[OptPlayer], score: _Score = _XPTS) -> float:
    starters, _, _, xi = best_xi(squad, score)
    cap = max(starters, key=score, default=None)
    return xi + (score(cap) if cap else 0.0)


def transfers_left(squads: Mapping[int, Collection[int]], matchday: int, *, early: Collection[int] = (),
                   told: tuple[int, int, Collection[int]] | None = None) -> tuple[int, bool]:
    """(free transfers still to use for `matchday`, whether that's certain),
    counted from the squad saved for each matchday: a player who wasn't in the
    last one is a transfer. In the league phase one unused transfer carries over.

    `early`: matchdays whose squad was last saved before their deadline. What
    changed after that is taken as done for that matchday, but it's a guess.
    `told`: (matchday, transfers left, squad then), as read off UEFA's app;
    counting goes on from there.
    """
    mine = {md: set(ids) for md, ids in squads.items()}
    sure = True
    for md in sorted((m for m in early if m < matchday and m in mine and m + 1 in mine), reverse=True):
        sure = sure and mine[md] == mine[md + 1]
        mine[md] = mine[md + 1]
    start, left = min(mine, default=matchday), 0
    if told and told[0] <= matchday:
        start, left, sure = told[0], told[1], True
        left = max(0, left - len(mine.get(start, set()) - set(told[2])))
        if start == matchday:
            return left, True
    elif start >= matchday:
        return rules.free_transfers(matchday), matchday in UNLIMITED
    piled = False  # the last matchday's changes were more than it had: a chip, or paid for
    for md in range(start + 1, matchday + 1):
        left = rules.free_transfers(md, unused=left)
        if md in UNLIMITED:
            piled = False
            continue
        if md not in mine or md - 1 not in mine:
            sure = False
            left = left if md == matchday else 0
            continue
        used = len(mine[md] - mine[md - 1])
        if piled and md - 2 in mine:  # after Limitless the squad goes back to the one before
            used = min(used, len(mine[md] - mine[md - 2]))
        piled = used > left
        left = max(0, left - used)
    return left, sure or matchday in UNLIMITED


def plan_transfers(
    squad: list[OptPlayer],
    pool: list[OptPlayer],
    bank: float,
    *,
    matchday: int,
    free_transfers: int = 1,
    horizon: int = 2,
    max_moves: int = 2,
    hit_cost: int = rules.TRANSFER_COST,
) -> list[dict]:
    """The transfers that add the most over the planning horizon, up to
    `max_moves`. They're chosen together, so one can pay for another.

    Value is the change in the best-XI-plus-captain total scored on `.hx` — the
    horizon-decayed sum of each player's per-matchday xPts. So a transfer that
    only helps the next fixture (and has a rough run after) is judged on its real
    multi-matchday worth, not `single_md_gain * horizon`.
    """
    market = Market([*squad, *pool], _HX, per_club=rules.max_per_club(matchday))
    start = market.best(squad, 0, bank=bank)
    if start is None:
        return []
    best, gain = start, 0.0
    for n in range(1, max_moves + 1):
        found = market.best(squad, n, bank=bank)
        if found is None:
            break
        # each one more has to be a clear win, so we don't burn a transfer (or
        # pay for one) chasing a rounding-error upgrade
        net = found.value - start.value - hit_cost * max(0, n - free_transfers)
        if net - gain > CLEAR_WIN * (n - len(best.in_)):
            best, gain = found, net
    return _as_moves(squad, best, bank, free_transfers, hit_cost)


def new_squad(squad: list[OptPlayer], pool: list[OptPlayer], bank: float, *, matchday: int,
              ) -> tuple[list[OptPlayer], list[dict]]:
    """(the best squad your money buys, the transfers to it) for a matchday when
    they're all free. One of yours stays unless another clearly adds more."""
    mine = {p.player_id for p in squad}
    among = [*squad, *(p for p in pool if p.player_id not in mine)]
    budget = round(sum(p.price for p in squad) + bank, 1)
    new = build_squad(among, matchday=matchday, budget=budget, keep=mine)
    ids = {p.player_id for p in new}
    if not ids:
        return squad, []
    swaps = Swaps(0.0, [p for p in squad if p.player_id not in ids], [p for p in new if p.player_id not in mine])
    return new, _as_moves(squad, swaps, bank, len(swaps.in_), 0)


def _as_moves(squad: list[OptPlayer], best: Swaps, bank: float, free_transfers: int, hit_cost: int) -> list[dict]:
    moves = []
    for i, (out, new, added) in enumerate(_in_order(squad, best, bank)):
        hit = 0 if i < free_transfers else hit_cost
        moves.append({
            "out": _as_row(out), "in": _as_row(new), "horizonGain": round(added, 2), "hitCost": hit,
            "netGain": round(added - hit, 2), "frees": round(out.price - new.price, 1),
        })
    return moves


def _in_order(squad: list[OptPlayer], swaps: Swaps, bank: float) -> list[tuple[OptPlayer, OptPlayer, float]]:
    """(out, in, what it adds) one after the other: the ones you can pay for
    first, and of those the one that adds the most."""
    current, out, new = list(squad), list(swaps.out), list(swaps.in_)
    value, steps = _score_squad(current, _HX), []
    while out:
        tries = []
        for o in out:
            for n in new:
                if n.position == o.position:
                    after = [n if p is o else p for p in current]
                    tries.append((n.price <= o.price + bank + 1e-9, _score_squad(after, _HX), o, n, after))
        _, worth, o, n, current = max(tries, key=lambda t: t[:2])
        steps.append((o, n, worth - value))
        value, bank = worth, bank + o.price - n.price
        out.remove(o)
        new.remove(n)
    return steps


def optimise(
    squad: list[OptPlayer],
    pool: list[OptPlayer],
    *,
    matchday: int,
    bank: float = 0.0,
    free_transfers: int = 1,
    horizon: int = 2,
    current_starter_ids: set[int] | None = None,
    current_captain_id: int | None = None,
    early: Collection[int] = (),
    transfers: list[dict] | None = None,
) -> dict:
    """`early`: the players whose match isn't on the matchday's last day.
    `transfers`: if they're chosen already (see `new_squad`)."""
    starters, bench, formation, _ = best_xi(
        squad, lambda p: p.xpts + (EARLY_START if p.player_id in early else 0.0))
    cap, vice = captain_pick(starters, early)
    cap_bonus = next((p.xpts for p in starters if p.player_id == cap), 0.0)
    optimised = sum(p.xpts for p in starters) + cap_bonus
    waiting = [p.name for p in best_xi(squad)[0] if p not in starters]

    # Baseline = the XI the manager currently has picked, if we know it.
    if current_starter_ids:
        cur = [p for p in squad if p.player_id in current_starter_ids]
        cur_cap = next((p.xpts for p in cur if p.player_id == current_captain_id), 0.0)
        if not cur_cap and cur:
            cur_cap = max(p.xpts for p in cur)
        baseline = sum(p.xpts for p in cur) + cur_cap
    else:
        baseline = optimised

    xi_rows = [
        _as_row(p, isCaptain=(p.player_id == cap), isVice=(p.player_id == vice))
        for p in sorted(starters, key=lambda p: ("GK", "DEF", "MID", "FWD").index(p.position))
    ]
    bench_rows = [
        _as_row(p, order=i + 1) for i, p in enumerate(_bench_sorted(bench))
    ]

    if transfers is None:
        transfers = plan_transfers(
            squad, pool, bank=bank, matchday=matchday, free_transfers=free_transfers, horizon=horizon,
            max_moves=min(5, max(2, free_transfers)),
        )

    return {
        "generatedAt": datetime.now(UTC).isoformat(),
        "matchday": matchday,
        "horizon": horizon,
        "formation": formation,
        "baselineXpts": round(baseline, 2),
        "optimisedXpts": round(optimised, 2),
        # with the highest projections in the eleven, and who then isn't on the bench
        "highestXpts": round(_score_squad(squad), 2),
        "waiting": waiting,
        "bestXI": xi_rows,
        "bench": bench_rows,
        "transfers": transfers,
    }


def build_squad(
    pool: list[OptPlayer],
    *,
    matchday: int,
    budget: float | None = None,
    keep: Collection[int] = (),
) -> list[OptPlayer]:
    """Pick the best legal 15 from scratch, maximising summed horizon xPts under
    the rules of `matchday`. `budget`: when yours isn't the standard one. At most
    two players of the *same position* come from one club (3 Barça mids all blank
    on the same bad night), or three in the final, which has only two clubs.
    `keep`: these stay unless someone else is clearly better."""
    budget = rules.budget(matchday) if budget is None else budget
    per_club = rules.max_per_club(matchday)
    per_club_pos = 3 if matchday >= rules.FINAL else 2
    rows = [([1.0] * len(pool), SQUAD_SIZE, SQUAD_SIZE), ([p.price for p in pool], 0, budget)]
    rows += [([p.position == pos for p in pool], n, n) for pos, n in SQUAD_QUOTA.items()]
    for club in {p.club_id for p in pool}:
        rows.append(([p.club_id == club for p in pool], 0, per_club))
        rows += [([p.club_id == club and p.position == pos for p in pool], 0, per_club_pos) for pos in SQUAD_QUOTA]
    return _choose(pool, lambda p: p.hx + CLEAR_WIN * (p.player_id in keep), rows)


def suggest_initial_squad(
    pool: list[OptPlayer], *, matchday: int, horizon: int, budget: float | None = None,
) -> dict:
    """From-scratch recommendation for building your team before the season /
    on a wildcard. XI + captain are picked for the given matchday."""
    budget = rules.budget(matchday) if budget is None else budget
    squad = build_squad(pool, matchday=matchday, budget=budget)
    if len(squad) < SQUAD_SIZE:
        return {}
    starters, _bench, formation, xi_xpts = best_xi(squad)
    cap, vice = captain_pick(starters)
    cap_bonus = next((p.xpts for p in starters if p.player_id == cap), 0.0)
    order = ("GK", "DEF", "MID", "FWD")
    return {
        "generatedAt": datetime.now(UTC).isoformat(),
        "matchday": matchday,
        "horizon": horizon,
        "formation": formation,
        "totalCost": round(sum(p.price for p in squad), 1),
        "budget": budget,
        "xiXpts": round(xi_xpts + cap_bonus, 2),
        "horizonXpts": round(sum(p.hx for p in squad), 1),
        "squad": [
            _as_row(p, price=round(p.price, 1), horizonXpts=round(p.hx, 1),
                    isStarter=(p in starters), isCaptain=(p.player_id == cap),
                    isVice=(p.player_id == vice))
            for p in sorted(squad, key=lambda p: (order.index(p.position), -p.hx))
        ],
    }


__all__ = [
    "OptPlayer", "best_xi", "build_squad", "captain_pick", "new_squad",
    "optimise", "plan_transfers", "suggest_initial_squad", "xi_plus_captain",
]
