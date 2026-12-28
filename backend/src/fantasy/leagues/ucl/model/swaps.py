"""The best transfers for a squad: the ones your money and the club limit allow,
judged by the best eleven and captain they leave you with.

In each position it lists every way to sell some players and buy as many others:
what that costs, and what the best starters there are then worth. Only what
nothing cheaper beats is kept, and adding up the four positions gives the answer
in a few hundredths of a second, without the solver an integer programme needs.
"""

from __future__ import annotations

import heapq
from bisect import insort
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Sequence
from functools import cache
from itertools import combinations, count
from math import comb
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

from fantasy.leagues.ucl.model.xi import FORMATIONS
from fantasy.leagues.ucl.rules import SQUAD_QUOTA, XI_MAX, XI_MIN
from fantasy.leagues.ucl.types import Position

if TYPE_CHECKING:
    from fantasy.leagues.ucl.model.optimizer import OptPlayer

SPARE = 2  # better and no dearer players a candidate may have, beyond the number bought
KEEPER_AND_DEFENDERS = {(1, d) for d, _, _ in FORMATIONS}
MIDFIELD_AND_ATTACK = {(m, f) for _, m, f in FORMATIONS}


class Swaps(NamedTuple):
    value: float  # the best eleven and its captain afterwards
    out: list[OptPlayer]
    in_: list[OptPlayer]


class Market:
    """Everyone's points, to look for the best transfers of one squad or several."""

    def __init__(self, players: Iterable[OptPlayer], score: Callable[[OptPlayer], float], *, per_club: int,
                 in_one: int = 3) -> None:
        """`in_one`: transfers in one position at most. Two are five times as fast as three."""
        self.score, self.per_club, self.in_one = score, per_club, in_one
        self.players: dict[Position, list[OptPlayer]] = {pos: [] for pos in SQUAD_QUOTA}
        for p in sorted(players, key=lambda p: -score(p)):
            self.players[p.position].append(p)
        self.known: dict[tuple[Position, frozenset[int]], _Choices] = {}
        self.halves: dict[tuple[_Choices, _Choices], dict[tuple[int, int, int, int], _Way]] = {}

    def best(self, squad: Sequence[OptPlayer], n: int, *, bank: float) -> Swaps | None:
        """Exactly `n` transfers, or None if they can't be made. The club limit is
        checked on the answer. When that breaks it there are two ways on: leave
        out one of the new players from that club, or sell one of yours from it."""
        heap: list[tuple[float, int, Swaps, tuple[_Choices, ...]]] = []
        tick = count()

        def look(choices: tuple[_Choices, ...]) -> None:
            if found := self._any(choices, n, round(bank * 10)):
                heapq.heappush(heap, (-found.value, next(tick), found, choices))

        look(tuple(self._choices(pos, [p for p in squad if p.position == pos]) for pos in SQUAD_QUOTA))
        while heap:
            _, _, found, choices = heapq.heappop(heap)
            clubs = Counter(p.club_id for p in squad)
            clubs.subtract(p.club_id for p in found.out)
            clubs.update(p.club_id for p in found.in_)
            full = next((p.club_id for p in found.in_ if clubs[p.club_id] > self.per_club), None)
            if full is None:
                return found
            for i, pos in enumerate(SQUAD_QUOTA):
                for p in (*found.in_, *choices[i].mine):
                    if p.club_id == full and p.position == pos and p not in found.out:
                        look((*choices[:i], choices[i].without(p), *choices[i + 1:]))
        return None

    def _choices(self, pos: Position, mine: list[OptPlayer]) -> _Choices:
        ids = frozenset(p.player_id for p in mine)
        if (pos, ids) not in self.known:
            others = [p for p in self.players[pos] if p.player_id not in ids]
            self.known[pos, ids] = _Choices(mine, others, self.score, self.in_one, (XI_MIN[pos], XI_MAX[pos]))
        return self.known[pos, ids]

    def _any(self, choices: tuple[_Choices, ...], n: int, bank: int) -> Swaps | None:
        """Exactly `n` transfers, whatever the clubs."""
        gk, de, mi, fw = choices
        back, front = self._both(gk, de, KEEPER_AND_DEFENDERS), self._both(mi, fw, MIDFIELD_AND_ATTACK)
        best, found = -np.inf, None
        for d, m, f in FORMATIONS:
            for a in range(n + 1):
                for captain in (0, 1):
                    x, y = back.get((a, 1, d, captain)), front.get((n - a, m, f, 1 - captain))
                    if x is None or y is None:
                        continue
                    j = np.searchsorted(y.cost, bank - x.cost, side="right") - 1
                    total = np.where(j >= 0, x.points + y.points[j], -np.inf)
                    i = int(np.argmax(total))
                    if total[i] > best:
                        best = float(total[i])
                        found = ((gk, de, a, 1, d, captain, x.cost[i], x.points[i]),
                                 (mi, fw, n - a, m, f, 1 - captain, y.cost[j[i]], y.points[j[i]]))
        if found is None:
            return None
        (out1, in1), (out2, in2) = (_undo(*half) for half in found)
        return Swaps(best, out1 + out2, in1 + in2)

    def _both(self, one: _Choices, two: _Choices, starters: Collection[tuple[int, int]],
              ) -> dict[tuple[int, int, int, int], _Way]:
        """Two positions together: (transfers, starters in each, captain among them?)."""
        if (one, two) not in self.halves:
            sums: dict[tuple[int, int, int, int], list[_Way]] = {}
            for (n1, k1, c1), x in one.ways.items():
                for (n2, k2, c2), y in two.ways.items():
                    if c1 + c2 <= 1 and (k1, k2) in starters:
                        sums.setdefault((n1 + n2, k1, k2, c1 + c2), []).append(_add(x, y))
            self.halves[one, two] = {
                key: _best(np.concatenate([w.cost for w in ways]), np.concatenate([w.points for w in ways]))
                for key, ways in sums.items()}
        return self.halves[one, two]


