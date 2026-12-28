"""Chip strategy for UEFA Champions League Fantasy.

The CL game has exactly two chips (no Bench Boost / Triple Captain), each
playable once in the whole competition, and not in a matchday when everyone
gets unlimited transfers anyway (1, 9 and 11):

  * Limitless — for ONE matchday: unlimited transfers AND no budget cap; the
    squad reverts the next matchday. Worth playing when the best legal XI you
    could pick from the *entire* player pool (price ignored) beats the best XI
    you can already field from your current 15 by a wide margin — i.e. when your
    squad is genuinely holding you back for a specific matchday.

  * Wildcard — unlimited transfers for one matchday, and you KEEP the squad:
    until the next matchday with unlimited transfers for everyone, that is. One
    played on matchday 8 is gone by matchday 9, where Limitless would have done
    more.

Both are measured against the team your free transfers get you to. UEFA's feed
doesn't say which chips you still hold: `chips_played` works it out.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import replace

from fantasy.leagues.ucl import rules
from fantasy.leagues.ucl.model.optimizer import best_xi, build_squad
from fantasy.leagues.ucl.rules import FREE_TRANSFERS, UNLIMITED
from fantasy.leagues.ucl.rules import free_transfers as new_transfers

# Only recommend a chip when it is this much better than what your free
# transfers get you anyway.
LIMITLESS_MIN_GAIN = 6.0
WILDCARD_MIN_GAIN = 6.0


def chips_played(squads: Mapping[int, Collection[int]]) -> dict[str, int]:
    """The chips you've used and the matchday of each, seen in the squad saved
    for each matchday. Far more changes than free transfers means a chip: paid
    for, each would cost 4 points. After Limitless the squad goes back to the
    one before; after a Wildcard it stays."""
    played: dict[str, int] = {}
    for md in sorted(squads):
        before = set(squads.get(md - 2 if played.get("limitless") == md - 1 else md - 1, ()))
        now = set(squads[md])
        if md in UNLIMITED or not before or len(now - before) < new_transfers(md) + 5:
            continue
        after = set(squads.get(md + 1, ())) if md + 1 not in UNLIMITED else set()
        if after:
            chip = "limitless" if len(after - before) < len(after - now) else "wildcard"
        elif played:  # nothing to compare it with yet, but you had one chip left
            chip = "wildcard" if "limitless" in played else "limitless"
        else:
            continue
        played.setdefault(chip, md)
    return played


def _xi_plus_cap(squad, score=lambda p: p.xpts) -> float:
    """Best XI + captain (one extra multiple of the best starter) on `score`."""
    starters, _b, _f, xi = best_xi(squad, score)
    return xi + max((score(p) for p in starters), default=0.0)


def _xi_after_free_transfers(squad, pool, ft: int, score=lambda p: p.xpts) -> float:
    """Best XI + captain you could field after up to `ft` FREE transfers — the
    yardstick Limitless is actually measured against (you'd make those moves
    anyway). Greedy upper bound: each step signs the pool player who most lifts
    the best XI at their position and retires the weakest starter there."""
    working = list(squad)
    owned = {p.player_id for p in working}
    for _ in range(max(0, ft)):
        starters, _b, _f, _xi = best_xi(working, score)
        best_delta, best_pair = 0.0, None
        for pos in {s.position for s in starters}:
            top = max((c for c in pool if c.position == pos and c.player_id not in owned),
                      key=score, default=None)
            weak = min((s for s in starters if s.position == pos), key=score, default=None)
            if top and weak and score(top) - score(weak) > best_delta:
                best_delta, best_pair = score(top) - score(weak), (weak, top)
        if not best_pair:
            break
        weak, top = best_pair
        working = [p for p in working if p.player_id != weak.player_id] + [top]
        owned.discard(weak.player_id)
        owned.add(top.player_id)
    return _xi_plus_cap(working, score)


def _lasts(md: int, mds: list[int]) -> list[int]:
    """The matchdays a squad picked for `md` would be kept: up to the next one
    where everyone picks a new squad."""
    stop = min((u for u in UNLIMITED if u > md), default=99)
    return [m for m in mds if md <= m < stop]


def _wildcard_gain(
    run: list[int], squad_by_md: dict[int, list], pool_by_md: dict[int, list], ft: int, budget: float | None,
) -> float:
    """What a new squad kept for `run` adds over spending the free transfers.
    Those are counted as if each matchday's were spent on that matchday alone,
    which flatters them: the real gain is at least this."""
    points = {md: {p.player_id: p.xpts for p in pool_by_md[md]} for md in run}
    pool = [
        replace(p, horizon_xpts=sum(points[md].get(p.player_id, 0.0) for md in run))
        for p in pool_by_md[run[0]]
    ]
    new = build_squad(pool, matchday=run[0], budget=budget)
    if len(new) < 15:
        return 0.0
    gain = 0.0
    for md in run:
        ft += new_transfers(md) if md != run[0] else 0
        fielded = [replace(p, xpts=points[md].get(p.player_id, 0.0)) for p in new]
        gain += _xi_plus_cap(fielded) - _xi_after_free_transfers(squad_by_md[md], pool_by_md[md], ft)
    return round(max(0.0, gain), 2)


def _md_row(run: list[int], squad_by_md: dict[int, list], pool_by_md: dict[int, list],
            ft: int = FREE_TRANSFERS, budget: float | None = None) -> dict:
    """The chips' worth on the first matchday of `run`, the matchdays a new
    squad would last. The pools include your own players."""
    md = run[0]
    squad, pool = squad_by_md[md], pool_by_md[md]
    base = _xi_plus_cap(squad)
    # what you could field for THIS matchday just by spending your free transfers
    base_ft = _xi_after_free_transfers(squad, pool, ft)

    # Limitless: best legal XI from the whole pool, price ignored (the limit per
    # club still holds) — for one MD, measured against the team your free
    # transfers already get you to.
    starters, _b, _f, xi = best_xi(pool, max_per_club=rules.max_per_club(md))
    limitless = xi + max((p.xpts for p in starters), default=0.0) - base_ft

    return {"matchday": md, "currentXiXpts": round(base, 2),
            "freeTransferXiXpts": round(base_ft, 2),
            "limitless": round(max(0.0, limitless), 2),
            "wildcard": _wildcard_gain(run, squad_by_md, pool_by_md, ft, budget)}


def evaluate_chips(
    squad_by_md: dict[int, list],
    pool_by_md: dict[int, list],
    *,
    start_md: int,
    free_transfers: int = FREE_TRANSFERS,  # left for `start_md`; later ones get a new lot
    used: Mapping[str, int] | None = None,  # see `chips_played`
    budget: float | None = None,  # what your squad is worth today, plus the bank
) -> dict:
    used = dict(used or {})
    if {"limitless", "wildcard"} <= used.keys():
        return {"perMatchday": [], "recommend": {}, "used": used, "note": ""}
    mds = sorted(md for md in squad_by_md
                 if md >= start_md and md not in UNLIMITED and len(squad_by_md[md]) >= 15)
    # Limitless / Wildcard both keep your owned players available in the pool.
    pools = {md: pool_by_md.get(md, []) + squad_by_md[md] for md in mds}
    rows = [
        _md_row(_lasts(md, mds), squad_by_md, pools,
                free_transfers if md == start_md else new_transfers(md), budget)
        for md in mds
    ]

    limitless = None
    if rows and "limitless" not in used:
        top = max(rows, key=lambda r: r["limitless"])
        if top["limitless"] >= LIMITLESS_MIN_GAIN:
            limitless = {"matchday": top["matchday"], "gain": top["limitless"],
                         "why": f"the best price-free XI for MD{top['matchday']} projects "
                                f"+{top['limitless']} over the team your free transfers "
                                "already get you to — a one-week swing worth the chip"}

    # a Wildcard on Limitless's matchday would be wasted: only one can shape the team
    wildcard = None
    open_rows = [r for r in rows if not limitless or r["matchday"] != limitless["matchday"]]
    if open_rows and "wildcard" not in used:
        top = max(open_rows, key=lambda r: r["wildcard"])
        if top["wildcard"] >= WILDCARD_MIN_GAIN:
            md = top["matchday"]
            run = _lasts(md, mds)
            span = f"over MD{md}–{run[-1]}" if len(run) > 1 else f"in MD{md}"
            alone = " alone: everyone picks a new squad for the next one" if md + 1 in UNLIMITED else ""
            wildcard = {"matchday": md, "gain": top["wildcard"],
                        "why": f"a new squad projects +{top['wildcard']} {span}{alone}, on top of "
                               "what your free transfers add"}

    return {
        "perMatchday": rows,
        "recommend": {"limitless": limitless, "wildcard": wildcard},
        "used": used,
        "note": "CL Fantasy has only Limitless and Wildcard, each playable once in the whole "
                "competition except on matchdays 1, 9 and 11, when transfers are unlimited for "
                "everyone. Later rounds aren't in these numbers until their draw — confirm which "
                "chips you still hold in the UEFA app.",
    }
