"""The start chances' report card."""

from __future__ import annotations

from typing import Any

import pytest

from fantasy.leagues.fpl import start_record as R
from fantasy.leagues.fpl import views


def club(name: str, starters: str, before: str, squad: str = "abcdefghijklmn") -> list[R.Outcome]:
    """Player "a" is the keeper."""
    return [R.Outcome(f"{name}{x}", x, name, x == "a", [gw for gw, xi in ((18, starters), (17, before)) if x in xi])
            for x in squad]


ARS = club("ARS", "abcdefghijk", "abcdefghijl")
SAID = {f"ARS{x}": 0.9 for x in "abcdefghij"} | {"ARSk": 0.1, "ARSl": 0.6, "ARSm": 0.2}


def test_a_gameweek_against_who_started() -> None:
    r = R.grade(18, SAID, [*ARS, *club("BLA", "", "abcdefghijk")])  # Blackburn had no match
    assert r and (r["places"], r["right"], r["same"]) == (11, 10, 10)
    assert r["bands"] == [[2, 0.3, 1], [1, 0.6, 0], [0, 0.0, 0], [10, 9.0, 10]]  # n had no chance: no forecast
    assert r["misses"] == [{"name": "k", "club": "ARS", "said": 0.1, "started": True}]
    assert R.grade(19, SAID, ARS) is None


def test_only_finished_gameweeks_once_and_a_new_season_starts_afresh() -> None:
    chances = {"18": SAID, "19": SAID}
    kept = R.update(None, chances, {17}, ARS)
    assert kept == {}
    kept = R.update(kept, chances, {17, 18}, ARS)
    assert list(kept) == ["18"]
    assert R.update(kept, chances, {18}, []) == kept  # FPL's starts no longer reach back that far
    assert R.update(kept, {"1": {}}, set(), ARS) == {}


def test_the_page_adds_the_gameweeks_up(monkeypatch: pytest.MonkeyPatch) -> None:
    one = R.grade(18, SAID, ARS)
    doc: dict[str, Any] = {"18": one, "20": one}
    monkeypatch.setattr(views, "get_document", lambda *_: doc)
    page = views.start_record(None)  # type: ignore[arg-type]
    assert [w.gw for w in page.weeks] == [20, 18] and page.weeks[0].misses[0].name == "k"
    assert [(b.lo, b.players, b.said, b.started) for b in page.bands] == [
        (0.85, 20, 0.9, 1.0), (0.35, 2, 0.6, 0.0), (0.0, 4, 0.15, 0.5)]
    doc.clear()
    assert views.start_record(None).weeks == []  # type: ignore[arg-type]
