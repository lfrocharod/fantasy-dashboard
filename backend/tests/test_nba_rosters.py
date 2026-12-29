"""ESPN keeps a roster per day: a move made after a game has begun counts from the next.
The evening here: day 2, with one game under way and one still to come."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from fantasy import advice
from fantasy.config import Env
from fantasy.core.database import session_factory
from fantasy.core.db import DB
from fantasy.leagues.nba import espn, late, sync, views
from fantasy.leagues.nba import league as L
from test_nba import league_payload

TIP = datetime(2026, 10, 21, 23, 30, tzinfo=UTC)  # 7:30pm Eastern on day 2, for club 1
EVENING, NIGHT = TIP + timedelta(hours=1), TIP + timedelta(hours=4)  # club 2 tips off three hours after club 1
PG, G, UT, BE, IR = 0, 5, 11, 12, 13
#          id: (name, NBA club, injury)
PLAYERS = {1: ("Hurt", 1, "OUT"), 2: ("Back", 3, "ACTIVE"), 3: ("Dropped", 1, "ACTIVE"),
           4: ("Added", 3, "ACTIVE"), 5: ("Late", 2, "ACTIVE"), 6: ("Claimed", 1, "ACTIVE")}
TODAY = {1: {1: G, 2: IR, 3: PG, 5: BE}, 2: {}}
TOMORROW = {1: {1: IR, 2: BE, 4: G, 5: UT}, 2: {6: PG}}  # also the days after


def _entry(pid: int) -> dict[str, Any]:
    name, club, injury = PLAYERS[pid]
    return {"id": pid, "status": "FREEAGENT", "player": {
        "id": pid, "fullName": name, "proTeamId": club, "defaultPositionId": 1, "eligibleSlots": [PG, G, UT, BE, IR],
        "injuryStatus": injury, "stats": [{"id": "102027", "appliedAverage": 20.0 + pid, "averageStats": {}}]}}


def _teams(rosters: dict[int, dict[int, int]]) -> list[dict[str, Any]]:
    return [{"id": t, "name": f"Team {t}", "roster": {"entries": [
        {"playerId": pid, "lineupSlotId": slot, "playerPoolEntry": _entry(pid)} for pid, slot in r.items()]}}
        for t, r in rosters.items()]


def _schedule() -> dict[str, Any]:
    tip = {1: TIP, 2: TIP + timedelta(hours=3), 3: TIP}
    days = {1: (2, 3), 2: (2, 3), 3: (1, 3)}
    return {"settings": {"proTeams": [{"id": c, "abbrev": f"C{c}", "proGamesByScoringPeriod": {str(d): [{
        "date": int((tip[c] + timedelta(days=d - 2)).timestamp() * 1000), "homeProTeamId": c, "awayProTeamId": 9,
        "scoringPeriodId": d}] for d in days[c]}} for c in days]}}


@pytest.fixture
def at(migrated_db: str, monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[int]]:
    """Sync at a moment. Returns the days ESPN was asked for."""
    asked: list[int] = []

    def rosters(_c: object, _season: int, _league: str, day: int) -> dict[str, Any]:
        asked.append(day)
        return {"teams": _teams(TODAY if day == 2 else TOMORROW)}

    monkeypatch.setattr(sync, "config_for", lambda *_: {"league_id": "9", "my_team_id": "1", "year": "2027"})
    monkeypatch.setattr(late, "config_for", lambda *_: {"league_id": "9"})
    monkeypatch.setattr(sync, "cookies", lambda *_: ("a", "b"))
    monkeypatch.setattr(espn, "client", lambda *_: nullcontext())
    monkeypatch.setattr(espn, "fetch_rosters", rosters)
    monkeypatch.setattr(espn, "fetch_players", lambda *_, **__: [_entry(p) for p in PLAYERS])
    monkeypatch.setattr(espn, "fetch_pro_schedule", lambda *_: _schedule())

    def go(now: datetime, espn_day: int = 2) -> list[int]:
        class Clock(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
                return now.astimezone(tz)

        for module in (L, views, sync, late):
            monkeypatch.setattr(module, "datetime", Clock)
        monkeypatch.setattr(espn, "fetch_league", lambda *_: {
            **league_payload(), "scoringPeriodId": espn_day, "teams": _teams(TODAY)})
        asked.clear()
        db = DB(migrated_db)
        try:
            assert sync.run(db, Env.load()) == 0
        finally:
            db.close()
        return list(asked)

    return go


def test_a_late_move_shows_at_once(at: Callable[..., list[int]]) -> None:
    assert at(EVENING) == [3]  # today's came with the league
    with session_factory()() as s:
        lg, page = views.load(s), views.overview(s)
    who = {p.name: p.owner_team_id for p in lg.players}
    assert who == {"Hurt": 1, "Back": 1, "Dropped": None, "Added": 1, "Late": 1, "Claimed": 2}
    assert {r.player.name: r.player.slot for r in page.roster} == {
        "Hurt": "IR", "Back": "BE", "Added": "G", "Late": "BE"}  # his own is still today's: he can start tonight
    assert not any(m.add.name == "Claimed" for m in (page.plan.moves if page.plan else []))
    assert page.checklist[0].text == "Tonight: start Late"


def test_tonight_goes_by_todays_roster(at: Callable[..., list[int]]) -> None:
    at(EVENING)
    with session_factory()() as s:
        lg = views.load(s)
        tonight = lg.roster_today()
        assert {p.name: p.slot for p in tonight} == {"Hurt": "G", "Back": "IR", "Dropped": "PG", "Late": "BE"}
        # who's under way keeps his slot, the dropped one too: only the three UT are open
        assert lg.slots_today(tonight) == ["UT", "UT", "UT"]
        first = lg.plan_left(lg.my_roster).days[0]
        assert first.day == 2 and [x.player.name for x in first.seats if x.player] == ["Late"]
        assert late.to_play(s, EVENING) == {"5": False}


def test_after_your_last_game_begins_the_page_looks_at_tomorrow(at: Callable[..., list[int]]) -> None:
    at(NIGHT)
    with session_factory()() as s:
        page, lineup = views.overview(s), views.lineup_page(s)
    assert page.today_date == "2026-10-22" and lineup.days[0].date == "2026-10-22"
    assert {r.player.name: (r.player.slot, r.today) for r in page.roster} == {
        "Hurt": ("IR", "IR"), "Back": ("BE", "start"), "Added": ("G", "start"), "Late": ("UT", "start")}
    assert page.checklist[0].text == "Thu Oct 22: start Back"


def test_after_midnight_espn_still_answers_with_yesterday(at: Callable[..., list[int]]) -> None:
    assert at(TIP + timedelta(hours=7), espn_day=2) == [3, 4]  # 2:30am Eastern on day 3


def test_no_roster_after_the_last_day(at: Callable[..., list[int]], monkeypatch: pytest.MonkeyPatch) -> None:
    over = league_payload() | {"status": {"currentMatchupPeriod": 1, "finalScoringPeriod": 2}}
    monkeypatch.setitem(globals(), "league_payload", lambda: over)
    assert at(EVENING) == []


def test_the_quick_check_asks_for_today(at: Callable[..., list[int]], migrated_db: str,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    at(EVENING)
    days: list[int] = []

    def ask(_c: object, _season: int, _league: str, day: int) -> dict[str, Any]:
        days.append(day)
        return {}

    monkeypatch.setattr(espn, "fetch_rosters", ask)
    db = DB(migrated_db)
    try:
        with session_factory()() as s:
            assert late.check(s, db, Env.load(), EVENING) == 0
    finally:
        db.close()
    assert days == [2]


def test_the_advice_log_follows_the_evening(at: Callable[..., list[int]]) -> None:
    def tonight(now: datetime) -> advice.Decision:
        at(now)
        with session_factory()() as s:
            (d,) = advice.nba(s, now)
        assert isinstance(d, advice.Decision) and d.round == 2 and d.choice
        return d

    before = tonight(TIP - timedelta(hours=1))
    assert before.advice and before.advice.start and set(before.advice.start) <= before.names.keys()
    after = tonight(EVENING)  # one game is on: only your side can still change, and the page needs its names
    assert after.advice is None and after.choice and set(after.choice.start) <= after.names.keys()
