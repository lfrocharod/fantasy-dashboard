"""Opening an FPL page asks FPL who owns whom, so a player you've just added is
in your squad before the next sync. What's stored stays when FPL doesn't answer."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session

from fantasy.core import models as M
from fantasy.leagues.draft import sync
from fantasy.leagues.fpl import league as L
from fantasy.leagues.fpl import squads

SYNCED = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
LATER = SYNCED + timedelta(minutes=20)
MINE, RIVAL = 7, 8


@pytest.fixture
def session(migrated_db: str) -> Iterator[Session]:
    """Player 1 is mine, 2 a rival's, 3 and 4 are free."""
    from fantasy.core.database import session_factory

    with session_factory()() as s:
        s.add(M.Setting(key="draft.fpl.league_id", value="42"))
        for i, owner in {1: MINE, 2: RIVAL, 3: 0, 4: 0}.items():
            raw = {"gws": [i], **{k: v for k, v in L.whose(i, {i: owner}, {}, set()).items() if v != ""}}
            s.add(M.DraftPlayer(sport="fpl", ext_id=str(i), name=f"P{i}", raw=raw, updated_at=SYNCED))
        s.commit()
        yield s


@pytest.fixture
def fpl(monkeypatch: pytest.MonkeyPatch) -> Any:
    """What FPL answers, and how often it was asked."""
    said = SimpleNamespace(owned={1: MINE, 2: RIVAL}, locked=set(), error=None, asked=0)

    def answer(_c: Any, league_id: str) -> Any:
        said.asked += 1
        assert league_id == "42"
        if said.error:
            raise said.error
        return said.owned, {MINE: "Me", RIVAL: "Rival"}, said.locked

    monkeypatch.setattr(L, "fetch_ownership", answer)
    return said


def _stored(session: Session) -> dict[str, Any]:
    session.expire_all()
    return {r.ext_id: r for r in session.query(M.DraftPlayer).all()}


@pytest.mark.db
def test_a_player_you_add_between_syncs_is_yours_at_once(session: Session, fpl: Any) -> None:
    fpl.owned, fpl.locked = {3: MINE, 2: RIVAL}, {1}  # 1 went, 3 came in
    assert squads.refresh(session, LATER) == (LATER, True, True)
    rows = _stored(session)
    assert rows["3"].raw == {"gws": [3], "owner": "7", "owner_name": "Me", "available": False}
    assert rows["1"].raw == {"gws": [1], "owner_name": "locked", "available": False}  # until the next claims
    assert rows["4"].raw == {"gws": [4], "available": True}
    # the projections are as old as they were, and the page says so
    assert {r.updated_at for r in rows.values()} == {SYNCED}


@pytest.mark.db
def test_fpl_is_asked_once_a_minute_at_most(session: Session, fpl: Any) -> None:
    just_synced = SYNCED + timedelta(seconds=30)
    assert squads.refresh(session, just_synced) == (SYNCED, True, False) and fpl.asked == 0
    assert squads.refresh(session, LATER) == (LATER, True, False) and fpl.asked == 1
    assert squads.refresh(session, LATER + timedelta(seconds=59)) == (LATER, True, False) and fpl.asked == 1
    again = LATER + timedelta(minutes=1)
    assert squads.refresh(session, again) == (again, True, False) and fpl.asked == 2


@pytest.mark.db
@pytest.mark.parametrize("trouble", [httpx.ConnectTimeout("slow"), ValueError("not JSON"), None])
def test_what_is_stored_stays_when_fpl_does_not_answer(session: Session, fpl: Any, trouble: Any) -> None:
    fpl.error, fpl.owned = trouble, {}  # None: an answer without a single owner
    before = {k: r.raw for k, r in _stored(session).items()}
    assert squads.refresh(session, LATER) == (SYNCED, False, False)
    assert {k: r.raw for k, r in _stored(session).items()} == before


@pytest.mark.db
def test_no_league_no_question(session: Session, fpl: Any) -> None:
    session.delete(session.get_one(M.Setting, "draft.fpl.league_id"))
    session.commit()
    assert squads.refresh(session, LATER) == (SYNCED, True, False) and fpl.asked == 0


@pytest.mark.db
def test_a_sync_without_owners_keeps_the_stored_ones(session: Session, migrated_db: str) -> None:
    """Else your own players would be offered to you as free agents."""
    from fantasy.core.db import DB

    rows = [SimpleNamespace(ext_id=str(i), owner="", owner_name="", available=True) for i in range(1, 6)]
    sync._keep_owners(DB(migrated_db), rows)
    assert [(r.owner, r.available) for r in rows] == [("7", False), ("8", False), ("", True), ("", True), ("", True)]
