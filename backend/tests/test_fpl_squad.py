"""Your FPL squad comes from the public ownership list, so a pickup shows at
once. Before a deadline nobody can see the XI you're picking: the page
recommends one, and doesn't hold it against last gameweek's."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from fantasy.leagues.fpl import views
from fantasy.leagues.fpl.players import FplPlayer

SHAPE = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
STARTERS = {"GKP": 1, "DEF": 4, "MID": 4, "FWD": 2}


def _player(name: str, pos: str, owner: str, pts: float = 4) -> FplPlayer:
    return FplPlayer.from_row(SimpleNamespace(
        ext_id=name, name=name, team="ARS", primary_pos=pos, proj_points=pts, provider_rank=100, vbd=0,
        injury_status="a", outlook="",
        raw={"owner": owner, "available": not owner, "horizon_xpts": 24, "ros_xpts": 80, "p_start": 0.9,
             "yc_to_ban": 4, "gws": [{"gw": 18, "opp": "CHE (H)", "home": True, "fdr": 3, "xpts": pts}]},
    ))


def _overview(monkeypatch: pytest.MonkeyPatch, *, dropped: str = "", added: str = "", star: str = "",
              ownership: bool = True) -> Any:
    """The overview after fielding a full squad in GW17, then swapping
    `dropped` for a new player at his position."""
    squad = [(f"{pos}{i}", pos, i < STARTERS[pos]) for pos, n in SHAPE.items() for i in range(n)]
    players = [_player(n, pos, "7" if ownership and n != dropped else "", 9 if n == star else 4) for n, pos, _ in squad]
    if added:
        players.append(_player(added, dropped[:3], "7"))
    players.append(_player("Rival", "MID", "8" if ownership else ""))
    lineup = [SimpleNamespace(ext_id=n, starter=s, position=i + 1, source="event/17")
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
    assert sum(r.starting for r in page.squad) == 11


def test_the_recommendation_ignores_last_gameweeks_lineup(monkeypatch: pytest.MonkeyPatch) -> None:
    page = _overview(monkeypatch, star="FWD2")  # benched in GW17
    xi = [r for r in page.squad if r.starting]
    assert "FWD2" in {r.player.name for r in xi} and len(xi) == 11
    assert page.next_gw_proj == 4 * 10 + 9 and page.formation.count("-") == 2
    assert page.squad[:11] == xi and page.squad[-1].player.pos == "GKP"  # then the bench, in order
    words = " ".join(c.text for c in page.checklist).lower()
    assert "gw17" not in words and "login" not in words and "token" not in words


def test_the_lineup_stands_in_without_ownership(monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(_overview(monkeypatch, ownership=False).squad) == 15


def test_the_final_table_counts_the_eleven_who_play(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two managers with equal elevens, one with a far better bench."""
    def squad(entry: str, bench_ros: float) -> list[FplPlayer]:
        out = [_player(f"{entry}-{pos}{i}", pos, entry) for pos, n in SHAPE.items() for i in range(n)]
        for pos, n in STARTERS.items():
            for p in [p for p in out if p.pos == pos][n:]:
                p.ros = bench_ros
        return out

    players = [*squad("7", 10), *squad("8", 75)]  # starters are at 80
    entries = [SimpleNamespace(entry_id=e, name=e, rank=r, total=700, wins=0, draws=0, losses=0, is_mine=e == "7")
               for r, e in enumerate(("7", "8"), start=1)]
    board = views.Board(players=players, by_id={p.ext_id: p for p in players}, my_entry_id="7", lineup=[],
                        league=None, entries=entries)  # type: ignore[arg-type]
    monkeypatch.setattr(views, "load_board", lambda _s: board)
    page = views.standings_page(None)  # type: ignore[arg-type]
    assert [r.final_pts for r in page.rows] == [700 + 11 * 80] * 2
