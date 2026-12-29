"""Confirmed XIs from UEFA's match centre: team sheets keyed by the same
player ids UEFA Fantasy uses."""

from types import SimpleNamespace

import httpx

from fantasy.leagues.ucl.sources.confirmed_xi import fetch_confirmed_xi, parse_lineups, roles
from fantasy.leagues.ucl.types import Player


def _side(start: range, bench: range) -> dict:
    return {
        "team": {"id": str(start[0] // 100)},
        "field": [{"player": {"id": str(i), "internationalName": f"Player {i}"}} for i in start],
        "bench": [{"player": {"id": str(i), "internationalName": f"Player {i}"}} for i in bench],
    }


def _sheet(status: str) -> dict:
    return {"lineupStatus": status,
            "homeTeam": _side(range(100, 111), range(111, 114)),
            "awayTeam": _side(range(200, 211), range(211, 213))}


def test_a_published_team_sheet_names_starters_and_bench() -> None:
    got = roles(parse_lineups(_sheet("TACTICAL_AVAILABLE")), [])
    assert sum(1 for v in got.values() if v == "start") == 22
    assert got[100] == "start" and got[111] == "bench" and got[212] == "bench"


def test_nothing_before_the_team_sheets_are_out() -> None:
    assert parse_lineups(_sheet("NOT_AVAILABLE")) == []
    short = _sheet("TACTICAL_AVAILABLE")
    short["awayTeam"]["field"] = short["awayTeam"]["field"][:3]  # not a full XI
    (home,) = parse_lineups(short)
    assert home.club == 1 and set(home.named) == set(range(100, 114))


def test_fetches_each_match_and_skips_one_that_fails() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        mid = req.url.path.split("/")[-2]
        if mid == "1":
            return httpx.Response(200, json=_sheet("TACTICAL_AVAILABLE"))
        if mid == "2":
            return httpx.Response(200, json=_sheet("NOT_AVAILABLE"))
        return httpx.Response(503)

    fixtures = [SimpleNamespace(uefa_match_id=i) for i in (1, 2, 3)]
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        got = fetch_confirmed_xi(fixtures, client=c, log=lambda _m: None)
    assert [(s.club, len(s.named)) for s in got] == [(1, 14), (2, 13)]


def _players(*ids: int, **names: int) -> list[Player]:
    return [Player(uefa_player_id=i, name=name, team_id=i // 100, position="DEF", price=5.0)
            for name, i in [*((f"Player {i}", i) for i in ids), *((n.replace("_", " "), i) for n, i in names.items())]]


def test_whoever_is_not_named_is_not_in_the_squad() -> None:
    sheets = parse_lineups(_sheet("TACTICAL_AVAILABLE"))
    got = roles(sheets, _players(*range(100, 116), *range(200, 210), 300))
    assert got[100] == "start" and got[113] == "bench" and got[114] == got[115] == "out"
    assert 300 not in got  # his club's line-up isn't out
    # one of club 2's starters isn't a player we know, so nobody there is written off
    assert roles(sheets, _players(*range(200, 210), 214)).get(214) is None


def test_a_player_with_another_id_is_found_by_his_name() -> None:
    sheet = _sheet("TACTICAL_AVAILABLE")
    sheet["homeTeam"]["field"][3]["player"]["internationalName"] = "José Ødin"
    got = roles(parse_lineups(sheet), _players(*(i for i in range(100, 116) if i != 103), Jose_Ødin=199))
    assert got[199] == "start" and got[114] == "out"
