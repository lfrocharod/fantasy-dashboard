"""Between matchdays the deadline is open, but transfers aren't unlimited."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from fantasy.leagues.ucl import pipeline
from fantasy.leagues.ucl.fetch import MatchdayInfo
from fantasy.leagues.ucl.model import optimizer
from fantasy.leagues.ucl.model.params import ModelParams
from fantasy.leagues.ucl.types import Player, Projection, SquadPick, Team

SQUAD = [("GK", 2), ("DEF", 5), ("MID", 5), ("FWD", 3)]


class FakeDB:
    def __init__(self, squads: dict[int, set[int]]) -> None:
        self.squads = squads

    def get_settings(self, _keys: list[str]) -> dict[str, str]:
        return {}

    def get_league(self, _sport: str) -> dict[str, Any]:
        return {"deadline": datetime.now(UTC) + timedelta(days=5)}

    def load_squad_ids(self) -> dict[int, set[int]]:
        return self.squads

    def load_fixtures(self, _md: int | None = None) -> list[Any]:
        return []


def _advice(matchday: int, monkeypatch: pytest.MonkeyPatch, squads: dict[int, set[int]]) -> tuple[dict, int]:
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
    out = pipeline._optimizer(
        FakeDB(squads), players, {i: Team(uefa_team_id=i, name=f"T{i}", code="") for i in range(12)},
        {matchday: projections}, matchday, ModelParams(),
        [SquadPick(player_id=i, is_starter=i not in (2, 7, 12, 15), is_captain=i == 13) for i in range(1, 16)],
        None, [MatchdayInfo(matchday=m, deadline=None, is_current=False, subs_allowed=2, subs_carry=1)
               for m in range(1, 9)])
    assert out is not None
    return out, seen[0]


def test_an_open_deadline_doesnt_make_every_transfer_free(monkeypatch: pytest.MonkeyPatch) -> None:
    mine = set(range(1, 16))
    # none made for matchday 6, two for matchday 7: 2 + 1 carried - 2
    squads = {5: mine - {1, 2} | {16, 17}, 6: mine - {1, 2} | {16, 17}}
    out, used = _advice(7, monkeypatch, squads)
    assert (out["freeTransfers"], used, out["deadlineOpen"]) == (1, 1, False)


def test_before_matchday_1_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    out, used = _advice(1, monkeypatch, {})
    assert used == 15 and out["deadlineOpen"]
