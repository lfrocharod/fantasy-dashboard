"""The recommended FPL lineup counts the automatic substitutions: a doubtful
starter can beat a safe one who waits on the bench for him."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import product
from types import SimpleNamespace

import pytest

from fantasy.leagues.fpl.analysis import best_xi
from fantasy.leagues.fpl.lineup import Man, best_lineup, expected, plays
from fantasy.leagues.fpl.players import FplPlayer

SHAPE = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}


def _player(name: str, pos: str, pts: float, start: float = 1, fit: float | None = None, opp: str = "CHE (H)") -> FplPlayer:
    """`start`: his chance to start; `fit`: the same if he had no injury."""
    return FplPlayer.from_row(SimpleNamespace(
        ext_id=name, name=name, team="ARS", primary_pos=pos, proj_points=pts, provider_rank=100, vbd=0,
        injury_status="a", outlook="",
        raw={"owner": "7", "p_start": start, "fit_start": start if fit is None else fit,
             "gws": [{"gw": 18, "opp": opp, "home": True, "fdr": 3, "xpts": pts}]},
    ))


def _squad(*players: FplPlayer) -> list[FplPlayer]:
    """A full squad with these in it. The others are sure to start: ten at 4
    points, whoever is left at 1, on the bench."""
    out = list(players)
    for pos, n in SHAPE.items():
        good = {"GKP": 1, "DEF": 4, "MID": 3, "FWD": 2}[pos]
        have = sum(p.pos == pos for p in players)
        out += [_player(f"{pos}{i}", pos, 4 if i < good else 1) for i in range(n - have)]
    return out


def _names(players: Sequence[FplPlayer]) -> list[str]:
    return [p.name for p in players]


def test_an_injury_doubt_starts_with_the_safe_man_first_on_the_bench() -> None:
    # 3.8 if he plays, which is half the time; the other is good for 3 every time
    squad = _squad(_player("Doubt", "MID", 1.9, 0.5, 1), _player("Safe", "FWD", 3))
    best = best_lineup(squad)
    assert "Doubt" in _names(best.xi) and best.bench[0].name == "Safe"
    assert "Safe" in _names(best_xi(squad).xi)  # the most points on the field, but fewer on average
    assert best.points == pytest.approx(10 * 4 + 1.9 + 0.5 * 3)
    [c] = best.covers
    assert (c.starter.name, c.sub.name, c.starter_points, c.sub_points) == ("Doubt", "Safe", pytest.approx(3.8), 3)


def test_someone_who_would_come_on_anyway_doesnt_get_that_chance() -> None:
    """The same points at the same chance to start, but he's rested, not hurt: a
    few minutes at the end count as playing, and nobody comes on for him."""
    squad = _squad(_player("Rested", "MID", 1.9, 0.5), _player("Safe", "FWD", 3))
    best = best_lineup(squad)
    assert "Safe" in _names(best.xi) and best.covers == []


def test_a_level_choice_goes_to_the_points_on_the_field() -> None:
    squad = _squad(_player("A", "MID", 3), _player("B", "FWD", 3 + 1e-4))
    assert "B" in _names(best_lineup(squad).xi)
    sure = _squad()
    best = best_lineup(sure)
    assert {p.name for p in best.xi} == {p.name for p in best_xi(sure).xi} and best.covers == []
    assert best.bench[-1].pos == "GKP" and best.formation.count("-") == 2


def test_the_first_on_the_bench_is_whoever_helps_most() -> None:
    squad = _squad(_player("Doubt", "MID", 3.5, 0.6, 1), _player("Sub", "MID", 2), _player("Out", "FWD", 0, 0, 1))
    assert _names(best_lineup(squad).bench) == ["Sub", "DEF4", "Out", "GKP1"]


def _really(xi: Sequence[Man], bench: Sequence[Man], played: set[str]) -> float:
    """FPL's rule for one outcome, written out separately."""
    field, left = list(xi), list(bench)
    for out in [m for m in xi if m.id not in played]:
        for sub in left:
            after = [m for m in field if m is not out] + [sub]
            n = {pos: sum(m.pos == pos for m in after) for pos in SHAPE}
            if sub.id in played and n["GKP"] == 1 and n["DEF"] >= 3 and n["MID"] >= 2 and n["FWD"] >= 1:
                field, left = after, [m for m in left if m is not sub]
                break
    return sum(m.points / m.plays for m in field if m.id in played and m.plays)


