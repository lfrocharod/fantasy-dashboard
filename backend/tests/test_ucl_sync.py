"""One whole Champions League update as Vercel runs it, on UEFA's sample feeds."""

from __future__ import annotations

import argparse
import functools
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, update

from fantasy import cli
from fantasy.config import Docs, Keys
from fantasy.core import models as M
from fantasy.core.database import session_factory
from fantasy.core.store import get_document, set_setting
from fantasy.leagues.ucl import client, pipeline
from fantasy.leagues.ucl import team as T
from fantasy.leagues.ucl.sources import confirmed_xi, premier_league

pytestmark = pytest.mark.db
SAMPLES = Path(__file__).parent.parent / "samples"


def test_an_update_without_a_login(migrated_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def uefa(request: httpx.Request) -> httpx.Response:
        assert "cookie" not in request.headers and request.headers["user-agent"] == "fantasy-dashboard/1.0"
        name = request.url.path.split("/services/feeds/")[1].split("/")[0]
        asked.append(name)
        if name in ("players", "fixtures", "teams"):
            return httpx.Response(200, json=json.loads((SAMPLES / f"{name}.json").read_text()))
        return httpx.Response(200, json={"data": {"value": {}}})

    monkeypatch.setattr(pipeline, "UefaClient", functools.partial(client.UefaClient, transport=httpx.MockTransport(uefa)))
    monkeypatch.setattr(confirmed_xi, "fetch_confirmed_xi", lambda *_a, **_k: {})
    with session_factory()() as s:  # what the last login left behind changes nothing
        set_setting(s, "ucl.uefa_token_enc", "x")
        set_setting(s, Keys.MATCHDAY_OVERRIDE, "2")
        s.commit()

    def sync(min_age: float = 0) -> argparse.Namespace:
        args = argparse.Namespace(min_age=min_age)
        assert cli.sync_league("ucl", args)
        return args

    # nobody's data is there yet, and a league without any isn't in use: Settings started this one
    with session_factory()() as s:
        s.add(M.Document(key="seasons", payload={"ucl": {"started": "2026-09-01"}}))
        s.commit()
    sync()
    with session_factory()() as s:
        doc = get_document(s, Docs.UCL_OPTIMIZER)
        assert doc is not None and doc["preSeason"]  # no squad yet: which one to pick
        mine = [int(r["id"]) for r in json.loads((SAMPLES / "my_team.json").read_text())["data"]["value"]["playerid"]]
        assert T.enter(s, mine, mine[-1], bank=1.5).matchday == 3  # the samples' matchday 2 is locked by now
        pipeline.replan()
        s.expire_all()
        advice = get_document(s, Docs.UCL_OPTIMIZER)
        assert advice is not None and advice["lockedMatchday"] == 2
        assert {p["playerId"] for p in advice["bestXI"]} <= set(mine)

    # the English clubs' players get what the FPL part knows about who starts
    city = [p for p in json.loads((SAMPLES / "players.json").read_text())["data"]["value"]["playerList"] if p["cCode"] == "MCI"]
    monkeypatch.setattr(premier_league, "SAME_CLUB", len(city) - 1)
    with session_factory()() as s:
        for i, p in enumerate(city):
            s.add(M.DraftPlayer(sport="fpl", ext_id=str(i), name=p["latinName"].split()[-1], team="MCI",
                                primary_pos={1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}[p["skill"]], injury_status="u" if i == 0 else "a",
                                raw={"full_name": p["latinName"], "fit_start": 0.5}))
        s.commit()
    n = len(asked)
    sync()
    assert {"players", "fixtures", "teams"} <= set(asked[n:])

    def found() -> set[int]:
        with session_factory()() as s:
            return {r.player_id for r in s.scalars(select(M.Projection)) if (r.components or {}).get("league_start") == 0.5}

    assert found() == {int(p["id"]) for p in city[1:]}  # the first has left his club
    with session_factory()() as s:  # last season's numbers say nothing
        s.execute(update(M.DraftPlayer).values(updated_at=datetime.now(UTC) - timedelta(days=30)))
        s.commit()
    sync()
    assert not found()
    assert not getattr(sync(), "skipped", False)
    n = len(asked)
    assert sync(min_age=1).skipped and len(asked) == n
    with session_factory()() as s:
        assert {p.player_id for p in T.load(s, 3).picks} == set(mine)
        again = get_document(s, Docs.UCL_OPTIMIZER)
        assert again is not None and [t["in"] for t in again["transfers"]] == [t["in"] for t in advice["transfers"]]
