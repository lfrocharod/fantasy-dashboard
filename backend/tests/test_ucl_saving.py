"""Every free transfer now, or one saved for a matchday that starts all at once?"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from fantasy.leagues.ucl import pipeline
from fantasy.leagues.ucl.model.optimizer import OptPlayer
from fantasy.leagues.ucl.model.saving import Next, compare
from fantasy.leagues.ucl.rules import SQUAD_QUOTA
from fantasy.leagues.ucl.types import Fixture

SQUAD = [OptPlayer(10 * k + i, f"{pos}{i}", "", 10 * k + i, pos, 6.0, 4.0)
         for k, (pos, n) in enumerate(SQUAD_QUOTA.items(), start=1) for i in range(n)]
# two you can buy: one a little better now, and as good as anybody later
NEW = [OptPlayer(91, "Mid", "", 91, "MID", 6.0, 5.0), OptPlayer(92, "Fwd", "", 92, "FWD", 6.0, 5.0)]
SPARE = [OptPlayer(100 + i, f"S{i}", "", 100 + i, pos, 6.0, 0.0)  # nothing now, all of them good later
         for i, pos in enumerate(["DEF", "DEF", "MID", "MID", "FWD", "FWD"])]


def _plans(starts: float) -> list[Any]:
    """`starts`: how sure your players are to start next time."""
    following = {**{p.player_id: Next(4.0, starts) for p in (*SQUAD, *NEW)},
                 **{p.player_id: Next(5.0, 0.9) for p in SPARE}}
    return compare(SQUAD, NEW, [*NEW, *SPARE], following, matchday=7, bank=0.0, free=2, lineups=40)


def test_a_saved_transfer_is_worth_more_when_nobody_is_sure_to_start() -> None:
    plans = _plans(0.5)
    assert {(len(p.in_), p.left) for p in plans} == {(1, 3), (2, 2)}
    saved = max((p for p in plans if p.left == 3), key=lambda p: p.both)
    used = max((p for p in plans if p.left == 2), key=lambda p: p.both)
    assert plans[0] is saved and saved.later > used.later + 1 and saved.now < used.now


def test_it_is_worth_nothing_when_everyone_starts_anyway() -> None:
    following = {p.player_id: Next(4.0, 1.0) for p in (*SQUAD, *NEW)}
    plans = compare(SQUAD, NEW, NEW, following, matchday=7, bank=0.0, free=2, lineups=5)
    assert plans[0].left == 2 and {round(p.later, 6) for p in plans} == {48.0}  # eleven and the captain


NOW = datetime.now(UTC)


def _save_one(matchday: int, *, together: bool = True, free: int = 2, first: timedelta = timedelta(days=1)) -> Any:
    def games(md: int, at: datetime, apart: timedelta) -> list[Fixture]:
        return [Fixture(uefa_match_id=10 * md + i, matchday=md, home_team_id=i, away_team_id=50 + i,
                        kickoff=at + i * apart) for i in range(2)]

    db = SimpleNamespace(load_fixtures=lambda: [
        *games(matchday, NOW + first, timedelta(hours=2)),
        *games(matchday + 1, NOW + timedelta(days=8), timedelta(0) if together else timedelta(hours=2))])
    following = [SimpleNamespace(player_id=p.player_id, xpts=4.0, p_start=0.8) for p in (*SQUAD, *NEW)]
    return pipeline._save_one(db, SQUAD, NEW, NEW, following, matchday, 0.0, free)


def test_the_comparison_is_made_before_a_matchday_that_starts_all_at_once() -> None:
    found = _save_one(7)
    assert found["matchday"] == 8 and found["free"] == 2 and found["kickoff"].startswith(str(NOW.year)[:3])
    assert [len(p["in"]) for p in found["plans"]] == [2, 1, 1]  # the best of all now, then what saves one
    assert {(p["in"][0]["name"], p["out"][0]["position"]) for p in found["plans"][1:]} == {("Mid", "MID"), ("Fwd", "FWD")}


@pytest.mark.parametrize("why", [
    {"matchday": 7, "together": False},  # the first kick-off closes it before the later teams are out
    {"matchday": 8},  # everyone picks a new squad for matchday 9
    {"matchday": 9}, {"matchday": 13},  # nothing carries over in the knockout rounds
    {"matchday": 7, "free": 0},
    {"matchday": 7, "first": timedelta(hours=-1)},  # too late to change anything
])
def test_and_not_otherwise(why: dict[str, Any]) -> None:
    assert _save_one(**why) is None
