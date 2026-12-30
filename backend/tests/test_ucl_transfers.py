"""Between matchdays the deadline is open, but transfers aren't unlimited."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from fantasy.leagues.ucl import pipeline, rules
from fantasy.leagues.ucl.model import optimizer
from fantasy.leagues.ucl.model.params import ModelParams
from fantasy.leagues.ucl.types import Player, Projection, SquadPick, Team

SQUAD = [("GK", 2), ("DEF", 5), ("MID", 5), ("FWD", 3)]


class FakeDB:
    def get_settings(self, _keys: list[str]) -> dict[str, str]:
        return {}

    def get_league(self, _sport: str) -> dict[str, Any]:
        return {"deadline": datetime.now(UTC) + timedelta(days=5)}

    def load_fixtures(self, _md: int | None = None) -> list[Any]:
        return []


def _advice(matchday: int, monkeypatch: pytest.MonkeyPatch, free: int) -> tuple[dict, int]:
    positions = [pos for pos, n in SQUAD for _ in range(n)]
    players = [Player(uefa_player_id=i, name=f"P{i}", team_id=i % 12, position=pos, price=5.0)  # type: ignore[arg-type]
               for i, pos in enumerate(positions * 2, start=1)]
    projections = [Projection(player_id=p.uefa_player_id, matchday=matchday, p_start=0.9, exp_minutes=80, xpts=4.0,
                              xpts_captain=8.0, value=0.8, xpts_high=8.0, xpts_low=1.0, components={})
                   for p in players]
    seen: list[int] = []
    real = optimizer.plan_transfers

    def spy(*args: Any, **kw: Any) -> list[dict]:
        seen.append(kw["free_transfers"])
        return real(*args, **kw)

    monkeypatch.setattr(optimizer, "plan_transfers", spy)
    picks = [SquadPick(player_id=i, is_starter=i not in (2, 7, 12, 15), is_captain=i == 13) for i in range(1, 16)]
    monkeypatch.setattr(pipeline, "_plan_team", lambda _md: (picks, 0.0, free, True, {}, False))
    out = pipeline._optimizer(
        FakeDB(), players, {i: Team(uefa_team_id=i, name=f"T{i}", code="") for i in range(12)},
        {matchday: projections}, matchday, ModelParams())
    assert out is not None
    return out, seen[0] if seen else out["freeTransfers"]


def test_an_open_deadline_doesnt_make_every_transfer_free(monkeypatch: pytest.MonkeyPatch) -> None:
    out, used = _advice(7, monkeypatch, 1)
    assert (out["freeTransfers"], used, out["deadlineOpen"]) == (1, 1, False)


@pytest.mark.parametrize("matchday", [9, 11])
def test_a_new_knockout_round_starts_with_unlimited_transfers(matchday: int, monkeypatch: pytest.MonkeyPatch) -> None:
    out, _ = _advice(matchday, monkeypatch, 15)
    assert out["deadlineOpen"] and not out["transfers"] and not out["rebuild"]  # nobody better


def test_before_matchday_1_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    out, _ = _advice(1, monkeypatch, 15)
    assert out["deadlineOpen"]


def _play_offs(monkeypatch: pytest.MonkeyPatch, rebuilt: bool, matchday: int = 9, free: int = 15) -> dict[str, Any]:
    """Yours are of clubs 0 to 4, and only club 0 still plays. Everyone else is of clubs 5 to 9."""
    positions = [pos for pos, n in SQUAD for _ in range(n)]
    players = [Player(uefa_player_id=i, name=f"P{i}", team_id=(i - 1) % 5 + 5 * (i > 15), position=pos,  # type: ignore[arg-type]
                      price=5.0 + (i > 15) / 3) for i, pos in enumerate(positions * 3, start=1)]
    xpts = {p.uefa_player_id: 0.0 if 0 < p.team_id < 5 else 4.0 + p.uefa_player_id / 100 for p in players}
    projections = [Projection(player_id=i, matchday=matchday, p_start=0.9 * (x > 0), exp_minutes=80, xpts=x, xpts_captain=2 * x,
                              value=0.8, xpts_high=2 * x, xpts_low=x / 4, components={}) for i, x in xpts.items()]
    picks = [SquadPick(player_id=i, is_starter=i not in (2, 7, 12, 15), is_captain=i == 13) for i in range(1, 16)]
    monkeypatch.setattr(pipeline, "_plan_team", lambda _md: (picks, 5.0, free, True, {}, rebuilt))
    out = pipeline._optimizer(FakeDB(), players, {i: Team(uefa_team_id=i, name=f"T{i}", code="") for i in range(10)},
                              {matchday: projections}, matchday, ModelParams())
    assert out is not None
    return out


def test_a_whole_new_squad_when_every_transfer_is_free(monkeypatch: pytest.MonkeyPatch) -> None:
    out = _play_offs(monkeypatch, rebuilt=False)
    new, went = ({t[side]["playerId"] for t in out["transfers"]} for side in ("in", "out"))
    squad = {p["playerId"]: p for p in out["idealSquad"]["squad"]}
    assert out["rebuild"] and len(new) > rules.SOME and set(squad) == (set(range(1, 16)) - went) | new
    assert {i for i in range(1, 16) if i % 5 == 1} <= set(squad)  # yours who still play stay: nobody is clearly better
    assert out["idealSquad"]["totalCost"] <= out["idealSquad"]["budget"] == 80.0
    # the eleven, bench and captain are the new squad's, and the same on the whole page
    assert {p["playerId"] for p in (*out["bestXI"], *out["bench"])} == set(squad)
    assert {p["playerId"] for p in out["bestXI"]} == {i for i, p in squad.items() if p["isStarter"]}
    assert all(p["xpts"] > 4 for p in out["bestXI"]) and out["captains"]["safePick"]["playerId"] in squad
    assert out["optimisedXpts"] > 3 * out["baselineXpts"] > 0  # against the squad you have


def test_from_the_play_offs_on_the_line_up_is_the_one_after_the_transfers(monkeypatch: pytest.MonkeyPatch) -> None:
    out = _play_offs(monkeypatch, rebuilt=False, matchday=13, free=5)
    after = {p["playerId"] for p in (*out["bestXI"], *out["bench"])}
    assert out["withTransfers"] and not out["rebuild"] and len(out["transfers"]) == 5
    assert after == set(range(1, 16)) - {t["out"]["playerId"] for t in out["transfers"]} | {
        t["in"]["playerId"] for t in out["transfers"]}
    assert out["captains"]["safePick"]["playerId"] in {t["in"]["playerId"] for t in out["transfers"]}
    told = _play_offs(monkeypatch, rebuilt=True, matchday=13, free=5)
    league = _play_offs(monkeypatch, rebuilt=False, matchday=7, free=2)
    for out in (told, league):  # about the squad you have
        assert not out["withTransfers"] and {p["playerId"] for p in (*out["bestXI"], *out["bench"])} == set(range(1, 16))


def test_once_you_picked_it_is_about_your_squad(monkeypatch: pytest.MonkeyPatch) -> None:
    out = _play_offs(monkeypatch, rebuilt=True)
    assert not out["rebuild"] and len(out["transfers"]) > rules.SOME
    assert {p["playerId"] for p in (*out["bestXI"], *out["bench"])} == set(range(1, 16))
