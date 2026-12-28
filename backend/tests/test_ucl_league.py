"""The private league table in the UCL pipeline: paging, and recovering when
UEFA refuses a stale league id."""

from __future__ import annotations

from typing import Any

import httpx

from fantasy.leagues.ucl import fetch, pipeline
from fantasy.leagues.ucl.client import UefaAuthError, UefaClient
from fantasy.leagues.ucl.model.live import one_squad_for_all
from fantasy.leagues.ucl.types import LeagueEntry


def member(i: int) -> dict:
    return {"guid": f"g{i}", "fullName": f"M{i}", "teamName": f"T{i}", "rank": i,
            "currentGamedayPoints": 40, "overallPoints": 100 - i}


class FakeClient:
    """Refuses `bad_id`; serves the table for `good_id` 2 rows a page."""

    def __init__(self, good_id: str, members: int, bad_id: str | None = None) -> None:
        self.good, self.bad, self.members = good_id, bad_id, members
        self.calls: list[tuple[str, int]] = []

    def get_league_standings(self, league_id: str, *, page: int = 1, **_: Any) -> dict:
        self.calls.append((league_id, page))
        if league_id != self.good:
            raise UefaAuthError("Not Authorized")
        rows = [member(i) for i in range(1, self.members + 1)][(page - 1) * 2: page * 2]
        return {"data": {"value": {"totalMembers": self.members, "rest": rows}}}

    def get_private_leagues(self, guid: str) -> dict:
        return {"data": {"value": [{"leagueId": int(self.good), "leagueName": "L",
                                    "leagueCode": "CODE42", "memberCount": self.members}]}}


def test_league_table_reads_every_page() -> None:
    client = FakeClient("7", members=5)
    entries, problem = pipeline._league_table(client, "7", matchday=2)  # type: ignore[arg-type]
    assert problem == "" and [e.entry_id for e in entries] == ["g1", "g2", "g3", "g4", "g5"]
    assert client.calls == [("7", 1), ("7", 2), ("7", 3)]


def test_league_table_reports_a_refusal() -> None:
    entries, problem = pipeline._league_table(FakeClient("7", 3), "8", matchday=2)  # type: ignore[arg-type]
    assert entries == [] and problem == "refused"


def test_stale_league_id_is_re_resolved_from_the_code() -> None:
    notes: list[str] = []
    found = pipeline._resolve_league_id(FakeClient("7", 3), "me", "code42", notes)  # type: ignore[arg-type]
    assert found == "7" and notes == []
    missing = pipeline._resolve_league_id(FakeClient("7", 3), "me", "NOPE", notes)  # type: ignore[arg-type]
    assert missing is None and "not found" in notes[0]


def _pick(pid: int, *, captain: bool = False) -> dict:
    return {"id": pid, "benchposition": 0 if pid % 100 <= 11 else pid % 100 - 11, "iscaptain": int(captain),
            "overallpoints": 2.0}


def _team(base: int) -> dict:
    return {"data": {"value": {"playerid": [_pick(base + i, captain=i == 1) for i in range(1, 16)]}}}


NO_TEAM: dict = {"data": {"value": {"playerid": []}}}


class RivalClient:
    """UEFA's team calls: `teams` by manager, a refusal for anyone else."""

    def __init__(self, teams: dict[str, dict]) -> None:
        self.teams = teams

    def get_rival_team(self, guid: str, rival_guid: str, matchday: int) -> dict:
        assert guid == "g1", "asked as the signed-in manager"
        if rival_guid not in self.teams:
            raise UefaAuthError("Not Authorized")
        return self.teams[rival_guid]


def test_each_rival_gets_their_own_squad_and_never_a_copy_of_ours() -> None:
    mine, _ = fetch.parse_my_team(_team(100), matchday=2)
    entries = fetch.parse_league_standings([member(i) for i in range(1, 5)], 2)
    entries[3].squad = [{"id": 999, "c": True, "s": True, "b": 0}]  # from an earlier sync
    client = RivalClient({"g2": _team(200), "g3": _team(100)})  # g3: our own team back, g4: refused
    pipeline._enrich_rival_squads(client, entries, 2, my_guid="g1", mine=mine, notes=[])  # type: ignore[arg-type]
    assert entries[0].squad == []  # ours is stored on its own
    assert [x["id"] for x in entries[1].squad] == [200 + i for i in range(1, 16)]
    assert next(x["id"] for x in entries[1].squad if x["c"]) == 201
    assert entries[2].squad == []
    assert entries[3].squad[0]["id"] == 999  # a refusal doesn't erase what we had


def test_copies_of_ours_saved_before_go_even_when_a_request_fails() -> None:
    mine, _ = fetch.parse_my_team(_team(100), matchday=2)
    entries = fetch.parse_league_standings([member(i) for i in range(1, 5)], 2)
    for e in entries[1:]:
        e.squad = pipeline._rival_squad(mine)
    pipeline._enrich_rival_squads(  # g3 and g4 are refused
        RivalClient({"g2": _team(200)}), entries, 2, my_guid="g1", mine=mine, notes=[])  # type: ignore[arg-type]
    assert entries[1].squad[0]["id"] == 201 and entries[2].squad == entries[3].squad == []


