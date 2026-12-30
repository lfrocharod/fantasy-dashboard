"""What to change between the match days of one Champions League matchday.

Once a day's matches are over you may take off up to four starters, for bench
players whose team still has to play, and give the armband to a starter still to
play. It doesn't matter whether the one you take off has played: his points are
lost either way. None of it can be undone, and any change switches UEFA's
automatic substitutions off for the rest of the matchday.

So two totals are compared, in expected points: your team left alone, with the
automatic subs it may still get, and the best team you can make of it, without
them. Pure.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import combinations, product

from fantasy.leagues.ucl import rules

MAX_SWAPS = 4
# What a change has to add before it's worth advising: each one, and all of them
# together once the automatic subs they switch off are counted.
WORTH_A_CHANGE, WORTH_IT = 0.5, 1.0

# Before the matchday, all this makes an early match worth something by itself: if
# it goes badly, someone on the bench can still come on. So a player whose match
# isn't on the last day starts even if he's projected this much lower, and gets
# the armband, which can be handed on, this much sooner. On matchdays 2 to 6 of
# 2026/27 it brought made-up squads a point a matchday; more than 2 changed nothing.
EARLY_START, EARLY_CAPTAIN = 2.0, 1.0
CLOSE_CALL = 0.3  # points below which your captain stays as he is


@dataclass(frozen=True, slots=True)
class Man:
    """Someone in your squad, at the end of a match day."""

    id: int
    position: str
    points: float  # what he scored; before his match, what he's expected to
    plays: float  # his chance to appear at all: 1 or 0 once his match is over
    waiting: bool  # his match is still to come
    order: int = 0  # his place on the bench


@dataclass(slots=True)
class Plan:
    swaps: list[tuple[Man, Man]] = field(default_factory=list)  # (off, on)
    captain: int | None = None
    gain: float = 0.0  # over leaving the team alone
    auto_subs: float = 0.0  # what UEFA's automatic subs are worth if you do


def _legal(positions: Sequence[str]) -> bool:
    return all(rules.XI_MIN[p] <= positions.count(p) <= rules.XI_MAX[p] for p in rules.XI_MIN)


def auto_subs(xi: Sequence[Man], bench: Sequence[Man], absent: set[int]) -> list[tuple[Man, Man]]:
    """UEFA's own substitutions once the matchday is over: each starter who never
    played goes off for the first on the bench who did and leaves a legal eleven."""
    team, out = list(xi), []
    left = [b for b in sorted(bench, key=lambda b: b.order) if b.id not in absent]
    for man in sorted((m for m in xi if m.id in absent), key=lambda m: -m.points):
        for b in left:
            after = [b if m.id == man.id else m for m in team]
            if _legal([m.position for m in after]):
                team = after
                left.remove(b)
                out.append((man, b))
                break
    return out


def auto_subs_worth(xi: Sequence[Man], bench: Sequence[Man]) -> float:
    """The points they bring in on average, over who may turn out not to play."""
    unsure = [m for m in (*xi, *bench) if 0 < m.plays < 1]
    known = {m.id for m in (*xi, *bench) if m.plays <= 0}
    worth = 0.0
    for states in product((True, False), repeat=len(unsure)):
        chance = 1.0
        for m, appears in zip(unsure, states, strict=True):
            chance *= m.plays if appears else 1.0 - m.plays
        absent = known | {m.id for m, appears in zip(unsure, states, strict=True) if not appears}
        # `points` counts the chance that he doesn't play; here he does
        worth += chance * sum(b.points / b.plays for _, b in auto_subs(xi, bench, absent))
    return worth


def best_changes(xi: Sequence[Man], bench: Sequence[Man], captain: int | None,
                 swaps_left: int = MAX_SWAPS, auto_subs_on: bool = True) -> Plan:
    """The changes worth making now, or none (`Plan.captain` is then the one you
    have). `auto_subs_on`: you haven't changed anything yet this matchday."""
    keeps = auto_subs_worth(xi, bench) if auto_subs_on else 0.0
    ready = [b for b in bench if b.waiting and b.points > 0]
    armband = next((m.points for m in xi if m.id == captain), 0.0)
    best = Plan(captain=captain, auto_subs=keeps)
    best_score = 0.0
    for n in range(min(swaps_left, len(ready)) + 1):
        for on in combinations(ready, n):
            for off in combinations(xi, n):
                gone = {m.id for m in off}
                team = [m for m in xi if m.id not in gone] + list(on)
                if n and not _legal([m.position for m in team]):
                    continue
                stays = captain is not None and captain not in gone
                new = max((m for m in team if m.waiting and m.id != captain), key=lambda m: m.points, default=None)
                moved = new is not None and (not stays or new.points - armband >= WORTH_A_CHANGE)
                if not stays and new is None:
                    continue  # nobody left to give the armband to
                worn = new.points if moved and new else armband
                swapped = sum(m.points for m in on) - sum(m.points for m in off)
                score = swapped + worn - armband - WORTH_A_CHANGE * n
                if score > best_score + 1e-9:
                    best_score = score
                    best = Plan(_paired(off, on), new.id if moved and new else captain,
                                swapped + worn - armband - keeps, keeps)
    return best if best.gain >= WORTH_IT else Plan(captain=captain, auto_subs=keeps)


def _paired(off: Sequence[Man], on: Sequence[Man]) -> list[tuple[Man, Man]]:
    """Each one off with one on, same position first, the biggest gain on top."""
    left = sorted(on, key=lambda m: -m.points)
    pairs: list[tuple[Man, Man]] = []
    for same in (True, False):
        for m in sorted(off, key=lambda m: m.points):
            if any(m is a for a, _ in pairs):
                continue
            if mate := next((b for b in left if not same or b.position == m.position), None):
                left.remove(mate)
                pairs.append((m, mate))
    return sorted(pairs, key=lambda p: p[0].points - p[1].points)
