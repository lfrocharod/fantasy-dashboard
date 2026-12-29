"""Where each player of a likely lineup stands: left, centre or right, and
holding midfielders behind attacking ones.

FPL only says goalkeeper, defender, midfielder or forward. The position a player
really plays comes from the Reep register, a public domain list of footballers
(`data/positions.json`, by FPL's player code; "added" are players it lacks). It is
from June 2026, so somebody new to it stands where FPL's position leaves a gap.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from itertools import permutations

from fantasy.leagues.fpl.players import FplPlayer

SIDE = {"LB": -1, "LM": -1, "LW": -1, "RB": 1, "RM": 1, "RW": 1}
CENTRAL = {"CB", "DM", "AM", "SS", "CF"}  # keep to the middle more than a CM
WINGERS = {"LW", "RW"}
WIDE = {"LB", "LM", "RB", "RM"}  # level with the holding midfielders, by the line
# where a row's players stand, from -1 (left) to 1 (right)
SPREAD: dict[int, tuple[float, ...]] = {
    1: (0,), 2: (-0.4, 0.4), 3: (-0.9, 0, 0.9), 4: (-1, -0.35, 0.35, 1), 5: (-1, -0.5, 0, 0.5, 1),
}
ACROSS = 5  # in one row, which fits a phone
CENTRE = 3  # central players in a row of midfielders
ENOUGH = 6  # known positions among the ten outfield players


@cache
def positions() -> dict[int, str]:
    """{FPL player code: LB, CB, RB, DM, ...}. Only a drawing needs it, so a build
    without the file still syncs."""
    try:
        doc = json.loads(files("fantasy.leagues.fpl").joinpath("data/positions.json").read_text("utf-8"))
    except FileNotFoundError:
        return {}
    return {code: role for part in ("register", "added") for role, codes in doc[part].items() for code in codes}


@dataclass(slots=True)
class Pitch:
    rows: list[list[tuple[FplPlayer, float]]] = field(default_factory=list)  # attack first
    formation: str = ""  # "4-2-3-1"; empty when too few positions are known


def arrange(xi: Sequence[FplPlayer]) -> Pitch:
    line = {pos: [p for p in xi if p.pos == pos] for pos in ("GKP", "DEF", "MID", "FWD")}
    if sum(bool(p.role) for p in xi if p.pos != "GKP") < ENOUGH:
        rows = [half for pos in ("FWD", "MID", "DEF", "GKP") for half in _halves(line[pos])]
        return Pitch([_spread(r) for r in rows if r])

    back = line["DEF"]
    front, attack, deep, unknown = [], [], [], []
    for p in line["MID"] + line["FWD"]:
        if p.role == "CF" or (p.pos == "FWD" and p.role not in WINGERS | {"AM"}):
            front.append(p)
        elif p.role in WINGERS | {"AM", "SS"}:
            attack.append(p)
        elif p.role:
            deep.append(p)
        else:
            unknown.append(p)
    for p in unknown:
        (deep if len(deep) < 2 else attack).append(p)
    while len(back) > ACROSS:  # FPL can call a winger a defender
        _move(back, deep, "LW", "RW", "AM", "CM", "DM", "LM", "RM", "", "LB", "RB")
    while len(back) < 3 and (more := [p for p in deep if p.role in ("CB", "LB", "RB")]):
        deep.remove(more[0])  # or a defender a midfielder
        back.append(more[0])
    # a row holds so many; then the midfielder who plays furthest forward steps up
    while len([p for p in deep if p.role not in WIDE]) > CENTRE or len(deep) > ACROSS:
        _move(deep, attack, "CM", "", "DM")
    # and somebody has to sit in front of the defence
    while len(deep) < 2 and len([p for p in attack if p.role not in WINGERS]) > 1:
        _move(attack, deep, "", "CM", "AM", "SS")
    while len(attack) > 4 and len(deep) < ACROSS:
        _move(attack, deep, "", "CM", "AM", "SS", "LW", "RW")
    if not front:  # a winger or a number ten who FPL calls a forward leads the line
        front = [p for p in attack if p.pos == "FWD"][:2]
        attack = [p for p in attack if p not in front]
    # wingers either side of one striker are a front three
    if attack and len(front) == 1 and len(attack) <= 2 and all(p.role in WINGERS for p in attack):
        front, attack = [*attack, *front], []
    rows = [r for r in (front, attack, deep, back) if r]
    return Pitch([_spread(r) for r in (*rows, line["GKP"]) if r], "-".join(str(len(r)) for r in reversed(rows)))


def _move(out: list[FplPlayer], into: list[FplPlayer], *order: str) -> None:
    """The first in `order`, and of those the least likely starter."""
    def rank(p: FplPlayer) -> int:
        return order.index(p.role) if p.role in order else len(order)
    p = min(reversed(out), key=rank)
    out.remove(p)
    into.append(p)


def _halves(ps: list[FplPlayer]) -> list[list[FplPlayer]]:
    if len(ps) <= ACROSS:
        return [ps]
    back = (len(ps) + 1) // 2
    return [ps[back:], ps[:back]]


def _off(role: str) -> Callable[[float], float]:
    """How wrong each place in a row is for a position."""
    side = SIDE.get(role)
    if side is not None:  # out wide, on his own side if he can
        return lambda x: 2 * (1 - abs(x)) + (0.8 if x * side < 0 else 0)
    if role in CENTRAL:
        return lambda x: 2 * abs(x)
    return lambda x: 1.5 * abs(x) if role else 0.0


def _spread(row: list[FplPlayer]) -> list[tuple[FplPlayer, float]]:
    """The row from left to right, everybody as near his position as it allows."""
    xs = SPREAD[len(row)]
    if len(row) == 2 and all(p.role in SIDE for p in row):
        xs = (-0.9, 0.9)
    off = [[_off(p.role)(x) for x in xs] for p in row]
    best = min(permutations(range(len(row))), key=lambda o: round(sum(off[i][at] for at, i in enumerate(o)), 6))
    return [(row[i], xs[at]) for at, i in enumerate(best)]
