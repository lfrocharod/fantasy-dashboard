"""Your FPL squad comes from the public ownership list, so a pickup shows even
when the login that reads Pick Team has expired and only the last gameweek's
lineup is stored."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from fantasy.leagues.fpl import views
from fantasy.leagues.fpl.players import FplPlayer

SHAPE = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
STARTERS = {"GKP": 1, "DEF": 4, "MID": 4, "FWD": 2}


def _player(name: str, pos: str, owner: str) -> FplPlayer:
    return FplPlayer.from_row(SimpleNamespace(
        ext_id=name, name=name, team="ARS", primary_pos=pos, proj_points=4, provider_rank=100, vbd=0,
        injury_status="a", outlook="",
        raw={"owner": owner, "available": not owner, "horizon_xpts": 24, "ros_xpts": 80, "p_start": 0.9,
             "yc_to_ban": 4, "gws": [{"gw": 18, "opp": "CHE (H)", "home": True, "fdr": 3, "xpts": 4}]},
    ))


def _overview(monkeypatch: pytest.MonkeyPatch, *, dropped: str = "", added: str = "", source: str = "event/17",
              ownership: bool = True) -> Any:
    """The overview after fielding a full squad in `source`, then swapping
    `dropped` for a new player at his position."""
    squad = [(f"{pos}{i}", pos, i < STARTERS[pos]) for pos, n in SHAPE.items() for i in range(n)]
    players = [_player(n, pos, "7" if ownership and n != dropped else "") for n, pos, _ in squad]
    if added:
        players.append(_player(added, dropped[:3], "7"))
    players.append(_player("Rival", "MID", "8" if ownership else ""))
    lineup = [SimpleNamespace(ext_id=n, starter=s, position=i + 1, source=source)
              for i, (n, _, s) in enumerate(squad)]
    board = views.Board(players=players, by_id={p.ext_id: p for p in players}, my_entry_id="7",
                        lineup=lineup, league=None, entries=[])  # type: ignore[arg-type]
    monkeypatch.setattr(views, "load_board", lambda _s: board)
    monkeypatch.setattr(views, "get_document", lambda *_a: None)
    monkeypatch.setattr(views, "model_check", lambda _s: [])
    return views.overview(None)  # type: ignore[arg-type]


def test_a_new_pickup_is_in_the_squad(monkeypatch: pytest.MonkeyPatch) -> None:
    page = _overview(monkeypatch, dropped="MID0", added="New")
    names = {r.player.name for r in page.squad}
    assert "New" in names and "MID0" not in names and "Rival" not in names and len(names) == 15
    # MID0 started in GW17, so that XI can't be fielded again
    assert not page.from_app and page.lineup_source is None
    assert sum(r.starting for r in page.squad) == 11
    note = page.checklist[0]
    assert not note.ok
    assert "can't see the lineup you've picked for GW18" in note.text
    assert "the model's best XI; new since: New; gone since: MID0" in note.text


def test_last_fielded_lineup_still_shows_when_it_can_be_fielded(monkeypatch: pytest.MonkeyPatch) -> None:
    page = _overview(monkeypatch, dropped="MID4", added="New")  # a bench swap
    assert page.lineup_source == "event/17"
    assert "can't see the lineup" in page.checklist[0].text and "your XI from GW17" in page.checklist[0].text
    assert {r.player.name for r in page.squad if not r.starting} == {"New", "GKP1", "DEF4", "FWD2"}


def test_the_live_lineup_is_known(monkeypatch: pytest.MonkeyPatch) -> None:
    page = _overview(monkeypatch, source="my-team")
    assert page.lineup_source == "my-team" and page.checklist[0].ok


def test_the_lineup_stands_in_without_ownership(monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(_overview(monkeypatch, ownership=False).squad) == 15
