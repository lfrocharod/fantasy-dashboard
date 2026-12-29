from fantasy.leagues.ucl import fetch
from fantasy.leagues.ucl.types import Season

PLAYERS = {
    "data": {"value": {"playerList": [
        {"id": "250103758", "pDName": "E. Haaland", "latinName": "Erling Haaland",
         "skill": 4, "tId": "52919", "tName": "Man City", "cCode": "MCI",
         "value": 11.0, "totPts": 55, "avgPlayerPts": 6.1, "selPer": 20.0,
         "isActive": 1, "pStatus": "", "qStatus": ""},
        {"id": "250088320", "latinName": "Test Keeper", "skill": 1, "tId": "52747",
         "tName": "Arsenal", "cCode": "ARS", "value": 6.0, "totPts": 30,
         "avgPlayerPts": 3.0, "selPer": 5.0, "isActive": 1, "pStatus": "1"},
        {"id": "9", "latinName": "Injured Guy", "skill": 3, "tId": "52919",
         "value": 5.0, "isActive": 0},
    ]}},
    "meta": {"success": True},
}

TEAMS = {"data": {"value": [
    {"id": 52919, "webName": "Man City", "offName": "Manchester City", "shortName": "MCI", "countryCode": "MCI"},
    {"id": 63405, "webName": "LASK", "shortName": "LASK", "countryCode": "LASK"},
]}}

FIXTURES = {"data": {"value": [
    {"mdId": 1, "phId": 1, "deadline": "09/08/26 06:45:00 PM", "mdIsCurrent": 1,
     "match": [
        {"mId": 2049558, "gdId": "1", "dateTime": "09/08/2026 18:45:00",
         "htId": 52919, "htName": "Man City", "htCCode": "MCI",
         "atId": 63405, "atName": "LASK", "atCCode": "LASK",
         "matchStatus": "0", "htScore": "", "atScore": ""},
     ]},
    {"mdId": 2, "phId": 1, "deadline": "09/30/26 06:45:00 PM", "mdIsCurrent": 0, "match": []},
]}}

def test_parse_players():
    players, teams = fetch.parse_players(PLAYERS)
    assert {p.uefa_player_id for p in players} == {250103758, 250088320, 9}
    hal = next(p for p in players if p.uefa_player_id == 250103758)
    assert hal.position == "FWD" and hal.price == 11.0 and hal.status_code == 0
    assert hal.uefa_form == 6.1
    gk = next(p for p in players if p.uefa_player_id == 250088320)
    assert gk.position == "GK" and gk.status_code == 1  # pStatus "1" -> doubt
    inj = next(p for p in players if p.uefa_player_id == 9)
    assert inj.status_code == 2  # isActive 0 -> out
    assert teams[52919].name == "Man City"


def test_a_players_season_and_the_penalty_takers():
    def row(pid, skill, **totals):
        return {"id": str(pid), "latinName": f"P{pid}", "skill": skill, "tId": "10", "value": 5.0, "isActive": 1, **totals}

    feed = {"data": {"value": {"playerList": [
        row(1, 2, minsPlyd=498, gS=1, assist=2, gOB=1, pE=1, bR=23), row(2, 1, minsPlyd=540, saves=21, pS=1),
        row(3, 4, minsPlyd=400, gS=5, pM=1), row(4, 4, minsPlyd=400, gS=6), row(5, 3)]}}}
    back, keeper, taker, scorer, new = fetch.parse_players(feed)[0]
    assert back.season == Season(minutes=498, goals=1, assists=2, from_outside=1, penalties_won=1, recoveries=23)
    assert (keeper.season.saves, new.season) == (21, Season())
    # who missed one takes them; a keeper who saved one doesn't
    assert [p.set_piece for p in (back, keeper, taker, scorer, new)] == ["", "", "PK", "", ""]


