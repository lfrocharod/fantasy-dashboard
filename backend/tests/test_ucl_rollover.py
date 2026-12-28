"""From one Champions League matchday's final whistle to the next one's first
kickoff, the finished matchday stays on screen while the sync already works
on the next. Its result must come from the squad that played it, and the
tables built on it must not count the matchday that hasn't started."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from fantasy.config import Docs, Keys
from fantasy.leagues.ucl.pipeline import _live_stage
from fantasy.leagues.ucl.types import Fixture, Player, SquadPick, Team

TEAMS = {i: Team(uefa_team_id=i, name=f"C{i}", code=f"C{i}") for i in range(1, 7)}
# 11 starters, then the bench
PLAN = [("GK", 1), ("DEF", 1), ("DEF", 2), ("DEF", 3), ("MID", 1), ("MID", 2), ("MID", 3),
        ("MID", 4), ("FWD", 1), ("FWD", 2), ("FWD", 5),
        ("GK", 3), ("DEF", 4), ("MID", 6), ("FWD", 6)]


def _fixtures(md1_hours_ago: float = 5) -> list[Fixture]:
    """MD1 finished this afternoon; MD2, the current matchday, is next week."""
    now = datetime.now(UTC)
    out = []
    for md, kickoff, status in ((1, now - timedelta(hours=md1_hours_ago), "finished"),
                                (2, now + timedelta(days=6), "upcoming")):
        for i, (home, away) in enumerate(((1, 2), (3, 4), (5, 6))):
            out.append(Fixture(uefa_match_id=10 * md + i, matchday=md, home_team_id=home,
                               away_team_id=away, kickoff=kickoff, status=status))
    return out


def _players() -> list[Player]:
    return [Player(uefa_player_id=pid, name=f"P{pid}", team_id=club, position=pos)
            for pid, (pos, club) in enumerate(PLAN, start=10)]


def _squad(captain: int) -> list[SquadPick]:
    return [SquadPick(player_id=10 + i, is_starter=i < 11, is_captain=10 + i == captain,
                      is_vice=False, bench_order=0 if i < 11 else i - 10)
            for i in range(15)]


class _DB:
    """The slice of DB the live stage touches: squads stored per matchday, the
    archived MD1 points (everyone played; P18 hauled 12), and what was written."""

    def __init__(self, squads: dict[int, list[SquadPick]]) -> None:
        self.squads = squads
        self.scores = {1: {pid: (12 if pid == 18 else 2, True, True) for pid in range(10, 25)}}
        self.docs: dict[str, object] = {}
        self.archived: list[tuple[int, int, int, bool, bool]] = []
        self.snapshots: list[tuple[object, ...]] = []

    def load_my_squad(self, md: int) -> list[SquadPick]:
        return self.squads.get(md, [])

    def load_projections(self, md: int) -> list[object]:
        return []

    def load_player_scores(self, md: int) -> dict[int, tuple[int, bool, bool]]:
        return self.scores.get(md, {})

    def load_league_standings(self, league_id: str, md: int) -> list[object]:
        return []

    def upsert_player_scores(self, rows: list[tuple[int, int, int, bool, bool]]) -> None:
        self.archived = rows

    def upsert_fixtures(self, fixtures: object) -> None:
        pass

    def put_document(self, key: str, doc: object) -> None:
        self.docs[key] = doc

    def insert_live_snapshot(self, *row: object) -> None:
        self.snapshots.append(row)


class _QuietFeeds:
    """UEFA's live scoring feeds with nothing new in them, and no login."""

    auth_state = "public_only"

    def get_live_player_points(self) -> dict[str, object]:
        return {"data": {"value": {"totalPoints": {}, "scores": {}}}}

    def get_live_match(self, match_id: int) -> dict[str, object]:
        return {}


def _sync_after_the_roll_over(squads: dict[int, list[SquadPick]], feeds=None,
                              md1_hours_ago: float = 5) -> _DB:
    db = _DB(squads)
    # `picks` is what this sync fetched for MD2: a new captain, P10
    _live_stage(db, SimpleNamespace(dry_run=False), feeds or _QuietFeeds(), _players(), TEAMS,
                _fixtures(md1_hours_ago), [], _squad(captain=10), 2, "L1", "me", [])
    return db


def test_a_finished_matchday_is_scored_with_the_squad_that_played_it() -> None:
    db = _sync_after_the_roll_over({1: _squad(captain=18), 2: _squad(captain=10)})
    live = db.docs[Docs.UCL_LIVE_STATE]
    assert isinstance(live, dict)
    assert (live["matchday"], live["state"]) == (1, "finished")
    # ten starters on 2 and P18's 12, doubled as MD1's captain (MD2's: 34)
    assert live["securedPoints"] == live["projectedFinish"] == 44.0


def test_the_kept_result_adds_nothing_to_the_matchday_history() -> None:
    db = _sync_after_the_roll_over({1: _squad(captain=18), 2: _squad(captain=10)})
    assert db.snapshots == []


def test_without_the_finished_matchdays_squad_there_is_no_result() -> None:
    db = _sync_after_the_roll_over({2: _squad(captain=10)})
    assert db.docs[Docs.UCL_LIVE_STATE] is None


class _OneMatch(_QuietFeeds):
    """The feed after a few days: it only covers clubs 1 and 2."""

    def get_live_player_points(self) -> dict[str, object]:
        points = {str(pid): 3 for pid, (_, club) in enumerate(PLAN, start=10) if club in (1, 2)}
        return {"data": {"value": {"totalPoints": points, "scores": {}}}}


