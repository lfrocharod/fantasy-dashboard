"""The home page's waiver alerts: only a pickup that improves the lineup you'd
field, with the player to drop. They once compared the best free agent with your
worst starter at any position."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from fantasy import home
from fantasy.leagues.fpl import views as fpl_views
from fantasy.leagues.fpl.players import FplPlayer
from fantasy.leagues.nfl import views as nfl_views
from fantasy.leagues.nfl.players import NflPlayer


def _nfl(name: str, pos: str, week: float, *, slot: str = "BE", vor: float = 0.0,
         injury: str = "ACTIVE", game: str = "pre", mine: bool = True) -> NflPlayer:
    """A player who projects `week` points in each of the ten weeks left."""
    return NflPlayer.from_row(SimpleNamespace(
        ext_id=name, name=name, primary_pos=pos, team="ATL", proj_points=week, vbd=vor,
        ecr_rank=None, ecr_tier=None,
        raw={"weekProj": week, "rosProj": week * 10, "slot": slot, "injury": injury,
             "ownerTeamId": 1 if mine else None, "ownerName": "Me" if mine else "",
             "game": {"state": game}, "matchups": [{"week": 8, "opp": "NO", "home": True, "fdr": 3}]},
    ))


ROSTER = [
    _nfl("QB1", "QB", 20, slot="QB", vor=40), _nfl("RB1", "RB", 16, slot="RB", vor=60),
    _nfl("RB2", "RB", 12, vor=20), _nfl("K1", "K", 8, slot="K", vor=5), _nfl("Stash", "RB", 3, slot="IR", vor=-60),
]


def _nfl_home(monkeypatch: pytest.MonkeyPatch, *free: NflPlayer, week: int = 8) -> tuple[Any, list[str]]:
    lg = nfl_views.League(
        players=[*ROSTER, *free], my_team_id=1, my_roster=ROSTER, week=week, slots={"QB": 1, "RB": 1, "K": 1},
        seeding_rule="H2H_RECORD", reg_weeks=15, playoff_weeks=[16, 17], playoff_teams=4, matchups=[], entries=[],
    )
    monkeypatch.setattr(nfl_views, "load", lambda _s: lg)
    alerts: list[Any] = []
    card = home._nfl(None, alerts)  # type: ignore[arg-type]
    return card.top_claim, [a.text for a in alerts if "Waiver" in a.text]


def test_nfl_no_alert_for_someone_who_would_sit(monkeypatch: pytest.MonkeyPatch) -> None:
    # 180 points beats the kicker's 80, but he'd be the second quarterback
    assert _nfl_home(monkeypatch, _nfl("Spare QB", "QB", 18, vor=30, mine=False)) == (None, [])


def test_nfl_alert_names_the_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    claim, texts = _nfl_home(monkeypatch, _nfl("New Back", "RB", 19, vor=90, mine=False))
    # RB2 goes: the least valuable who can. The IR stash frees no roster spot.
    assert (claim.name, claim.drop, claim.gain) == ("New Back", "RB2", 30)
    assert len(texts) == 1 and "add New Back, drop RB2: +30" in texts[0]


def test_nfl_ignores_the_injured(monkeypatch: pytest.MonkeyPatch) -> None:
    hurt = _nfl("Hurt", "RB", 30, vor=99, injury="OUT", mine=False)
    assert _nfl_home(monkeypatch, hurt)[0] is None


def test_nfl_counts_only_later_weeks_once_games_have_begun(monkeypatch: pytest.MonkeyPatch) -> None:
    # the starter has played and the newcomer hasn't, but that slot is used up
    monkeypatch.setattr(ROSTER[1], "game_state", "post")
    claim, _ = _nfl_home(monkeypatch, _nfl("New Back", "RB", 19, vor=90, mine=False))
    assert claim.gain == 27  # +3 a week over nine weeks, not a whole extra week
    even = _nfl("Even Back", "RB", 16, vor=60, mine=False)
    assert _nfl_home(monkeypatch, even)[0] is None
    assert _nfl_home(monkeypatch, _nfl("Late", "RB", 30, vor=99, mine=False), week=17)[0] is None


def _fpl(name: str, pos: str, gw: float, *, ros: float | None = None, owner: str = "1", rank: int = 200) -> FplPlayer:
    return FplPlayer.from_row(SimpleNamespace(
        ext_id=name, name=name, team="ARS", primary_pos=pos, proj_points=gw, provider_rank=rank, vbd=0,
        injury_status="a", outlook="",
        raw={"owner": owner, "available": not owner, "horizon_xpts": gw * 6,
             "ros_xpts": gw * 20 if ros is None else ros, "p_start": 0.95, "yc_to_ban": 4,
             "gws": [{"gw": 18 + i, "opp": "CHE (H)", "home": True, "fdr": 3, "xpts": gw} for i in range(6)]},
    ))


SQUAD = [
    *(_fpl(f"GK{i}", "GKP", 3) for i in range(2)), *(_fpl(f"D{i}", "DEF", 4) for i in range(5)),
    *(_fpl(f"M{i}", "MID", 6) for i in range(5)), _fpl("F0", "FWD", 5), _fpl("F1", "FWD", 5), _fpl("F2", "FWD", 2),
]


def _fpl_alerts(monkeypatch: pytest.MonkeyPatch, *free: FplPlayer, closes: float | None = None) -> tuple[Any, list[Any]]:
    """`closes`: hours until waivers close; the lineup locks a day later."""
    players = [*SQUAD, *free]
    board = fpl_views.Board(
        players=players, by_id={p.ext_id: p for p in players}, my_entry_id="1",
        lineup=[SimpleNamespace(ext_id=p.ext_id) for p in SQUAD],  # type: ignore[misc]
        league=None, entries=[],
    )
    at = lambda h: (datetime.now(UTC) + timedelta(hours=h)).isoformat()  # noqa: E731
    doc = {"gw": 18, "waivers_at": at(closes), "deadline": at(closes + 24)} if closes is not None else None
    monkeypatch.setattr(fpl_views, "load_board", lambda _s: board)
    monkeypatch.setattr(fpl_views, "get_document", lambda *_a: doc)
    alerts: list[Any] = []
    return home._fpl(SimpleNamespace(scalar=lambda _q: None), alerts), alerts  # type: ignore[arg-type]


def _fpl_home(monkeypatch: pytest.MonkeyPatch, *free: FplPlayer) -> tuple[Any, list[str]]:
    card, alerts = _fpl_alerts(monkeypatch, *free)
    return card.top_claim, [a.text for a in alerts if "Waiver" in a.text]


def test_fpl_says_when_waivers_close_and_when_the_lineup_locks(monkeypatch: pytest.MonkeyPatch) -> None:
    striker = _fpl("Striker", "FWD", 7, owner="")

    def said(closes: float) -> list[tuple[str, str]]:
        return [(a.text.split(":")[0], a.href) for a in _fpl_alerts(monkeypatch, striker, closes=closes)[1]]

    # days away: only the pickup, which opens the waiver plan
    assert said(50) == [("Waiver upgrade", "/fpl/optimizer")]
    assert said(5.2) == [("FPL waivers for GW18 close in 5h", "/fpl/optimizer")]
    # closed: the same player can still be picked up, first come, first served
    assert said(-4.1) == [("Free agent upgrade", "/fpl/optimizer"),
                          ("FPL deadline for GW18 in 20h — set your lineup.", "/fpl")]
    assert said(-25) == [("Waiver upgrade", "/fpl/optimizer")]


def test_fpl_no_alert_for_someone_who_would_sit(monkeypatch: pytest.MonkeyPatch) -> None:
    # better than the goalkeeper's 3 a week, but no better than your midfielders
    assert _fpl_home(monkeypatch, _fpl("Mid", "MID", 5.5, owner="")) == (None, [])


def test_fpl_alert_names_the_drop_at_the_same_position(monkeypatch: pytest.MonkeyPatch) -> None:
    claim, texts = _fpl_home(monkeypatch, _fpl("Striker", "FWD", 7, owner=""))
    # F2 never starts, so he goes; Striker takes a 5-point forward's place in the XI
    assert (claim.name, claim.drop, claim.gain) == ("Striker", "F2", 2)
    assert len(texts) == 1 and "add Striker, drop F2: +2 projected points" in texts[0]


def test_fpl_never_drops_someone_worth_more_later(monkeypatch: pytest.MonkeyPatch) -> None:
    streamer = _fpl("Streamer", "FWD", 7, ros=30, owner="")
    assert _fpl_home(monkeypatch, streamer)[0] is None
