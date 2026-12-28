"""The best eleven of a squad, without a solver.

Once the formation is fixed, the best eleven are the best of each position, and
there are only a handful of formations. The optimizer asks this hundreds of times
a run, which as an integer programme starts a program each time.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fantasy.leagues.ucl.model.optimizer import OptPlayer

# every legal (defenders, midfielders, forwards)
FORMATIONS = tuple(
    (d, m, 10 - d - m) for d in range(3, 6) for m in range(2, 6) if 1 <= 10 - d - m <= 3
)


def best_xi(
    squad: Sequence[OptPlayer], score: Callable[[OptPlayer], float],
) -> tuple[list[OptPlayer], list[OptPlayer], str, float]:
    """(starters, bench, formation, their score), both in the squad's own order.
    Nobody starts if the squad can't fill an eleven."""
    best: dict[str, list[OptPlayer]] = {"GK": [], "DEF": [], "MID": [], "FWD": []}
    for p in sorted(squad, key=lambda p: -score(p)):
        best[p.position].append(p)
    totals = {pos: [0.0] for pos in best}
    for pos, players in best.items():
        for p in players:
            totals[pos].append(totals[pos][-1] + score(p))

    fits = [(totals["DEF"][d] + totals["MID"][m] + totals["FWD"][f], d, m, f) for d, m, f in FORMATIONS
            if d <= len(best["DEF"]) and m <= len(best["MID"]) and f <= len(best["FWD"])]
    if not fits or not best["GK"]:
        return [], list(squad), "0-0-0", 0.0
    outfield, d, m, f = max(fits)
    ids = {p.player_id for p in (*best["GK"][:1], *best["DEF"][:d], *best["MID"][:m], *best["FWD"][:f])}
    return ([p for p in squad if p.player_id in ids], [p for p in squad if p.player_id not in ids],
            f"{d}-{m}-{f}", outfield + totals["GK"][1])
