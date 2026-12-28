"""The waiver plan: which claims to enter, in which order, and until when."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from fantasy.leagues.fpl import analysis as A
from fantasy.leagues.fpl import views
from fantasy.leagues.fpl.league import parse_ownership, parse_waivers
from fantasy.leagues.fpl.players import FplPlayer

SHAPE = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}


def _player(name: str, pos: str, pts: float, owner: str = "", *, later: float | None = None,
            season: float | None = None, rank: int = 100, ppg: float = 0, out: bool = False) -> FplPlayer:
    """`pts` next gameweek and, unless `later` says otherwise, in the five after it."""
    each = [pts, *[pts if later is None else later] * 5]
    return FplPlayer.from_row(SimpleNamespace(
        ext_id=name, name=name, team="ARS", primary_pos=pos, proj_points=pts, provider_rank=rank, vbd=0,
        injury_status="a", outlook="",
        raw={"owner": owner, "available": not owner, "ppg": ppg, "unavailable": out, "horizon_xpts": sum(each),
             "ros_xpts": sum(each) * 3 if season is None else season, "p_start": 0.9, "yc_to_ban": 4,
             "gws": [{"gw": 18 + i, "opp": "CHE (H)", "home": True, "fdr": 3, "xpts": x} for i, x in enumerate(each)]},
    ))


# one weak midfielder and one weak forward in a squad that starts them both
SQUAD = [_player(f"{pos}{i}", pos, 1.5 if (pos, i) in (("MID", 0), ("FWD", 0)) else 1 if i > 3 else 4, "7")
         for pos, n in SHAPE.items() for i in range(n)]


def _plan(*free: FplPlayer) -> list[tuple[str, str, bool]]:
    return [(c.in_.name, c.out.name, c.backup) for c in A.waiver_plan(SQUAD, free)]


def test_the_best_claim_comes_first_then_what_still_helps() -> None:
    plan = A.waiver_plan(SQUAD, [_player("Star", "FWD", 9), _player("Good", "MID", 7)])
    assert [c.in_.name for c in plan] == ["Star", "Good"]
    first, second = plan
    assert first.out is not second.out and not second.backup
    # each on top of the one before: together they add what both swaps add
    after = [p for p in SQUAD if p is not first.out and p is not second.out] + [first.in_, second.in_]
    assert first.gain + second.gain == pytest.approx(A.xi_value(after, "short") - A.xi_value(SQUAD, "short"))
    assert first.gain_all == pytest.approx(6 * first.gain)  # the same points in each of the six


def test_the_next_gameweek_decides_and_later_ones_only_break_near_ties() -> None:
    now = _player("Now", "FWD", 6, later=2, season=90)
    later = _player("Later", "FWD", 4, later=9, season=200)
    assert [name for name, _, _ in _plan(later, now)] == ["Now", "Later"]
    level = _player("Level, and better after", "FWD", 5.9, later=5, season=120)
    assert _plan(now, level)[0][0] == "Level, and better after"
    # nothing next gameweek is no claim, whatever comes later
    assert _plan(_player("Back in January", "FWD", 1, later=9, season=200)) == []


def test_a_better_season_isnt_given_up_for_one_good_gameweek() -> None:
    assert _plan(_player("One good fixture", "FWD", 8, later=0.1, season=8)) == []


def test_a_star_only_makes_room_for_someone_who_scores_more_a_game() -> None:
    def drops(ppg: float, out: bool = False) -> bool:
        star = _player("Star", "MID", 1, "7", ppg=ppg, rank=8, out=out)
        squad = [star if p.name == "MID0" else replace(p, ros=500) for p in SQUAD]
        new = _player("New", "MID", 7, ppg=4.3)
        found = [c.out.name for c in A.waiver_plan(squad, [new])]
        return found == ["Star"]

    assert drops(3.2)
    assert not drops(5.3)  # he's better than his projection
    assert not drops(3.2, out=True)  # hurt: worth more than it shows once he's back


def test_a_claim_that_only_helps_if_the_first_fails_is_a_backup() -> None:
    plan = _plan(_player("Keeper A", "GKP", 7), _player("Keeper B", "GKP", 6))
    assert [(name, backup) for name, _, backup in plan] == [("Keeper A", False), ("Keeper B", True)]
    assert plan[0][1] == plan[1][1]  # both drop the same keeper, so only one can go through


def test_a_swap_that_pays_off_later_is_named_apart_from_the_claims() -> None:
    def later(*free: FplPlayer) -> tuple[str, str] | None:
        c = A.for_later(SQUAD, free, A.waiver_plan(SQUAD, free))
        return (c.in_.name, c.out.name) if c else None

    runs_well = _player("Good run", "FWD", 2, later=7, season=150)
    assert _plan(runs_well) == []
    assert later(runs_well, _player("Now", "MID", 6, later=1)) == ("Good run", "FWD0")
    assert later(_player("Both", "FWD", 8, season=150)) is None  # the plan has him already
    assert later(_player("Barely", "FWD", 2, later=2.5, season=150)) is None


def test_nobody_is_claimed_or_dropped_for_nothing() -> None:
    assert _plan(_player("Same", "MID", 1)) == []
    crowd = [_player(f"New{i}", "MID", 6 + i / 10) for i in range(9)]
    plan = _plan(*crowd)
    assert len(plan) == 5 and len({name for name, _, _ in plan}) == 5
    assert all(drop in {p.name for p in SQUAD} for _, drop, _ in plan)


def _details(mode: str = "waivers") -> dict[str, Any]:
    return {"league": {"transaction_mode": mode},
            "league_entries": [{"entry_id": 7, "waiver_pick": 2}, {"entry_id": 8, "waiver_pick": 1}]}


EVENTS = {"next": 18, "data": [{"id": 18, "waivers_time": "2026-12-28T18:00:00Z",
                                "deadline_time": "2026-12-29T18:00:00Z"}]}


def test_the_order_and_deadline_come_from_fpls_public_pages() -> None:
    assert parse_waivers(_details(), EVENTS) == {
        "gw": 18, "order": ["8", "7"], "waivers_at": "2026-12-28T18:00:00Z", "deadline": "2026-12-29T18:00:00Z"}
    # the claims have run: the lineup still locks a day later
    assert parse_waivers(_details("free-agency"), EVENTS) == parse_waivers(_details(), EVENTS)
    assert parse_waivers(_details("finished"), EVENTS) is None
    assert parse_waivers(_details(), {"next": None}) is None


def test_someone_dropped_cant_be_added_once_the_claims_have_run() -> None:
    status = [{"element": 1, "owner": 7, "status": "o"}, {"element": 2, "owner": None, "status": "a"},
              {"element": 3, "owner": None, "status": "l"}]
    assert parse_ownership(_details("free-agency"), status) == ({1: 7}, {7: "", 8: ""}, {3})
    assert parse_ownership(_details(), status)[2] == set()  # until then he can be claimed


def test_an_old_gameweeks_deadline_isnt_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    board = views.Board(players=SQUAD, by_id={}, my_entry_id="7", lineup=[], league=None, entries=[])
    doc = parse_waivers(_details(), EVENTS)
    assert doc is not None
    monkeypatch.setattr(views, "get_document", lambda *_a: doc)
    plan = views.waiver_plan(board, [], views.waiver_times(None, board))  # type: ignore[arg-type]
    assert (plan.place, plan.managers) == (2, 2)
    assert plan.closes_at == datetime(2026, 12, 28, 18, tzinfo=UTC)
    doc["gw"] = 17
    assert views.waiver_times(None, board) is None  # type: ignore[arg-type]
    assert views.waiver_plan(board, [], None).closes_at is None


def test_the_optimizer_shows_the_lineup_with_the_pickups_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """While claims are open only the first is likely to work. Then every one
    that still adds something is yours to add."""
    free = [_player("Star", "FWD", 9), _player("Good", "MID", 7), _player("Also", "MID", 6)]
    board = views.Board(players=[*SQUAD, *free], by_id={p.ext_id: p for p in (*SQUAD, *free)}, my_entry_id="7",
                        lineup=[], league=None, entries=[])
    doc = parse_waivers(_details(), EVENTS)
    assert doc is not None
    monkeypatch.setattr(views, "load_board", lambda _s: board)
    monkeypatch.setattr(views, "get_document", lambda *_a: doc)

    def page(day: int) -> Any:
        return views.optimizer_page(None, "short", datetime(2026, 12, day, 19, tzinfo=UTC))  # type: ignore[arg-type]

    def came(lineup: Any) -> set[str]:
        return {r.player.name for r in lineup.rows if r.new}

    before, after = page(27), page(28)  # they close on the 28th at 18:00 UTC
    assert came(before.lineup) == came(after.lineup) == set() and len(before.lineup.rows) == 15
    assert before.lineup.points == after.lineup.points < before.lineup_after.points < after.lineup_after.points
    assert came(before.lineup_after) == {"Star"} and before.lineup_after.gone == ["FWD0"]
    assert came(after.lineup_after) == {"Star", "Good"} and set(after.lineup_after.gone) == {"FWD0", "MID4"}
    board.players = list(SQUAD)
    assert page(28).lineup_after is None


def test_a_pickup_that_adds_nothing_after_the_others_is_left_out() -> None:
    star, twin = _player("Star", "FWD", 9), _player("Twin", "MID", 7)
    [out_f, out_m] = [next(p for p in SQUAD if p.name == n) for n in ("FWD0", "MID0")]
    claims = [A.Claim(out_f, star, 5, 5), A.Claim(out_f, twin, 4, 4, backup=True), A.Claim(out_m, twin, 4, 4),
              A.Claim(out_m, _player("Late", "MID", 6), 3, 3)]  # MID0 has gone by then
    names = {p.name for p in A.with_pickups(SQUAD, claims)}
    assert {"Star", "Twin"} <= names and not {"FWD0", "MID0", "Late"} & names and len(names) == 15
