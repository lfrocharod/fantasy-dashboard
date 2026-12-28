"""The one-time UEFA check from Vercel: no login, one try, and only once."""

from __future__ import annotations

import httpx
import pytest

from fantasy.core.database import session_factory
from fantasy.core.store import get_document
from fantasy.leagues.ucl import reach

GAMING, MATCH = "https://gaming.uefa.com/", "https://match.uefa.com/"


def test_a_refusal_ends_it_for_that_host_only() -> None:
    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        if request.url.path == "/b":
            raise httpx.ConnectTimeout("")
        return httpx.Response(404 if request.url.path == "/a" else 200, json={})

    urls = {"a": GAMING + "a", "b": GAMING + "b", "c": GAMING + "c", "d": MATCH + "d"}
    with httpx.Client(transport=httpx.MockTransport(answer), headers=reach.HEADERS) as client:
        got = reach.ask(client, urls)
    assert [a["answer"] for a in got.values()] == [404, "ConnectTimeout", "not asked", 200]
    assert [r.url.path for r in asked] == ["/a", "/b", "/d"]
    assert all(r.headers["user-agent"] == "fantasy-dashboard/1.0" and "cookie" not in r.headers for r in asked)


def test_a_page_in_the_way_is_no_answer() -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text="<html>"))) as client:
        assert reach.ask(client, {"a": GAMING})["a"]["answer"] == "not JSON"


@pytest.mark.db
def test_it_asks_once(migrated_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[list[str]] = []
    monkeypatch.setattr(reach, "ask", lambda _c, urls: runs.append(list(urls)) or {"config": {"answer": 200}})
    assert reach.once() == "UEFA check: config 200"
    assert reach.once() == "UEFA check: done before"
    assert runs == [["config", "teams", "fixtures", "players", "live points"]]  # no match stored, no team sheets
    with session_factory()() as session:
        assert get_document(session, reach.KEY) == {"config": {"answer": 200}}
    monkeypatch.setattr(reach, "get_document", lambda *_: 1 / 0)
    assert reach.once() == "UEFA check: failed (ZeroDivisionError)"