def test_nobodys_team_shows_before_the_deadline_so_it_stops_asking() -> None:
    mine, _ = fetch.parse_my_team(_team(100), matchday=2)
    entries = fetch.parse_league_standings([member(i) for i in range(1, 9)], 2)
    entries[1].squad = pipeline._rival_squad(fetch.parse_my_team(_team(200), 2)[0])  # from an earlier sync
    asked: list[str] = []

    class Hidden(RivalClient):
        def get_rival_team(self, guid: str, rival_guid: str, matchday: int) -> dict:
            asked.append(rival_guid)
            return NO_TEAM

    notes: list[str] = []
    pipeline._enrich_rival_squads(Hidden({}), entries, 2, my_guid="g1", mine=mine, notes=notes)  # type: ignore[arg-type]
    assert asked == ["g2", "g3", "g4"] and notes == []  # nothing is wrong
    assert entries[1].squad[0]["id"] == 201 and entries[2].squad == []


def test_a_rival_is_asked_for_the_way_the_site_does() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=_team(200))

    with UefaClient(token="a=b", transport=httpx.MockTransport(handler)) as c:
        c.get_rival_team("me", "them", 7)
    assert seen[0].path.endswith("/Gameplay/user/me/opponent-team")
    assert dict(seen[0].params) == {"matchdayId": "7", "phaseId": "1", "opponentguid": "them"}


def test_one_squad_for_all_spots_rows_saved_with_our_own_team() -> None:
    a, b = [{"id": i, "c": i == 1} for i in range(15)], [{"id": i} for i in range(20, 35)]
    assert one_squad_for_all([a, a, a]) and one_squad_for_all([a, [], a])
    assert not one_squad_for_all([a, b]) and not one_squad_for_all([a]) and not one_squad_for_all([])


def test_the_rivals_page_skips_matchdays_where_everyone_has_our_team(migrated_db: str) -> None:
    """Squads saved before the fix are all ours: the page falls back to the
    last matchday with real ones, and says nothing until there is one."""
    from fantasy.core.database import session_factory
    from fantasy.core.db import DB
    from fantasy.leagues.ucl import views

    def rows(md: int, squads: list[int]) -> list[LeagueEntry]:
        out = fetch.parse_league_standings([member(i) for i in range(1, len(squads) + 1)], md)
        for e, base in zip(out, squads, strict=True):
            e.squad = pipeline._rival_squad(fetch.parse_my_team(_team(base), md)[0]) if base else []
        return out

    db = DB(migrated_db)
    db.set_setting("ucl.league_id", "7")
    db.set_setting("ucl.entry_id", "g1")
    db.upsert_league_standings("7", rows(3, [0, 100, 100]))
    with session_factory()() as s:
        assert not views.rival_report(s, 3).ready
    db.upsert_league_standings("7", rows(2, [0, 200, 300]))
    with session_factory()() as s:
        report = views.rival_report(s, 3)
    assert report.ready and report.stale and report.squads_matchday == 2 and report.rival_count == 2


def test_until_the_deadline_rivals_have_the_team_they_played_last(migrated_db: str) -> None:
    """Matchday 2 is over and 3 hasn't started: UEFA shows teams for 2 only. The
    rows of 2 all hold our own team, from before the fix."""
    from fantasy.core.database import session_factory
    from fantasy.core.db import DB
    from fantasy.leagues.ucl import views

    class Client(FakeClient):
        asked: list[tuple[str, int]] = []

        def check_auth(self, guid: str) -> str:
            return "authed"

        def get_my_team(self, guid: str, matchday: int) -> dict:
            return NO_TEAM

        def get_rival_team(self, guid: str, rival_guid: str, matchday: int) -> dict:
            self.asked.append((rival_guid, matchday))
            return NO_TEAM if matchday == 3 else _team(100 * int(rival_guid[1:]))

    db, client = DB(migrated_db), Client("7", members=3)
    db.set_setting("ucl.league_id", "7")
    db.set_setting("ucl.entry_id", "g1")
    mine = fetch.parse_my_team(_team(100), 2)[0]
    old = fetch.parse_league_standings([member(i) for i in range(1, 4)], 2)
    for e in old[1:]:
        e.squad = pipeline._rival_squad(mine)
    db.upsert_league_standings("7", old)

    def sync() -> list[str]:
        client.asked.clear()
        notes: list[str] = []
        pipeline._private_live(db, client, "g1", 3, "7", None, notes, settled_md=2)  # type: ignore[arg-type]
        return notes

    assert sync() == [] and ("g2", 2) in client.asked
    with session_factory()() as s:
        report = views.rival_report(s, 3)
    assert report.ready and report.squads_matchday == 2 and report.rival_count == 2
    assert {e.entry_id: e.squad[0]["id"] for e in db.load_league_standings("7", 2)[1:]} == {"g2": 201, "g3": 301}
    assert sync() == [] and {md for _, md in client.asked} == {3}  # read once
