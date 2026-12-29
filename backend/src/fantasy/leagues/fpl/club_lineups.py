"""Each club's likely lineup: how it lines up, who starts, and who else might.

The shape comes from FPL's own positions. Counting the defenders, midfielders
and forwards who started is as close as FPL's data gets to a formation: a
wing-back is a defender there, and most wingers are midfielders. The shapes of
the last few gameweeks, newest first, say how likely each is next time.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from fantasy.leagues.fpl.analysis import start_score
from fantasy.leagues.fpl.players import FplPlayer

Shape = tuple[int, int, int]  # defenders, midfielders, forwards

LOOKBACK = 5  # gameweeks a club's shape is judged on
FADE = 0.8  # what a gameweek counts for, next to the one after it
MIN_CHANCE = 0.15  # a less likely shape isn't mentioned
# How often clubs started each shape in gameweeks 1 to 17 of 2026-27, rounded,
# without the rarest. It counts as about one more gameweek, so five alike don't
# read as a certainty.
USUAL: Mapping[Shape, float] = {
    (4, 5, 1): 0.47, (5, 4, 1): 0.28, (3, 6, 1): 0.09, (4, 6, 0): 0.05,
    (4, 4, 2): 0.03, (3, 5, 2): 0.02, (5, 3, 2): 0.02,
}
NOTABLE = 0.1  # start chance from which a player outside the lineup is listed
REGULAR = 2  # or this many starts lately: his absence needs explaining
OTHERS = 6  # how many to list, unless more regulars than that are missing


@dataclass(slots=True)
class Lineup:
    shapes: list[tuple[str, float]]  # likeliest first; the lineup is the first one
    xi: list[FplPlayer]  # goalkeeper, defenders, midfielders, forwards
    others: list[FplPlayer]


def past_shapes(roster: Sequence[FplPlayer]) -> dict[int, Shape]:
    """{gameweek: shape}, where exactly eleven of today's players started. A
    double gameweek, or a starter who has left the league, makes it unreadable."""
    out = {}
    for gw in {gw for p in roster for gw in p.started}:
        n = Counter(p.pos for p in roster if gw in p.started)
        if n["GKP"] == 1 and n.total() == 11:
            out[gw] = (n["DEF"], n["MID"], n["FWD"])
    return out


def chances(past: Mapping[int, Shape]) -> dict[Shape, float]:
    """How likely each shape is next, from the shapes of the last gameweeks."""
    weight: defaultdict[Shape, float] = defaultdict(float, USUAL)
    newest = max(past, default=0)
    for gw, shape in past.items():
        if gw > newest - LOOKBACK:
            weight[shape] += FADE ** (newest - gw)
    total = sum(weight.values())
    return {s: w / total for s, w in sorted(weight.items(), key=lambda x: (-x[1], x[0]))}


def predict(roster: Sequence[FplPlayer]) -> Lineup:
    """The eleven likeliest starters in the club's likeliest shape."""
    line: dict[str, list[FplPlayer]] = {pos: [] for pos in ("GKP", "DEF", "MID", "FWD")}
    for p in sorted(roster, key=lambda p: (-start_score(p), -p.ros)):
        if p.pos in line and (p.p_start > 0 or p.status == "a"):
            line[p.pos].append(p)
    likely = [(s, c) for s, c in chances(past_shapes(roster)).items()
              if all(len(line[pos]) >= n for pos, n in zip(("DEF", "MID", "FWD"), s, strict=True))]
    if not likely or not line["GKP"]:
        return Lineup([], [], sorted(roster, key=lambda p: -start_score(p))[:11])
    d, m, f = likely[0][0]
    xi = [*line["GKP"][:1], *line["DEF"][:d], *line["MID"][:m], *line["FWD"][:f]]
    chosen = {p.ext_id for p in xi}
    rest = sorted((p for p in roster if p.ext_id not in chosen), key=lambda p: (-p.p_start, -p.ros))
    missing = [p for p in rest if len(p.started) >= REGULAR]
    fringe = [p for p in rest if p not in missing and p.p_start >= NOTABLE]
    others = missing + fringe[:max(0, OTHERS - len(missing))]
    return Lineup(
        shapes=[("-".join(map(str, s)), round(c, 2)) for i, (s, c) in enumerate(likely)
                if i == 0 or c >= MIN_CHANCE][:3],
        xi=xi,
        others=sorted(others, key=lambda p: (-p.p_start, -len(p.started), -p.ros)),
    )