@pytest.mark.parametrize("shape", ["343", "532", "451", "523"])
def test_the_average_is_right_for_every_way_it_can_go(shape: str) -> None:
    men = {pos: [Man(f"{pos}{i}", pos, 2.0 + i + len(pos), 1.0) for i in range(n)] for pos, n in SHAPE.items()}
    chances = iter([0.9, 0.5, 0.7, 0.3, 0.85, 0.6, 0.4, 0.95])
    for pos, i in [("GKP", 0), ("DEF", 0), ("DEF", 1), ("MID", 0), ("FWD", 0), ("DEF", 4), ("MID", 4), ("GKP", 1)]:
        m = men[pos][i]
        men[pos][i] = Man(m.id, pos, m.points, next(chances))
    n = dict(zip(("DEF", "MID", "FWD"), map(int, shape), strict=True)) | {"GKP": 1}
    xi = [m for pos in SHAPE for m in men[pos][: n[pos]]]
    bench = [m for pos in ("FWD", "MID", "DEF", "GKP") for m in men[pos][n[pos]:]]
    doubts = [m for m in (*xi, *bench) if m.plays < 1]
    average = 0.0
    for on in product((0, 1), repeat=len(doubts)):
        chance, played = 1.0, {m.id for m in (*xi, *bench) if m.plays == 1}
        for m, plays_ in zip(doubts, on, strict=True):
            chance *= m.plays if plays_ else 1 - m.plays
            played |= {m.id} if plays_ else set()
        average += chance * _really(xi, bench, played)
    assert expected(xi, bench) == pytest.approx(average)


def test_with_the_minutes_known_it_is_the_real_score() -> None:
    """Three defenders have to stay on, so the forward ahead of him can't come on."""
    def man(name: str, pts: float, played: bool = True) -> Man:
        return Man(name, {"G": "GKP", "D": "DEF", "M": "MID", "F": "FWD"}[name[0]], pts, float(played))

    xi = [man("G", 3), man("D1", 0, False), man("D2", 6), man("D3", 1), *[man(f"M{i}", 2) for i in range(4)],
          *[man(f"F{i}", 5) for i in range(3)]]
    bench = [man("F9", 12), man("D9", 2), man("M9", 1), man("G9", 7)]
    assert expected(xi, bench) == 3 + 6 + 1 + 4 * 2 + 3 * 5 + 2


def test_the_chance_of_a_minute() -> None:
    assert plays(_player("Sure", "MID", 4)) == 1
    assert plays(_player("Hurt", "MID", 2, 0.5, 1)) == 0.5
    assert plays(_player("Rested", "DEF", 2, 0.5)) == pytest.approx(1 - 0.5 * 0.75)
    assert plays(_player("Twice", "DEF", 4, 0.5, opp="CHE (H) + MCI (A)")) > plays(_player("Once", "DEF", 2, 0.5))
    assert plays(_player("Blank", "DEF", 0, opp="")) == 0


@pytest.mark.parametrize("odd", ["one too many", "no keeper"])
def test_a_squad_you_couldnt_field_still_gets_an_answer(odd: str) -> None:
    squad = _squad()
    squad = [*squad, _player("Extra", "MID", 9)] if odd == "one too many" else [p for p in squad if p.pos != "GKP"]
    assert _names(best_lineup(squad).xi) == _names(best_xi(squad).xi)