def test_a_result_missing_from_the_feed_isnt_saved_as_zero() -> None:
    db = _sync_after_the_roll_over({1: _squad(captain=18)}, _OneMatch())
    club = {pid: c for pid, (_, c) in enumerate(PLAN, start=10)}
    assert {club[r[0]] for r in db.archived} == {1, 2}
    assert all(r[2] == 3 and r[4] for r in db.archived)


# ---- the pages -----------------------------------------------------------------------


@pytest.mark.db
def test_league_tables_count_only_matchdays_that_have_kicked_off(migrated_db: str) -> None:
    from fantasy.core import models as M
    from fantasy.core.database import session_factory
    from fantasy.leagues.ucl import views

    with session_factory()() as s:
        s.add_all([M.Team(uefa_team_id=i, name=f"C{i}") for i in (1, 2)])
        s.flush()
        s.add_all([
            M.Fixture(uefa_match_id=1, matchday=1, home_team_id=1, away_team_id=2,
                      status="finished"),
            M.Fixture(uefa_match_id=2, matchday=2, home_team_id=2, away_team_id=1,
                      status="upcoming"),
        ])
        for row in (M.League(sport="ucl", current_round=2),
                    M.Setting(key=Keys.LEAGUE_ID, value="L1"),
                    M.Setting(key=Keys.ENTRY_ID, value="me")):
            s.merge(row)
        # the sync files a table under MD2 as soon as it's current, before a ball is kicked
        for md, points in ((1, {"me": 60, "you": 40}), (2, {"me": 0, "you": 0})):
            for rank, (entry, total) in enumerate((("me", 60), ("you", 40)), start=1):
                s.add(M.LeagueStanding(league_id="L1", entry_id=entry, manager_name=entry,
                                       matchday=md, points=points[entry], total_points=total,
                                       rank=rank))
        s.commit()
        page = views.league_page(s)

    assert page.matchday == 1  # "standings after matchday 1"
    assert [r.points for r in page.standings] == [60, 40]
    assert page.mds_left == 7
    assert {a.entry_id: (a.matchdays, a.avg) for a in page.power_ranking} == {
        "me": (1, 60.0), "you": (1, 40.0),
    }


@pytest.mark.db
def test_the_matchday_graph_ends_at_the_final_whistle(migrated_db: str) -> None:
    from fantasy.core import models as M
    from fantasy.core.database import session_factory
    from fantasy.leagues.ucl import views

    t0 = datetime(2026, 10, 14, 19, 0, tzinfo=UTC)
    with session_factory()() as s:
        for i, (secured, state) in enumerate(((30, "live"), (80, "finished"), (80, "finished"),
                                              (43, "finished"))):
            s.add(M.LiveSnapshot(matchday=2, captured_at=t0 + timedelta(minutes=30 * i),
                                 secured=secured, projected=secured, pre_match=60,
                                 state=state))
        s.commit()
        points = views.live_history(s, 2)

    assert [(p.secured, p.state) for p in points] == [(30, "live"), (80, "finished")]


def test_transfer_advice_moves_on_once_the_matchday_is_locked() -> None:
    from fantasy.leagues.ucl.pipeline import _plan_matchday

    projected = {2: [], 3: [], 4: []}
    assert _plan_matchday(2, False, projected) == 2  # deadline still ahead
    assert _plan_matchday(2, True, projected) == 3  # MD2 under way: plan MD3
    assert _plan_matchday(8, True, {8: []}) == 8  # nothing projected after it


class _UefaSettled(_QuietFeeds):
    """Logged in: UEFA has scored MD1, the captain's 12 doubled and a Player of
    the Match bonus our archive never saw (P10: 5)."""

    auth_state = "authed"

    def get_my_team(self, guid: str, md: int) -> dict[str, object]:
        rows = [{"id": 10 + i, "benchposition": 0 if i < 11 else i - 10,
                 "iscaptain": int(i == 8), "overallpoints": 24.0 if i == 8 else 5.0 if i == 0 else 2.0}
                for i in range(15)]
        return {"data": {"value": {"gdPoints": 47.0, "mdSubstitutions": 0, "playerid": rows}}}


def test_a_settled_matchday_shows_uefas_own_result() -> None:
    db = _sync_after_the_roll_over({1: _squad(captain=18)}, feeds=_UefaSettled(), md1_hours_ago=10)
    live = db.docs[Docs.UCL_LIVE_STATE]
    assert isinstance(live, dict)
    assert live["official"] == live["securedPoints"] == 47.0
    # hours after the whistle but before UEFA has scored it, ours stands
    db = _sync_after_the_roll_over({1: _squad(captain=18)}, feeds=_UefaSettled(), md1_hours_ago=5)
    live = db.docs[Docs.UCL_LIVE_STATE]
    assert isinstance(live, dict) and live["official"] is None and live["securedPoints"] == 44.0


def test_before_a_matchday_kicks_off_the_table_settles_the_last_one() -> None:
    from fantasy.leagues.ucl.pipeline import _settled_md

    fixtures = _fixtures()
    assert _settled_md(fixtures, 2) == 1  # MD2 to come: UEFA's table is MD1's
    fixtures[3].status = "live"
    assert _settled_md(fixtures, 2) is None  # MD2 under way: the table is MD2's
