"""Between matchdays the deadline is open, but transfers aren't unlimited."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from fantasy.leagues.ucl import pipeline
from fantasy.leagues.ucl.fetch import MatchdayInfo
from fantasy.leagues.ucl.model import optimizer
from fantasy.leagues.ucl.model.params import ModelParams
from fantasy.leagues.ucl.types import Fixture, Player, Projection, SquadPick, Team

SQUAD = [("GK", 2), ("DEF", 5), ("MID", 5), ("FWD", 3)]


class FakeDB:
    def __init__(self, squads: dict[int, set[int]]) -> None:
        self.squads = squads
        self.saved: dict[int, datetime] = {}
        self.current = 7
        self.settings: dict[str, str] = {}

    def get_settings(self, keys: list[str]) -> dict[str, str]:
        return {k: v for k, v in self.settings.items() if k in keys}

    def get_league(self, _sport: str) -> dict[str, Any]:
        return {"deadline": datetime.now(UTC) + timedelta(days=5)}

    def load_squad_ids(self) -> dict[int, tuple[set[int], datetime]]:
        return {md: (ids, self.saved.get(md, datetime.now(UTC))) for md, ids in self.squads.items()}

    def load_fixtures(self, _md: int | None = None) -> list[Any]:
        """Each matchday starts 24 days after the one before; the next in 5 days."""
        now = datetime.now(UTC)
        return [Fixture(uefa_match_id=md, matchday=md, home_team_id=1, away_team_id=2,
                        kickoff=now + timedelta(days=5 + (md - self.current) * 24)) for md in range(1, 9)]


def _advice(matchday: int, monkeypatch: pytest.MonkeyPatch, squads: dict[int, set[int]], *,
            missed: bool = False, told: str = "") -> tuple[dict, int]:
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
    db, now = FakeDB(squads), datetime.now(UTC)
    db.current = matchday
    if missed:  # the matchday before was last saved three days before its deadline
        db.saved[matchday - 1] = now - timedelta(days=22)
    db.settings = {"ucl.free_transfers": told}
    out = pipeline._optimizer(
        db, players, {i: Team(uefa_team_id=i, name=f"T{i}", code="") for i in range(12)},
        {matchday: projections}, matchday, ModelParams(),
        [SquadPick(player_id=i, is_starter=i not in (2, 7, 12, 15), is_captain=i == 13) for i in range(1, 16)],
        None, [MatchdayInfo(matchday=m, deadline=now + timedelta(days=9), is_current=False, subs_allowed=2, subs_carry=1)
               for m in range(1, 9)])
    assert out is not None
    return out, seen[0]


def test_an_open_deadline_doesnt_make_every_transfer_free(monkeypatch: pytest.MonkeyPatch) -> None:
    mine = set(range(1, 16))
    # none made for matchday 6, two for matchday 7: 2 + 1 carried - 2
    squads = {5: mine - {1, 2} | {16, 17}, 6: mine - {1, 2} | {16, 17}}
    out, used = _advice(7, monkeypatch, squads)
    assert (out["freeTransfers"], used, out["deadlineOpen"]) == (1, 1, False)


def test_the_feeds_deadline_for_a_played_matchday_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """On the real feed it made a rebuilt squad look unseen, and gave 3 instead of 2."""
    mine = set(range(1, 16))
    squads = {4: set(range(20, 35)), 5: mine - {1, 2} | {16, 17}, 6: mine - {1, 2} | {16, 17}}
    out, _ = _advice(7, monkeypatch, squads, missed=True)
    assert (out["freeTransfers"], out["freeTransfersSure"]) == (2, False)


def test_a_squad_saved_before_its_deadline_isnt_the_one_that_played(monkeypatch: pytest.MonkeyPatch) -> None:
    mine = set(range(1, 16))
    squads = {5: mine - {1, 2} | {16, 17}, 6: mine - {1, 2} | {16, 17}}
    out, used = _advice(7, monkeypatch, squads, missed=True)
    assert (out["freeTransfers"], used, out["freeTransfersSure"]) == (2, 2, False)
    told = json.dumps({"matchday": 7, "left": 3, "squad": sorted(mine)})
    out, used = _advice(7, monkeypatch, squads, missed=True, told=told)
    assert (out["freeTransfers"], used, out["freeTransfersSure"]) == (3, 3, True)
    assert _advice(7, monkeypatch, squads, missed=True, told="2")[0]["freeTransfers"] == 2  # not ours: ignored


@pytest.mark.parametrize("matchday", [9, 11])
def test_a_new_knockout_round_starts_with_unlimited_transfers(matchday: int, monkeypatch: pytest.MonkeyPatch) -> None:
    out, used = _advice(matchday, monkeypatch, {})
    assert used == 15 and out["deadlineOpen"]


def test_before_matchday_1_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    out, used = _advice(1, monkeypatch, {})
    assert used == 15 and out["deadlineOpen"]


@pytest.mark.db
def test_a_correction_is_kept_with_the_squad_it_was_true_for(migrated_db: str) -> None:
    from fantasy.api.schemas.home import UclSettingsUpdate
    from fantasy.config import Docs, Keys
    from fantasy.core import models as M
    from fantasy.core.database import session_factory
    from fantasy.core.store import get_settings
    from fantasy.settings_views import update_ucl_settings

    with session_factory()() as s:
        s.add(M.Team(uefa_team_id=1, name="One"))
        s.flush()
        s.add_all([M.Player(uefa_player_id=i, name=f"P{i}", display_name=f"P{i}", team_id=1, position="MID")
                   for i in (1, 2)])
        s.flush()
        s.add_all([M.MySquad(matchday=6, player_id=1), M.MySquad(matchday=7, player_id=2),
                   M.Document(key=Docs.UCL_OPTIMIZER, payload={"matchday": 7})])
        s.commit()
        update_ucl_settings(s, UclSettingsUpdate(free_transfers=2))
        saved = get_settings(s, [Keys.FREE_TRANSFERS])[Keys.FREE_TRANSFERS]
    assert json.loads(saved) == {"matchday": 7, "left": 2, "squad": [2]}
