"""How good are the NBA projections? Every player's points for a matchup are
predicted just before it starts and graded once it's over.

ESPN's player pool only carries season totals, so what a player scored in a
matchup is the difference between two of them. Both are read in the quiet gap
between matchups: after the old one's last game has finished and before the
new one's first tip-off. A sync in that gap saves the predictions for the
matchup about to start, notes the totals, and grades the one just finished. A
gap without a sync leaves that matchup ungraded rather than guessed at.

Two models are kept side by side on the same players and games: "app", the
per-game estimate everything here plans with, and "espn", the same schedule at
ESPN's preseason projection.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

from fantasy.config import Docs
from fantasy.core.db import DB
from fantasy.leagues.nba import analysis as A
from fantasy.leagues.nba.league import ProTeam
from fantasy.leagues.nba.players import NbaPlayer

GAME_LENGTH = timedelta(hours=4)  # tip-off to a settled box score, overtime included


def gap_before(periods: Mapping[int, tuple[int, int]], pro: Mapping[int, ProTeam],
               now: datetime) -> int | None:
    """The matchup about to start, if `now` is in the gap before it."""
    tips: dict[int, list[float]] = {}
    for t in pro.values():
        for day, ms in t.tips.items():
            tips.setdefault(day, []).append(ms / 1000)
    ts = now.timestamp()
    before = 0.0  # when everything up to the previous matchup had finished
    for mp, (first, last) in sorted(periods.items()):
        times = [x for d in range(first, last + 1) for x in tips.get(d, [])]
        if not times:
            return None  # the schedule isn't known that far
        if ts < min(times):
            return mp if ts >= before else None
        before = max(times) + GAME_LENGTH.total_seconds()
    return None


def predict(players: Sequence[NbaPlayer], days: Sequence[int], games: A.Games) -> dict[str, dict[str, float]]:
    """model → player id → points over `days`: every game his team plays, at
    the chance he's fit for it."""
    out: dict[str, dict[str, float]] = {"app": {}, "espn": {}}
    for p in players:
        played = sum(A.availability(p, d - days[0]) for d in days if A.plays(p, d, games))
        if not played or not p.fppg or not p.fppg_proj:
            continue  # both models on the same players, or neither
        out["app"][p.ext_id] = round(p.fppg * played, 1)
        out["espn"][p.ext_id] = round(p.fppg_proj * played, 1)
    return out


def run(db: DB, players: Sequence[NbaPlayer], periods: Mapping[int, tuple[int, int]],
        pro: Mapping[int, ProTeam], now: datetime) -> str | None:
    """Save and grade, in a gap between matchups. Says what it did."""
    mp = gap_before(periods, pro, now)
    if mp is None:
        return None
    totals = {p.ext_id: round(p.fppg_now * p.gp_now, 1) for p in players}
    earlier = db.get_document(Docs.NBA_GRADING) or {}
    graded = 0
    if earlier.get("round") == mp - 1:
        start: dict[str, float] = earlier.get("totals") or {}
        scored = {pid: round(t - start[pid], 1) for pid, t in totals.items() if pid in start}
        graded = db.grade_predictions("nba", mp - 1, scored, missing_scored_nothing=False)
    games = {tid: t.games for tid, t in pro.items()}
    first, last = periods[mp]
    predictions = predict(players, range(first, last + 1), games)
    for model, values in predictions.items():
        db.put_predictions("nba", mp, model, values)
    db.put_document(Docs.NBA_GRADING, {"round": mp, "totals": totals})
    return (f"matchup {mp}: predictions saved for {len(predictions['app'])} players"
            + (f"; matchup {mp - 1} graded ({graded})" if graded else ""))
