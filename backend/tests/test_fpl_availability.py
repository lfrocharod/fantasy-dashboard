"""How long an FPL absence lasts: the news text, and what it does to the board."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

import httpx
import pytest

from fantasy.leagues.fpl import analysis as A
from fantasy.leagues.fpl import board
from fantasy.leagues.fpl.players import FplPlayer

NEXT_GW = 18
# weekly from Wed 30 Dec, so gameweek 19 is 6 Jan, 20 is 13 Jan …
FIRST_DAY = date(2026, 12, 30)


def _el(eid: int, team: int = 1, **kw):
    return {
        "id": eid, "web_name": f"P{eid}", "team": team, "element_type": 3, "status": "a",
        "news": "", "news_added": None, "chance_of_playing_next_round": None, "starts": 16,
        "minutes": 1400, "points_per_game": "6.0", "form": "6.0", "draft_rank": 5,
        "expected_goals": "7.0", "expected_assists": "5.0", "bps": 350, "total_points": 100, **kw,
    }


def _board(*els, minutes: dict[int, dict[int, int]] | None = None,
           gw17: list[dict] | None = None) -> dict[str, FplPlayer]:
    """Build the real board from FPL-shaped responses: two clubs, a match a
    week from gameweek 18 to 38. `minutes`: {element: {gw: minutes}}, 90 if unsaid.
    `gw17`: gameweek 17's matches, as its live feed lists them."""
    boot = {
        "teams": [{"id": 1, "short_name": "ARS"}, {"id": 2, "short_name": "AVL"}],
        "elements": list(els), "settings": {},
        "events": {"current": 17, "next": NEXT_GW, "data": [
            {"id": gw, "deadline_time": f"{FIRST_DAY + timedelta(weeks=gw - NEXT_GW)}T10:00:00Z"}
            for gw in range(1, 39)
        ]},
    }
    fixtures = [
        {"id": gw, "event": gw, "finished": False, "team_h": 1 + gw % 2, "team_a": 2 - gw % 2,
         "kickoff_time": f"{FIRST_DAY + timedelta(weeks=gw - NEXT_GW)}T15:00:00Z"}
        for gw in range(NEXT_GW, 39)
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/bootstrap-static"):
            return httpx.Response(200, json=boot)
        if path.endswith("/fixtures/"):
            return httpx.Response(200, json=fixtures)
        gw = int(path.split("/event/")[1].split("/")[0])
        live = {str(e["id"]): {"stats": {"minutes": (minutes or {}).get(e["id"], {}).get(gw, 90)}} for e in els}
        if gw == 17 and gw17:
            for e in els:
                live[str(e["id"])]["explain"] = [
                    [[], f["id"]] for f in gw17 if e["team"] in (f["team_h"], f["team_a"])]
        return httpx.Response(200, json={"elements": live, "fixtures": gw17 if gw == 17 and gw17 else []})

    client = lambda: httpx.Client(transport=httpx.MockTransport(handler))  # noqa: E731
    with mock.patch.object(board, "_client", client):
        rows = board.build(NEXT_GW, {}, 8, None)
    return {
        r.ext_id: FplPlayer.from_row(SimpleNamespace(
            ext_id=r.ext_id, name=r.name, team=r.team, primary_pos=r.primary_pos,
            proj_points=r.proj_points, provider_rank=r.provider_rank, vbd=r.vbd,
            injury_status=r.injury_status, outlook=r.outlook, raw=r.raw,
        ))
        for r in rows
    }


FIT = _el(1)


def _out(news: str, status: str = "i", added: str = "2026-12-26", **kw):
    return _el(2, 2, status=status, news=news, chance_of_playing_next_round=0,
               news_added=f"{added}T12:00:00Z", **kw)


def _xpts(p: FplPlayer) -> list[float]:
    return [g.xpts for g in p.gws]


def test_a_booking_only_means_a_ban_up_to_the_cut_off() -> None:
    """5 bookings in a club's first 19 matches, 10 in its first 32, 15 in the season."""
    to_ban = board.bookings_to_ban
    assert to_ban(4, 18) == to_ban(4, 19) == 1
    assert to_ban(4, 20) == 6  # a fifth no longer counts: 10 is next
    assert to_ban(5, 12) == 5 and to_ban(9, 32) == 1 and to_ban(9, 33) == 6
    assert to_ban(14, 38) == 1 and to_ban(15, 20) == 99
    b = _board(_el(1, yellow_cards=4), _el(2, yellow_cards=5))  # match 18 is next
    assert b["1"].susp_risk and not b["2"].susp_risk


def test_a_one_match_ban_costs_one_match():
    b = _board(FIT, _el(2, 2), _el(3, 2))
    banned = _board(FIT, _out("Suspended until 6 Jan", "s"), _el(3, 2))["2"]
    fit = b["2"]
    assert _xpts(banned)[0] == 0
    # full value from the day he's back, this window and the rest of the season
    assert _xpts(banned)[2:] == pytest.approx(_xpts(fit)[2:], rel=0.02)
    assert banned.ros == pytest.approx(fit.ros * 20 / 21, rel=0.03)
    assert banned.return_note == "back around 6 Jan" and not banned.return_assumed


def test_injured_scores_nothing_until_the_date_then_eases_back():
    fit = _xpts(_board(FIT, _el(2, 2))["2"])

    def share(news: str, added: str, minutes: dict[int, int]) -> list[float]:
        points = 100 - 6 * len(minutes)  # none in the matches he missed
        hurt = _board(FIT, _out(news, added=added, starts=14, minutes=1260, total_points=points),
                      minutes={2: minutes})["2"]
        return [h / f for h, f in zip(_xpts(hurt), fit, strict=True)]

    # out since gameweek 16, so four matches missed by the time he's back
    long = share("Hamstring injury - Expected back 13 Jan", "2026-12-14", {16: 0, 17: 0})
    assert long[:2] == [0, 0]
    assert long[2:] == pytest.approx([0.65, 0.75, 0.75, 0.80], abs=0.04)
    # hurt this week, back the next: nearly his old self
    short = share("Knock - Expected back 6 Jan", "2026-12-26", {})
    assert short[0] == 0 and short[1:3] == pytest.approx([0.80, 0.85], abs=0.04)


def test_matches_missed_injured_are_not_counted_as_benched():
    zeros = {2: {15: 0, 16: 0, 17: 0}}
    news = "Knee injury - Expected back 6 Jan"
    star = _out(news, added="2026-12-01", starts=12, minutes=1080)
    p = _board(FIT, star, minutes=zeros)["2"]
    assert p.fit_start > 0.7
    # nor on the day FPL clears him, before he has played again
    cleared = _el(2, 2, news_added="2026-12-08T12:00:00Z", starts=14, minutes=1260)
    p = _board(FIT, cleared, minutes=zeros)["2"]
    assert p.p_start > 0.45
    # a fit player who just isn't picked is still a bench player
    assert _board(FIT, _el(2, 2, starts=5, minutes=500), minutes=zeros)["2"].p_start <= 0.2


def test_no_date_is_a_labelled_assumption():
    p = _board(FIT, _out("Knee injury - Unknown return date"))["2"]
    assert _xpts(p) == [0] * 6  # six weeks
    assert p.ros > 0
    assert p.return_assumed and "we assume" in p.return_note and "10 Feb" in p.return_note
    p = _board(FIT, _out("Achilles injury - Unknown return date"))["2"]
    assert p.ros == 0 and p.return_assumed and "season" in p.return_note
    p = _board(FIT, _out("Has joined Getafe on loan until the end of the season", "u"))["2"]
    assert p.ros == 0 and not p.return_assumed


def test_a_doubt_is_about_this_week():
    fit = _xpts(_board(FIT, _el(2, 2))["2"])
    p = _board(FIT, _el(2, 2, status="d", news="Knock - 50% chance of playing",
                        chance_of_playing_next_round=50))["2"]
    share = [x / f for x, f in zip(_xpts(p), fit, strict=True)]
    # half a chance to play is a good quarter of his usual chance to start
    assert share[:3] == pytest.approx([0.28, 0.64, 0.82], abs=0.02) and share[-1] > 0.95


def test_the_understudy_gains_only_while_the_starter_is_out():
    kid = _el(3, 2, draft_rank=300, starts=2, minutes=200, points_per_game="2.0", form="2.0")
    mins = {3: {15: 0, 16: 20, 17: 90}}
    with_star = _xpts(_board(FIT, _el(2, 2), kid, minutes=mins)["3"])
    banned = _xpts(_board(FIT, _out("Suspended until 6 Jan", "s"), kid, minutes=mins)["3"])
    assert banned[0] > with_star[0]
    assert banned[1:] == with_star[1:]


def test_a_winter_return_date_is_not_long_term():
    # rank 25: elite, but only a top-12 player is worth stashing long-term
    def stash(news: str) -> bool:
        p = _board(FIT, _out(news, draft_rank=25))["2"]
        return bool(A.stash_candidates([p], set()))

    assert stash("Hamstring injury - Expected back 2 Jan")
    assert stash("Ankle injury - Expected back 16 Jan")
    assert not stash("Calf injury - Expected back 20 Feb")  # more than six weeks
    assert not stash("Knee injury - Unknown return date")


def test_a_rival_still_values_a_banned_star():
    p = _board(FIT, _out("Suspended until 6 Jan", "s"))["2"]
    assert A.neutral_value(p, "short") == 0
    fit = _board(FIT, _el(2, 2))["2"]
    assert A.neutral_value(p, "season") > 0.9 * A.neutral_value(fit, "season")


def test_a_match_still_to_come_isnt_a_game_on_the_bench() -> None:
    """Gameweek 17 is being played: Arsenal's match is over (its bonus points
    aren't in yet), Villa's hasn't started, so its feed has 0 minutes for all."""
    gw17 = [
        {"id": 170, "team_h": 1, "team_a": 3, "started": True, "finished": False, "finished_provisional": True},
        {"id": 171, "team_h": 4, "team_a": 2, "started": False, "finished": False, "finished_provisional": False},
    ]
    b = _board(_el(1), _el(2), _el(3, team=2), minutes={2: {17: 0}, 3: {17: 0}}, gw17=gw17)
    assert min(b["1"].p_start, b["3"].p_start) >= 0.93  # both regulars, the second judged on 15 and 16
    assert b["2"].p_start < 0.85  # left out of a match that was played