class _Way(NamedTuple):
    """What nothing cheaper beats: cost in €0.1m, rising, and the points for it."""

    cost: np.ndarray
    points: np.ndarray


class _Rows(NamedTuple):
    """Every way to make some transfers in one position: the first group that
    stays with every purchase, then the second one, and so on."""

    stay: np.ndarray
    buys: np.ndarray
    cost: np.ndarray
    starters: np.ndarray  # what the best 1, 2, … players are worth together
    best: np.ndarray  # the best one alone: he'd be captain


class _Choices:
    """What transfers in one position of a squad can do."""

    def __init__(self, mine: list[OptPlayer], others: list[OptPlayer], score: Callable[[OptPlayer], float],
                 in_one: int, starters: tuple[int, int], stay_out: frozenset[int] = frozenset(),
                 must_go: frozenset[int] = frozenset()) -> None:
        self.mine, self.others, self.score, self.in_one, self.starters = mine, others, score, in_one, starters
        self.stay_out, self.must_go = stay_out, must_go
        self.rows: dict[int, _Rows] = {}
        self.ways: dict[tuple[int, int, int], _Way] = {}  # (transfers, starters, captain here?)
        stays = [i for i, p in enumerate(mine) if p.player_id not in must_go]
        have, new = np.array([score(p) for p in mine]), np.array([score(p) for p in others])
        worth, price = _tenths(mine), _tenths(others)
        for n in range(len(mine) - len(stays), min(in_one, len(mine)) + 1):
            buys = np.array(self._candidates(n), dtype=int)
            if len(buys) < n:
                continue
            buys = buys[_choose(len(buys), n)]
            stay = np.array(stays, dtype=int)[_choose(len(stays), len(mine) - n)]
            points = np.concatenate(
                [np.repeat(have[stay], len(buys), axis=0), np.tile(new[buys], (len(stay), 1))], axis=1)
            points = -np.sort(-points, axis=1)
            cost = price[buys].sum(axis=1)[None, :] - (worth.sum() - worth[stay].sum(axis=1))[:, None]
            r = self.rows[n] = _Rows(stay, buys, cost.ravel(), np.cumsum(points, axis=1), points[:, 0])
            for k in range(starters[0], min(starters[1], len(mine)) + 1):
                self.ways[n, k, 0] = _best(r.cost, r.starters[:, k - 1])
                self.ways[n, k, 1] = _best(r.cost, r.starters[:, k - 1] + r.best)

    def _candidates(self, n: int) -> list[int]:
        """Who's worth buying when `n` are bought: not someone with enough others
        who are at least as good and no dearer. `others` are sorted, best first."""
        kept: list[int] = []
        cheapest: list[float] = []  # of those kept so far
        for i, p in enumerate(self.others if n else ()):
            if p.player_id in self.stay_out or (len(cheapest) == n + SPARE and cheapest[-1] <= p.price):
                continue
            kept.append(i)
            insort(cheapest, p.price)
            del cheapest[n + SPARE:]
        return kept

    def without(self, p: OptPlayer) -> _Choices:
        """The same without him: not bought if he's someone else's, sold if he's yours."""
        him, mine = frozenset({p.player_id}), p in self.mine
        return _Choices(self.mine, self.others, self.score, self.in_one, self.starters,
                        self.stay_out if mine else self.stay_out | him, self.must_go | him if mine else self.must_go)

    def look_up(self, n: int, k: int, captain: int, cost: int, points: float) -> tuple[list[OptPlayer], list[OptPlayer]]:
        r = self.rows[n]
        total = r.starters[:, k - 1] + (r.best if captain else 0.0)
        stay, buy = divmod(int(np.flatnonzero((r.cost == cost) & (total == points))[0]), len(r.buys))
        return [p for i, p in enumerate(self.mine) if i not in r.stay[stay]], [self.others[i] for i in r.buys[buy]]


