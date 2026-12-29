"""Collecting FPL team news: only from before a deadline, and within the free plan."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from fantasy.leagues.fpl import news as N

GW1, GW2, GW3 = (datetime(2026, 12, d, 11, tzinfo=UTC) for d in (12, 19, 26))
DATA = {
    "events": {"data": [{"id": i, "deadline_time": at.isoformat().replace("+00:00", "Z")}
                        for i, at in enumerate((GW1, GW2, GW3), start=1)]},
    "teams": [{"short_name": "MUN", "name": "Man Utd"}, {"short_name": "ARS", "name": "Arsenal"}],
}


class Store(dict[str, Any]):
    def get_document(self, key: str) -> Any:
        return self.get(key)

    def put_document(self, key: str, payload: Any) -> None:
        self[key] = payload


def article(url: str, at: str) -> dict[str, Any]:
    return {"url": url, "title": "T", "content": "x" * 5000, "published_date": at}


def go(db: Store, now: datetime, found: list[dict[str, Any]] | None = None) -> tuple[str, list[dict[str, Any]]]:
    asked: list[dict[str, Any]] = []
    said = N.collect(db, DATA, lambda body: asked.append(body) or list(found or []), now, lambda _s: None)
    return said, asked


def test_only_what_was_surely_out_before_the_deadline() -> None:
    out = N._articles([
        article("early", "Fri, 18 Dec 2026 15:00:00 GMT"), article("late", "2026-12-19T11:00:00Z"),
        article("that-day", "2026-12-19"), article("day-before", "2026-12-18"),
        article("old", "2026-12-10T10:00:00Z"), article("undated", ""), article("odd", "last week"),
    ], GW2, GW2 - N.LOOK_BACK)
    assert [a["url"] for a in out] == ["early", "day-before"]
    assert len(out[0]["text"]) == N.KEEP_CHARS


def test_played_gameweeks_are_looked_up_once_newest_first() -> None:
    db, now = Store(), GW2 + timedelta(days=2)
    said, asked = go(db, now, [article("a", "2026-12-18T10:00:00Z")])
    assert said == "gameweek 2: 2 articles, 2 searches this month"
    assert asked[0]["query"].startswith("Manchester United team news")
    assert (asked[0]["start_date"], asked[0]["end_date"]) == ("2026-12-15", "2026-12-20")
    assert go(db, now)[0].startswith("gameweek 1") and go(db, now) == ("nothing due", [])


def test_the_next_gameweek_is_looked_up_again_and_keeps_everything() -> None:
    db = Store({N.key(gw): {"season": "2026", "clubs": {}} for gw in (1, 2)})
    assert go(db, GW3 - timedelta(hours=40))[0] == "nothing due"
    go(db, GW3 - timedelta(hours=30), [article("a", "2026-12-24T10:00:00Z")])
    assert go(db, GW3 - timedelta(hours=20))[0] == "nothing due"
    go(db, GW3 - timedelta(hours=8), [article("b", "2026-12-25T20:00:00Z")])
    assert [a["url"] for a in db[N.key(3)]["clubs"]["ARS"]] == ["a", "b"]
    go(db, GW3 - timedelta(hours=2), [article("c", "2026-12-26T07:00:00Z")])
    assert len(db[N.key(3)]["clubs"]["ARS"]) == 3
    assert go(db, GW3 - timedelta(hours=1))[0] == "nothing due"


def test_it_asks_about_the_right_match() -> None:
    teams = [{"id": 1, "short_name": "MUN", "name": "Man Utd"}, {"id": 2, "short_name": "ARS", "name": "Arsenal"}]
    against = N.opponents(teams, [{"team_h": 1, "team_a": 2}])
    assert against == {"MUN": ["Arsenal"], "ARS": ["Man Utd"]}
    # gameweek 2 is three days after gameweek 1
    data = {**DATA, "events": {"data": [{"id": 1, "deadline_time": "2026-12-16T11:00:00Z"},
                                        {"id": 2, "deadline_time": "2026-12-19T11:00:00Z"}]}}
    db = Store()
    asked: list[dict[str, Any]] = []

    def search(body: dict[str, Any]) -> list[dict[str, Any]]:
        asked.append(body)
        return [article("before", "2026-12-16T09:00:00Z"), article("after", "2026-12-17T09:00:00Z")]

    N.collect(db, data, search, GW2 - timedelta(hours=8), lambda _s: None, lambda _gw: against)
    assert asked[0]["query"].startswith("Manchester United vs Arsenal team news")
    assert asked[0]["start_date"] == "2026-12-16"
    doc = db[N.key(2)]
    assert doc["against"] == against and [a["url"] for a in doc["clubs"]["ARS"]] == ["after"]


def test_the_search_goes_on_without_the_schedule() -> None:
    def broken(_gw: int) -> N.Against:
        raise RuntimeError("no")

    db = Store()
    assert N.collect(db, DATA, lambda _b: [], GW2 + timedelta(days=2), lambda _s: None, broken).startswith("gameweek 2")


def test_links_leave_out_another_match() -> None:
    a = {"url": "https://a.example", "title": "Arsenal vs Chelsea: team news", "text": "", "at": (GW3 - timedelta(days=1)).isoformat()}
    assert N.links([a], 3, GW3, ["Chelsea"]) and not N.links([a], 3, GW3, ["Man City"])


def test_links_are_new_safe_and_one_per_title() -> None:
    def kept(url: str, title: str, days: float) -> dict[str, str]:
        return {"url": url, "title": title, "text": "", "at": (GW3 - timedelta(days=days)).isoformat()}

    found = N.links([
        kept("https://www.a.example/1", "Saka is back", 2), kept("https://b.example/1", "Saka is back", 1),
        kept("http://c.example", "Not secure", 1), kept("https://d.example", "Last season", 300),
        kept("https://e.example", "Gameweek 2 preview", 1), kept("https://f.example", "Older", 3),
    ], 3, GW3)
    assert [(a["site"], a["title"]) for a in found] == [("b.example", "Saka is back"), ("f.example", "Older")]


def test_it_stops_before_the_free_searches_run_out() -> None:
    db = Store({N.USED: {"2026-12": N.MONTH - 1}})
    assert go(db, GW2 + timedelta(days=2)) == ("this month's searches are used up", [])
    assert go(db, datetime(2027, 1, 2, tzinfo=UTC))[1]  # a new month


def test_a_failure_counts_its_searches_and_is_tried_again() -> None:
    db, now = Store(), GW2 + timedelta(days=2)

    def broken(_body: dict[str, Any]) -> list[dict[str, Any]]:
        raise RuntimeError("no")

    assert N.collect(db, DATA, broken, now, lambda _s: None).startswith("stopped after 0 clubs")
    assert db[N.USED] == {"2026-12": 1} and N.key(2) not in db


def test_last_seasons_news_is_not_this_seasons() -> None:
    db = Store({N.key(gw): {"season": "2025", "clubs": {"ARS": []}} for gw in (1, 2)})
    assert go(db, GW2 + timedelta(days=2))[0].startswith("gameweek 2")


def test_without_a_key_nothing_happens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    assert N.run() == "team news: off"
