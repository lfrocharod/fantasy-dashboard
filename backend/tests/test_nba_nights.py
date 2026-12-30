"""What each player made in one night, from the season totals around it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from fantasy.config import Docs
from fantasy.leagues.nba import nights as N
from fantasy.leagues.nba.league import ProTeam
from fantasy.leagues.nba.players import NbaPlayer
from test_nba import player

DAY1 = datetime(2026, 10, 20, 23, tzinfo=UTC)


def _pro(**plays: list[int]) -> dict[int, ProTeam]:
    """t1=[1, 2]: team 1 plays on days 1 and 2, always at the same hour."""
    return {int(t[1:]): ProTeam(id=int(t[1:]), abbrev=t, name="", games=dict.fromkeys(days, (9, True)),
                                tips={d: int((DAY1 + timedelta(days=d - 1)).timestamp() * 1000) for d in days})
            for t, days in plays.items()}


def _at(day: int, hours: float = -6) -> datetime:
    return DAY1 + timedelta(days=day - 1, hours=hours)


def _man(pid: str, total: float, games: int, team: int = 1) -> NbaPlayer:
    p = player(pid, 30, ["PG"], team=team)
    p.total_now, p.gp_now = total, games
    return p


class FakeDB:
    def __init__(self) -> None:
        self.docs: dict[str, Any] = {}
        self.writes = 0

    def get_document(self, key: str) -> Any:
        return self.docs.get(key)

    def put_document(self, key: str, payload: Any) -> None:
        self.docs[key], self.writes = payload, self.writes + 1

    @property
    def points(self) -> dict[str, dict[str, float]]:
        return self.docs[Docs.NBA_NIGHTS]["points"]


def test_between_two_nights() -> None:
    pro = _pro(t1=[1, 2, 4])
    assert N.next_night(pro, _at(1)) == 1  # before the season
    assert N.next_night(pro, _at(1, 1)) is None and N.next_night(pro, _at(1, 3.9)) is None  # still playing
    assert N.next_night(pro, _at(1, 5)) == 2
    assert N.next_night(pro, _at(3)) == 4  # nobody plays on day 3
    assert N.next_night(pro, _at(4, 5)) == 5  # the last night gets its points too
    assert N.next_night({}, _at(1)) is None


def test_a_night_is_what_the_totals_grew_by() -> None:
    db, pro = FakeDB(), _pro(t1=[1, 2, 3], t2=[1, 3])

    def sync(at: datetime, *players: NbaPlayer) -> str | None:
        return N.run(db, players, pro, at)  # type: ignore[arg-type]

    assert sync(_at(2), _man("a", 40, 1), _man("b", 0, 0), _man("c", 25, 1, team=2)) is None  # nothing to compare yet
    assert sync(_at(2, 1), _man("a", 70, 2)) is None and db.writes == 1  # games are on
    said = sync(_at(3), _man("a", 71.5, 2), _man("b", 0, 0), _man("c", 25, 1, team=2), _man("new", 90, 4))
    # b sat it out. c's team was off, and the new man's earlier total isn't known
    assert db.points == {"2": {"a": 31.5, "b": 0.0}} and said == "points of day 2 (2 players)"
    # ESPN corrects a steal in the afternoon
    sync(_at(3, -1), _man("a", 67.5, 2), _man("b", 0, 0), _man("c", 25, 1, team=2))
    assert db.points["2"]["a"] == 27.5
    writes = db.writes
    sync(_at(3, -0.5), _man("a", 67.5, 2), _man("b", 0, 0), _man("c", 25, 1, team=2))
    assert db.writes == writes  # nothing new, nothing written


def test_a_game_espn_has_not_counted_yet_is_not_a_zero() -> None:
    db, pro = FakeDB(), _pro(t1=[1, 2], t2=[1, 2])
    N.run(db, [_man("a", 0, 0), _man("b", 0, 0, team=2)], pro, _at(1))  # type: ignore[arg-type]
    N.run(db, [_man("a", 30, 1), _man("b", 0, 0, team=2)], pro, _at(2))  # type: ignore[arg-type]
    assert db.points == {"1": {"a": 30}}
    N.run(db, [_man("a", 30, 1), _man("b", 12, 1, team=2)], pro, _at(2, -5))  # type: ignore[arg-type]
    assert db.points == {"1": {"a": 30, "b": 12}}


def test_after_a_missed_update_only_what_one_night_can_explain() -> None:
    db, pro = FakeDB(), _pro(t1=[1, 2, 3], t2=[2, 3])
    N.run(db, [_man("a", 0, 0), _man("b", 0, 0, team=2)], pro, _at(1))  # type: ignore[arg-type]
    N.run(db, [_man("a", 55, 2), _man("b", 20, 1, team=2)], pro, _at(3))  # type: ignore[arg-type]
    assert db.points == {"2": {"b": 20}}  # a's 55 points are from two nights


def test_only_the_last_nights_are_kept_and_a_new_season_starts_over() -> None:
    days = list(range(1, 11))
    db, pro = FakeDB(), _pro(t1=days)
    for d in days:
        N.run(db, [_man("a", 10.0 * (d - 1), d - 1)], pro, _at(d))  # type: ignore[arg-type]
    assert list(db.points) == ["5", "6", "7", "8", "9"]
    N.run(db, [_man("a", 0, 0)], pro, _at(1))  # type: ignore[arg-type]
    assert db.points == {} and db.docs[Docs.NBA_NIGHTS]["before"] is None


@pytest.mark.parametrize(("sent", "total"), [({"appliedTotal": 157.0}, 157.0), ({}, 157.5)])
def test_the_season_total_is_espns_own(sent: dict[str, float], total: float) -> None:
    """Ours, from the average, is only a stand-in: it's off by up to half a point."""
    from fantasy.leagues.nba import board
    from fantasy.leagues.nba import league as L
    from test_nba import league_payload

    split = {"id": "002027", "appliedAverage": 31.5, "averageStats": {"42": 5}, **sent}
    entry = {"player": {"id": 9, "fullName": "Nine", "stats": [split]}}
    (row,) = board.build_rows([entry], [], L.parse_rules(league_payload()), {}, 2027)
    assert row.raw["totalNow"] == total and NbaPlayer.from_row(row).total_now == total
    del row.raw["totalNow"]  # stored by an older version
    assert NbaPlayer.from_row(row).total_now == 157.5
