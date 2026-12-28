"""The lineup to set, with FPL's automatic substitutions counted.

A starter who doesn't play at all is replaced by the first player on your bench
who did, as long as the lineup stays legal. So the best eleven isn't always the
one with the most projected points: with a safe player first on the bench, a
doubtful starter can be worth more than the safe one. What decides is what each
of them scores *if he plays*. A few minutes as a substitute count as playing and
block the swap, so the chance of that is in here too.

`analysis.best_xi` ignores the bench and is far faster. It values squads by the
hundred, for claims, trades and rivals.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from itertools import combinations, permutations, product

import numpy as np
from numpy.typing import NDArray

from fantasy.leagues.fpl.analysis import XI_MAX, XI_MIN, best_xi
from fantasy.leagues.fpl.players import FplPlayer

OUTFIELD = ("DEF", "MID", "FWD")
# How often someone who doesn't start still comes on: Premier League 2022/23 to
# December 2026, players who had started one to four of their last five matches.
COMES_ON = {"GKP": 0.02, "DEF": 0.25, "MID": 0.47, "FWD": 0.54}

Shape = tuple[int, int, int]  # defenders, midfielders, forwards


@dataclass(frozen=True, slots=True)
class Man:
    """What the sums need to know. With points that are in and a chance of 0 or
    1, `expected` gives what a lineup really scored."""

    id: str
    pos: str
    points: float  # projected, the chance that he doesn't play included
    plays: float  # chance of at least a minute


@dataclass(slots=True)
class Cover:
    """A starter who's less safe than the man who'd come on for him, and worth
    more if he plays."""

    starter: FplPlayer
    sub: FplPlayer
    starter_points: float  # if he plays
    sub_points: float


@dataclass(slots=True)
class Lineup:
    xi: list[FplPlayer]
    bench: list[FplPlayer]  # in the order to put them in, the spare keeper last
    formation: str
    points: float  # projected, automatic substitutions included
    covers: list[Cover]


def plays(p: FplPlayer) -> float:
    """The chance that he gets at least a minute next gameweek."""
    matches = p.gws[0].opp.count(" + ") + 1 if p.gws and p.gws[0].opp else 0 if p.gws else 1
    fit = max(p.fit_start, p.p_start)
    there = p.p_start / fit if fit else float(not p.unavailable)
    return there * (1 - ((1 - fit) * (1 - COMES_ON.get(p.pos, 0.0))) ** matches)


def expected(xi: Sequence[Man], bench: Sequence[Man]) -> float:
    """What a lineup makes on average, whoever has to come on included."""
    (keeper, field), (spare, subs) = _split(xi), _split(bench)
    shape = _shape(field)
    missing = _ways([_absent([m.plays for m in field if m.pos == pos]) for pos in OUTFIELD])
    total = sum(m.points for m in (*keeper, *field)) + _from_bench(shape, missing, subs)
    if keeper and spare:
        total += (1 - keeper[0].plays) * spare[0].points
    return total


def best_lineup(squad: Sequence[FplPlayer]) -> Lineup:
    """The eleven and the bench order that make the most next gameweek. If two come
    within a hundredth of a point, the one with more projected points on the field."""
    points = {p.ext_id: p.gws[0].xpts if p.gws else p.proj for p in squad}
    plain = best_xi(squad, lambda p: points[p.ext_id])
    men = {p.ext_id: Man(p.ext_id, p.pos, points[p.ext_id], plays(p)) for p in squad}
    first = {p.ext_id for p in plain.xi}
    keepers = max(permutations(m for m in men.values() if m.pos == "GKP"), default=(),
                  key=lambda g: (round(expected(g[:1], g[1:]), 2), sum(m.points for m in g[:1])))
    options = [
        (-round(total, 2), len({m.id for m in field} - first), round(sum(m.points for m in subs), 2),
         [-m.points for m in subs], total, field, subs)
        for total, field, subs in _options([m for m in men.values() if m.pos != "GKP"])
    ] if len(squad) <= 15 else []
    by_id = {p.ext_id: p for p in squad}
    if not options or not keepers:  # not a squad you could field
        return Lineup(plain.xi, plain.bench, plain.formation, sum(points[p.ext_id] for p in plain.xi), [])
    *_, total, field, subs = min(options, key=lambda o: o[:4])
    xi, bench = [*keepers[:1], *field], [*subs, *keepers[1:]]
    return Lineup(
        xi=[by_id[m.id] for m in xi], bench=[by_id[m.id] for m in bench],
        formation="-".join(map(str, _shape(field))),
        points=total + expected(keepers[:1], keepers[1:]),
        covers=[Cover(by_id[m.id], by_id[sub.id], m.points / m.plays, sub.points / sub.plays)
                for m in xi if m.id not in first and m.plays
                for sub in [_stand_in(m, field, bench)] if sub and sub.plays and sub.points > m.points])


def _options(squad: Sequence[Man]) -> list[tuple[float, list[Man], list[Man]]]:
    """Every legal ten outfielders with every bench order, and what they make."""
    lines = []
    for pos in OUTFIELD:
        men = [m for m in squad if m.pos == pos]
        lines.append([(c, _absent([m.plays for m in c]))
                      for n in range(XI_MIN[pos], min(XI_MAX[pos], len(men)) + 1) for c in combinations(men, n)])
    out = []
    for line in product(*lines):
        field = [m for men, _ in line for m in men]
        if len(field) != 10:
            continue
        missing, starters = _ways([absent for _, absent in line]), sum(m.points for m in field)
        for subs in permutations(m for m in squad if m not in field):
            out.append((starters + _from_bench(_shape(field), missing, subs), field, list(subs)))
    return out


def _split(men: Sequence[Man]) -> tuple[list[Man], list[Man]]:
    return [m for m in men if m.pos == "GKP"], [m for m in men if m.pos != "GKP"]


def _shape(field: Sequence[Man]) -> Shape:
    d, m, f = (sum(x.pos == pos for x in field) for pos in OUTFIELD)
    return d, m, f


def _legal(shape: Sequence[int]) -> bool:
    return all(XI_MIN[pos] <= n <= XI_MAX[pos] for pos, n in zip(OUTFIELD, shape, strict=True))


def _stand_in(out: Man, field: Sequence[Man], bench: Sequence[Man]) -> Man | None:
    """Who comes on if he alone doesn't play."""
    for sub in bench:
        if "GKP" in (out.pos, sub.pos):
            if out.pos == sub.pos:
                return sub
        elif _legal(_shape([*(m for m in field if m is not out), sub])):
            return sub
    return None


