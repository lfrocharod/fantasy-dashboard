"""The reason next to each FPL start chance, and the chances kept to compare."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fantasy.leagues.fpl import starts as ST
from fantasy.leagues.fpl import views
from fantasy.leagues.fpl.players import FplPlayer


def mate(name: str, run: str, first: int = 13, out: bool = False) -> ST.Mate:
    """`run`: one letter per gameweek, S for a start."""
    return ST.Mate(name, name, {first + i: c == "S" for i, c in enumerate(run)}, out)


FIT = {"status": "a", "news": ""}


def test_two_who_take_turns_are_named() -> None:
    konsa, saliba, gabriel = mate("Konsa", "-S-S-"), mate("Saliba", "S-S-S"), mate("Gabriel", "SSSSS")
    squad = [konsa, saliba, gabriel]
    assert ST.why(FIT, konsa, squad) == "Has taken turns with Saliba: 2 of the last 5, not the latest"
    assert ST.why(FIT, saliba, squad) == "Has taken turns with Konsa: 3 of the last 5, he started the latest"
    assert ST.why(FIT, gabriel, squad) == "Started each of the last 5"


@pytest.mark.parametrize("other", [
    mate("B", "S-SSS"),  # both started once
    mate("B", "SSSS-"),  # only one start for him in five
    mate("B", "S-S-S", out=True),  # not a rival for the next match
    mate("B", "S-S", first=15),  # too few gameweeks together
])
def test_not_every_pair_takes_turns(other: ST.Mate) -> None:
    me = mate("A", "----S" if other.started.get(13) and not other.started.get(17) else "-S-S-")
    assert ST.shares_with(me, [me, other]) == []


def test_flags_come_first() -> None:
    me = mate("A", "SSSSS")
    assert ST.why({"status": "s", "news": "Suspended until 2 Jan"}, me, [me]) == "Suspended until 2 Jan"
    assert ST.why({"status": "u", "news": ""}, me, [me]) == "not available"
    doubt = {"status": "d", "news": "Knee injury - 75% chance of playing"}
    assert ST.why(doubt, me, [me]) == "Knee injury - 75% chance of playing · started each of the last 5"


def test_who_is_back_and_whose_place_is_open() -> None:
    me = mate("A", "SSS-S")
    assert ST.why(FIT, me, [me], missed=1) == "Back after missing a gameweek · started 4 of the last 5"
    sub = mate("B", "-----")
    assert ST.why(FIT, sub, [sub], opened_by=[mate("Timber", "SSSSS", out=True)]) == \
        "Started none of the last 5 · Timber is out"
    assert ST.why(FIT, me, [me], override=True) == "your own setting"
    assert ST.why(FIT, mate("New", ""), []) == "No recent gameweeks to go by"


def test_an_earlier_gameweek_keeps_its_last_numbers() -> None:
    kept = ST.remember(None, 17, {"1": 0.9, "2": 0.0})
    assert kept == {"17": {"1": 0.9}} and ST.before(kept, 17) is None
    kept = ST.remember(kept, 17, {"1": 0.8})
    kept = ST.remember(kept, 18, {"1": 0.0, "2": 0.5})
    assert kept == {"17": {"1": 0.8}, "18": {"2": 0.5}}
    assert ST.before(kept, 18) == {"1": 0.8}
    assert ST.remember(kept, 1, {"3": 1.0}) == {"1": {"3": 1.0}}  # a new season


def _player(name: str, p: float, was: float | None, owner: str = "") -> FplPlayer:
    return FplPlayer.from_row(SimpleNamespace(
        ext_id=name, name=name, team="ARS", primary_pos="DEF", proj_points=4, provider_rank=100, vbd=0,
        injury_status="a", outlook="",
        raw={"owner": owner, "available": not owner, "p_start": p, "start_was": was, "start_why": "x"}))


def test_the_page_lists_what_moved(monkeypatch: pytest.MonkeyPatch) -> None:
    players = [_player("Mine", 0.42, 0.9, "7"), _player("Up", 0.9, 0.0), _player("Same", 0.95, 0.9),
               _player("Theirs", 0.0, 0.99, "8")]
    board = views.Board(players=players, by_id={p.ext_id: p for p in players}, my_entry_id="7",
                        lineup=[], league=None, entries=[])  # type: ignore[arg-type]
    monkeypatch.setattr(views, "load_board", lambda _s: board)
    page = views.starts_page(None)  # type: ignore[arg-type]
    assert page.compared and [p.name for p in page.squad] == ["Mine"]
    assert [p.name for p in page.risers] == ["Up"]
    assert [p.name for p in page.fallers] == ["Theirs", "Mine"]
    assert [p.name for p in page.free] == ["Up", "Same"]
    assert page.squad[0].start_why == "x" and page.squad[0].start_was == 0.9
    for p in players:
        p.start_was = None
    assert not views.starts_page(None).compared  # type: ignore[arg-type]
