"""Start chances in the league now, for the English clubs, from what the FPL part stores."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import replace

import pytest

from fantasy.leagues.ucl.model.projections import LEAGUE_NOW_WORTH, compose_start
from fantasy.leagues.ucl.sources import premier_league
from fantasy.leagues.ucl.sources.premier_league import Row, league_starts
from fantasy.leagues.ucl.types import Player, Position, Team

TEAMS = {1: Team(1, "Reds", code="RED"), 2: Team(2, "Azzurri", code="AZZ")}


def _player(pid: int, name: str, position: Position = "MID", team: int = 1, **kw: object) -> Player:
    return replace(Player(uefa_player_id=pid, name=name, team_id=team, position=position, price=6.0), **kw)  # type: ignore[arg-type]


def _row(name: str, starts: float, position: str = "MID", shirt: str = "", club: str = "RED") -> Row:
    return Row(club, name, shirt or name.split()[-1], position, starts)


@pytest.fixture(autouse=True)
def _two_are_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(premier_league, "SAME_CLUB", 2)


def test_everyone_is_found_under_his_own_name() -> None:
    players = [
        _player(1, "Gabriel", "DEF"), _player(2, "Gabriel Jesus", "FWD"), _player(3, "Bruno Fernandes"),
        _player(4, "Ben White", "DEF"), _player(5, "Rúben Dias", "DEF"), _player(6, "Someone Else"),
        _player(7, "David Raya", "DEF"),  # there's only a keeper of that name
    ]
    rows = [
        _row("Gabriel Fernando de Jesus", 0.2, "FWD", "G.Jesus"), _row("Gabriel dos Santos Magalhães", 0.9, "DEF", "Gabriel"),
        _row("Bruno Borges Fernandes", 0.95, shirt="B.Fernandes"), _row("Benjamin White", 0.6, "DEF"),
        _row("Rúben dos Santos Gato Alves Dias", 0.8, "DEF", "Rúben"), _row("David Raya Martín", 0.97, "GK", "Raya"),
    ]
    assert league_starts(players, TEAMS, rows) == {1: 0.9, 2: 0.2, 3: 0.95, 4: 0.6, 5: 0.8}


def test_nobody_is_guessed_at() -> None:
    known = [_player(8, "Ann One"), _player(9, "Bo Two")]
    rows = [_row("Ann One", 0.5), _row("Bo Two", 0.5)]
    # two of the same name and position: it could be either
    twins = [_row("Danilo Silva", 0.9, shirt="D.Silva"), _row("Danilo Santos", 0.1, shirt="D.Santos")]
    assert league_starts([*known, _player(1, "Danilo")], TEAMS, [*rows, *twins]) == {8: 0.5, 9: 0.5}
    # one man in the league can't be two in the Champions League
    assert set(league_starts([*known, _player(1, "Cy Three"), _player(2, "Cy Three")], TEAMS,
                             [*rows, _row("Cy Three", 0.7)])) == {8, 9, 1}


def test_another_club_with_the_same_three_letters() -> None:
    players = [_player(1, "Ann One", team=2), _player(2, "Bo Two"), _player(3, "Cy Three")]
    rows = [_row("Ann One", 0.9, club="AZZ"), _row("Bo Two", 0.4), _row("Cy Three", 0.3)]
    assert league_starts(players, TEAMS, rows) == {2: 0.4, 3: 0.3}
    assert league_starts(players, {}, rows) == {}


def test_two_spellings_of_a_name() -> None:
    players = [_player(1, "Rasmus Hojlund", "FWD"), _player(2, "Ann One"), _player(3, "Bo Two")]
    rows = [_row("Rasmus Højlund", 0.7, "FWD"), _row("Rasmus Kristensen", 0.6, "FWD"), _row("Ann One", 0.4), _row("Bo Twomey", 0.3)]
    assert league_starts(players, TEAMS, rows) == {1: 0.7, 2: 0.4}


def test_the_plain_package_is_enough() -> None:
    """Vercel runs the update without the `jobs` extra."""
    code = "import sys; sys.modules['rapidfuzz'] = None; import fantasy.leagues.ucl.sources.premier_league"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_it_moves_the_start_chance_a_part_of_the_way() -> None:
    p = _player(1, "Ann One", minutes_prior=0.4, club_matches=6)
    before = compose_start(p, None, None)[0]
    now = compose_start(replace(p, league_start=0.95), None, None)[0]
    assert now == pytest.approx(before + LEAGUE_NOW_WORTH * (0.95 - before), abs=0.002)
    assert compose_start(replace(p, league_start=0.05), None, None)[0] < before
    # an injury still comes off, and the official line-up still decides
    hurt = replace(p, league_start=0.95, status_code=1, status_detail="injured")
    assert compose_start(hurt, None, None)[0] < 0.2
    assert compose_start(replace(p, league_start=0.05), None, None, "start")[0] == 0.99