def test_minutes_prior_from_uefa_minutes():
    feed = {"data": {"value": {"playerList": [
        {"id": "1", "latinName": "Everpresent", "skill": 3, "tId": "10", "tName": "A",
         "value": 8.0, "isActive": 1, "minsPlyd": 1200},
        {"id": "2", "latinName": "Rotation", "skill": 3, "tId": "10", "tName": "A",
         "value": 6.0, "isActive": 1, "minsPlyd": 1150},
        {"id": "3", "latinName": "Regular", "skill": 3, "tId": "10", "tName": "A",
         "value": 6.0, "isActive": 1, "minsPlyd": 1100},
        {"id": "4", "latinName": "Fringe", "skill": 3, "tId": "10", "tName": "A",
         "value": 4.5, "isActive": 1, "minsPlyd": 300},
        {"id": "5", "latinName": "Newbie", "skill": 3, "tId": "10", "tName": "A",
         "value": 4.0, "isActive": 1, "minsPlyd": 0},
    ]}}, "meta": {"success": True}}
    players, _ = fetch.parse_players(feed)
    by = {p.name: p for p in players}
    # club reference = 3rd-highest total (1100), floored at 900
    assert by["Everpresent"].minutes_prior == 1.0  # 1200/1100 capped
    assert by["Regular"].minutes_prior == 1.0
    assert 0.25 < by["Fringe"].minutes_prior < 0.32  # 300/1100
    assert by["Newbie"].minutes_prior == 0.0  # no data -> model falls back


def test_minutes_count_this_season() -> None:
    """UEFA's minutes start again every season: 180 after two matches is all of them."""
    def share(minutes: int, club: str, played: dict[int, int]) -> tuple[float, int]:
        feed = {"data": {"value": {"playerList": [
            {"id": str(i), "latinName": f"P{i}", "skill": 3, "tId": t, "value": 6.0, "minsPlyd": m}
            for i, (t, m) in enumerate([("10", 180), (club, minutes)], start=1)]}}}
        p = fetch.parse_players(feed, played)[0][1]
        return p.minutes_prior, p.club_matches

    assert share(180, "10", {10: 2}) == (1.0, 2)
    assert share(45, "10", {10: 2}) == (0.25, 2)
    assert share(0, "10", {10: 2}) == (0.0, 2)
    assert share(90, "20", {10: 2, 20: 1}) == (1.0, 1)  # his club has a match in hand
    assert share(180, "10", {10: 3}) == (1.0, 2)  # the feed is a matchday behind the results


def test_status_letters() -> None:
    def status(letter: str, **row: object) -> tuple[int, str]:
        feed = {"data": {"value": {"playerList": [
            {"id": "1", "latinName": "P", "skill": 3, "tId": "10", "value": 6.0, "pStatus": letter, **row}]}}}
        p = fetch.parse_players(feed)[0][0]
        return p.status_code, p.status_detail

    # in the eleven, on the bench, has played, club qualified
    assert {status(s) for s in ("", "P", "B", "W", "PQ")} == {(0, "")}
    assert status("I") == (1, "injured")
    assert status("D") == (1, "doubtful")
    assert status("S") == status("R") == (1, "suspended")
    assert status("NIS", isActive=0) == (2, "not in the squad")
    assert status("E") == (2, "eliminated")
    assert status("", isActive=0) == (2, "not active")


def test_parse_teams():
    teams = fetch.parse_teams(TEAMS)
    assert teams[52919].name == "Man City"
    assert teams[63405].code == "LASK"


def test_parse_fixtures():
    fixtures, teams, md_info = fetch.parse_fixtures(FIXTURES)
    assert len(fixtures) == 1
    f = fixtures[0]
    assert f.uefa_match_id == 2049558 and f.matchday == 1
    assert f.home_team_id == 52919 and f.away_team_id == 63405
    assert f.status == "upcoming" and f.kickoff is not None
    # feed says "18:45" (Zurich wall-clock, CEST = UTC+2 in September) -> 16:45 UTC
    assert f.kickoff.utcoffset().total_seconds() == 0
    assert (f.kickoff.hour, f.kickoff.minute) == (16, 45)
    assert teams[52919].name == "Man City"
    assert md_info[0].is_current and md_info[0].deadline is not None
    assert md_info[0].deadline.hour == 16  # "06:45 PM" Zurich -> 16:45 UTC
    assert fetch.current_matchday(md_info) == 1


def test_md_is_current_is_tri_state():
    # UEFA: 2 = played, 1 = the open matchday, 0 = future. Only 1 is current.
    feed = {"data": {"value": [
        {"mdId": 1, "mdIsCurrent": 2, "deadline": "09/10/26 06:45:00 PM", "match": []},
        {"mdId": 2, "mdIsCurrent": 1, "deadline": "10/13/26 06:45:00 PM", "match": []},
        {"mdId": 3, "mdIsCurrent": 0, "deadline": "10/20/26 06:45:00 PM", "match": []},
    ]}}
    _, _, md_info = fetch.parse_fixtures(feed)
    assert [m.is_current for m in md_info] == [False, True, False]
    assert fetch.current_matchday(md_info) == 2
