"""Each FPL club's likely shape and lineup."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fantasy.leagues.fpl import club_lineups as L
from fantasy.leagues.fpl.players import FplPlayer


def player(name: str, pos: str, p: float, started: list[int] | None = None, status: str = "a") -> FplPlayer:
    return FplPlayer.from_row(SimpleNamespace(
        ext_id=name, name=name, team="ARS", primary_pos=pos, proj_points=4, provider_rank=100, vbd=0,
        injury_status=status, outlook="", raw={"p_start": p, "started": started or []}))


def club(back: int, mid: int, front: int, gws: list[int]) -> list[FplPlayer]:
    """One goalkeeper and enough of each line, of whom the first few started."""
    out = [player("G1", "GKP", 0.95, gws), player("G2", "GKP", 0.05)]
    for pos, n, size in (("DEF", back, 7), ("MID", mid, 7), ("FWD", front, 3)):
        out += [player(f"{pos[0]}{i}", pos, 0.9 - i / 10, gws if i <= n else []) for i in range(1, size + 1)]
    return out


def test_a_shape_needs_exactly_eleven_starters() -> None:
    squad = club(4, 5, 1, [16, 17])
    assert L.past_shapes(squad) == {16: (4, 5, 1), 17: (4, 5, 1)}
    squad[-1].started = [17]  # a twelfth, in a double gameweek
    assert L.past_shapes(squad) == {16: (4, 5, 1)}


def test_the_newest_shapes_count_most_and_nothing_is_certain() -> None:
    c = L.chances({13: (4, 5, 1), 14: (4, 5, 1), 15: (5, 4, 1), 16: (5, 4, 1), 17: (5, 4, 1)})
    assert next(iter(c)) == (5, 4, 1) and c[5, 4, 1] < 0.8
    assert sum(c.values()) == pytest.approx(1)
    assert next(iter(L.chances({}))) == (4, 5, 1)  # no lineups yet: the league's usual one
    old = {11: (3, 4, 3)}
    assert L.chances({**old, 17: (4, 5, 1)}) == L.chances({17: (4, 5, 1)})  # too long ago


def test_the_lineup_fills_the_likeliest_shape() -> None:
    line = L.predict(club(5, 4, 1, [15, 16, 17]))
    assert line.shapes[0][0] == "5-4-1"
    assert [p.name for p in line.xi] == ["G1", "D1", "D2", "D3", "D4", "D5", "M1", "M2", "M3", "M4", "F1"]
    assert line.others[0].name == "F2"  # the likeliest of the rest first


def test_a_doubt_can_start_and_a_missing_regular_is_listed() -> None:
    squad = club(4, 5, 1, [15, 16, 17])
    by_name = {p.name: p for p in squad}
    by_name["M1"].status, by_name["M1"].p_start = "d", 0.7
    by_name["D1"].status, by_name["D1"].p_start = "i", 0.0
    line = L.predict(squad)
    assert "M1" in {p.name for p in line.xi} and "D1" not in {p.name for p in line.xi}
    assert line.others[-1].name == "D1"


def test_a_club_without_enough_players_still_answers() -> None:
    line = L.predict([player("G1", "GKP", 0.9), player("D1", "DEF", 0.9)])
    assert line.shapes == [] and line.xi == [] and len(line.others) == 2


def test_the_list_of_others_is_short_but_keeps_every_missing_regular() -> None:
    squad = club(4, 5, 1, [15, 16, 17])
    squad += [player(f"X{i}", "MID", 0.12) for i in range(9)] + [player("Ill", "MID", 0.0, [15, 16], "i")]
    others = L.predict(squad).others
    assert len(others) == L.OTHERS and "Ill" in {p.name for p in others}