@cache
def _choose(n: int, k: int) -> np.ndarray:
    """Every way to take k of n, one row each."""
    return np.array(list(combinations(range(n), k)), dtype=int).reshape(comb(n, k), k)


def _tenths(players: Sequence[OptPlayer]) -> np.ndarray:
    return np.array([round(p.price * 10) for p in players], dtype=int)


def _add(x: _Way, y: _Way) -> _Way:
    return _Way((x.cost[:, None] + y.cost[None, :]).ravel(), (x.points[:, None] + y.points[None, :]).ravel())


def _best(cost: np.ndarray, points: np.ndarray) -> _Way:
    """The most points for each amount of money, where more money helps."""
    low = int(cost.min())
    most = np.full(int(cost.max()) - low + 1, -np.inf)
    np.maximum.at(most, cost - low, points)
    before = np.concatenate([[-np.inf], np.maximum.accumulate(most)[:-1]])
    better = np.flatnonzero(most > before)
    return _Way(better + low, most[better])


def _undo(one: _Choices, two: _Choices, n: int, k1: int, k2: int, captain: int, cost: int, points: float,
          ) -> tuple[list[OptPlayer], list[OptPlayer]]:
    """The transfers behind a sum that `_both` found: (out, in)."""
    for n1 in range(n + 1):
        for c1 in range(captain + 1):
            x, y = one.ways.get((n1, k1, c1)), two.ways.get((n - n1, k2, captain - c1))
            if x is None or y is None:
                continue
            both = _add(x, y)
            hit = np.flatnonzero((both.cost == cost) & (both.points == points))
            if hit.size:
                i, j = divmod(int(hit[0]), len(y.cost))
                out1, in1 = one.look_up(n1, k1, c1, int(x.cost[i]), float(x.points[i]))
                out2, in2 = two.look_up(n - n1, k2, captain - c1, int(y.cost[j]), float(y.points[j]))
                return out1 + out2, in1 + in2
    raise AssertionError("a sum without its parts")
