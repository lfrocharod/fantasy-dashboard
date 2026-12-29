"""What the app asks UEFA for, and what it does when UEFA doesn't want to answer."""

from __future__ import annotations

import httpx
import pytest

from fantasy.leagues.ucl.client import UefaClient, UefaRefused
from fantasy.leagues.ucl.sources import confirmed_xi
from fantasy.leagues.ucl.types import Fixture


def test_it_says_who_it_is_and_sends_no_login() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": {}})

    with UefaClient(transport=httpx.MockTransport(handler)) as c:
        c.get_fixtures()
        c.get_live_player_points()
    assert {r.headers["user-agent"] for r in seen} == {"fantasy-dashboard/1.0"}
    assert all("cookie" not in r.headers and "/services/feeds/" in r.url.path for r in seen)


@pytest.mark.parametrize("answer", [httpx.Response(403), httpx.Response(429), httpx.Response(200, text="<html>")])
def test_after_a_refusal_it_asks_no_more(answer: httpx.Response) -> None:
    asked: list[str] = []
    transport = httpx.MockTransport(lambda r: asked.append(r.url.path) or answer)  # type: ignore[func-returns-value]
    with UefaClient(transport=transport) as c:
        for _ in range(2):
            with pytest.raises(UefaRefused):
                c.get_fixtures()
        with pytest.raises(UefaRefused):
            c.get_live_match(1)
    assert len(asked) == 1


def test_a_refused_team_sheet_ends_the_round() -> None:
    asked: list[str] = []
    transport = httpx.MockTransport(lambda r: asked.append(r.url.path) or httpx.Response(403))  # type: ignore[func-returns-value]
    fixtures = [Fixture(uefa_match_id=i, matchday=1, home_team_id=1, away_team_id=2) for i in (1, 2, 3)]
    with httpx.Client(transport=transport) as c:
        assert confirmed_xi.fetch_confirmed_xi(fixtures, client=c, log=lambda _: None) == {}
    assert len(asked) == 1
