"""Where a club's likely lineup stands on the pitch."""

from __future__ import annotations

from types import SimpleNamespace

from fantasy.leagues.fpl.pitch import Pitch, arrange, positions
from fantasy.leagues.fpl.players import FplPlayer


def eleven(*players: tuple[str, str, str]) -> list[FplPlayer]:
    """(name, FPL's position, where he really plays), after a goalkeeper."""
    return [FplPlayer.from_row(SimpleNamespace(
        ext_id=name, name=name, team="CHE", primary_pos=pos, proj_points=4, provider_rank=1, vbd=0,
        injury_status="a", outlook="", raw={"role": role}))
        for name, pos, role in (("Martinez", "GKP", "GK"), *players)]


def names(p: Pitch) -> list[list[str]]:
    return [[man.name for man, _ in row] for row in p.rows]


BACK = (("Acheampong", "DEF", "RB"), ("Chavarria", "DEF", "LB"), ("Colwill", "DEF", "CB"), ("Lacroix", "DEF", "CB"))
CHELSEA = (*BACK, ("Rogers", "MID", "AM"), ("Neto", "MID", "RW"), ("Palmer", "MID", "AM"),
           ("Caicedo", "MID", "DM"), ("Henderson", "MID", "DM"), ("Welbeck", "FWD", "CF"))


def test_everybody_stands_where_he_plays() -> None:
    p = arrange(eleven(*CHELSEA))
    assert p.formation == "4-2-3-1"
    assert names(p) == [["Welbeck"], ["Rogers", "Palmer", "Neto"], ["Caicedo", "Henderson"],
                        ["Chavarria", "Colwill", "Lacroix", "Acheampong"], ["Martinez"]]
    assert [x for _, x in p.rows[3]] == [-1, -0.35, 0.35, 1]


def test_a_missing_left_back_leaves_his_side_to_whoever_isnt_central() -> None:
    back = [("New", "DEF", ""), *(b for b in BACK if b[0] != "Chavarria")]
    assert names(arrange(eleven(*back, *CHELSEA[4:])))[3] == ["New", "Colwill", "Lacroix", "Acheampong"]
    back = [("Gusto", "DEF", "RB"), *(b for b in BACK if b[0] != "Chavarria")]
    assert set(names(arrange(eleven(*back, *CHELSEA[4:])))[3][1:3]) == {"Colwill", "Lacroix"}


def test_a_front_three_and_a_single_holding_midfielder() -> None:
    p = arrange(eleven(*BACK, ("A", "MID", "CM"), ("B", "MID", "DM"), ("C", "MID", "CM"), ("R", "MID", "RW"),
                       ("L", "MID", "LW"), ("S", "FWD", "CF")))
    assert p.formation == "4-3-3" and names(p)[:2] == [["L", "S", "R"], ["A", "B", "C"]]


def test_no_row_gets_too_long() -> None:
    six = [(f"D{i}", "DEF", "CB") for i in range(5)] + [("W", "DEF", "RW")]
    p = arrange(eleven(*six, *((f"M{i}", "MID", "CM") for i in range(4))))
    assert max(map(len, p.rows)) <= 5 and sum(map(len, p.rows)) == 11 and "W" not in names(p)[-2]
    p = arrange(eleven(*BACK[:3], *((f"M{i}", "MID", "CM") for i in range(7))))
    assert sum(map(len, p.rows)) == 11 and max(map(len, p.rows)) <= 5


def test_a_forward_leads_the_line_and_a_defender_fills_a_short_back_line() -> None:
    p = arrange(eleven(*BACK[:2], ("Dorgu", "MID", "LB"), *CHELSEA[4:9], ("Eze", "MID", "AM"), ("Leao", "FWD", "LW")))
    assert names(p)[0] == ["Leao"] and "Dorgu" in names(p)[-2]


def test_without_positions_the_lines_are_fpls() -> None:
    p = arrange(eleven(*((n, pos, "") for n, pos, _ in CHELSEA)))
    assert p.formation == "" and [len(r) for r in p.rows] == [1, 5, 4, 1]
    p = arrange(eleven(*BACK, *((f"M{i}", "MID", "") for i in range(6))))
    assert [len(r) for r in p.rows] == [3, 3, 4, 1]
    assert arrange([]).rows == []


def test_the_register_knows_the_league() -> None:
    known = positions()
    assert len(known) > 2500 and set(known.values()) >= {"LB", "CB", "RB", "DM", "CM", "AM", "LW", "RW", "CF"}