def _absent(chances: Sequence[float]) -> NDArray[np.float64]:
    """How likely it is that none, one, two, … of them don't play."""
    out = np.ones(1)
    for p in chances:
        out = np.convolve(out, [p, 1 - p])
    return out


def _ways(lines: Sequence[NDArray[np.float64]]) -> NDArray[np.float64]:
    """The same for the three lines together, flattened."""
    d, m, f = lines
    return np.einsum("d,m,f->dmf", d, m, f).ravel()


def _from_bench(shape: Shape, missing: NDArray[np.float64], subs: Sequence[Man]) -> float:
    """What the bench adds on average."""
    chance = np.ones(1)
    for m in subs:
        chance = np.outer(chance, [1 - m.plays, m.plays]).ravel()
    comes_on = chance @ (missing @ _table(shape, tuple(OUTFIELD.index(m.pos) for m in subs)))
    return float(sum(c / m.plays * m.points for c, m in zip(comes_on, subs, strict=True) if m.plays))


@cache
def _table(shape: Shape, subs: tuple[int, ...]) -> NDArray[np.float64]:
    """[who on the bench plays][how many starters are missing, per line][place on
    the bench]: 1 if he comes on. `subs` are the lines of the men on the bench."""
    bench = list(product((0, 1), repeat=len(subs)))
    missing = list(product(*(range(n + 1) for n in shape)))
    return np.array([[_come_on(shape, out, subs, on) for out in missing] for on in bench],
                    dtype=np.float64).reshape(len(bench), len(missing), len(subs))


def _come_on(shape: Shape, missing: Sequence[int], subs: Sequence[int], on: Sequence[int]) -> list[int]:
    """FPL goes through the missing starters from the back, and for each takes the
    first on the bench who has played and keeps the lineup legal."""
    now, used = list(shape), [0] * len(subs)
    for line, n in enumerate(missing):
        for _ in range(n):
            for i, sub in enumerate(subs):
                after = [x - (k == line) + (k == sub) for k, x in enumerate(now)]
                if on[i] and not used[i] and _legal(after):
                    now, used[i] = after, 1
                    break
    return used
