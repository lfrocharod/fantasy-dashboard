import pytest

from fantasy.leagues.ucl.model.optimizer import (
    OptPlayer,
    best_xi,
    captain_pick,
    optimise,
    transfers_left,
)


def _squad():
    # 2 GK, 5 DEF, 5 MID, 3 FWD with clearly-ranked xpts inside each position.
    rows = []
    pid = 1
    plan = [("GK", 2), ("DEF", 5), ("MID", 5), ("FWD", 3)]
    for pos, n in plan:
        for i in range(n):
            rows.append(
                OptPlayer(
                    player_id=pid, name=f"{pos}{i}", team=f"C{pid % 6}", club_id=pid % 6,
                    position=pos, price=5.0 + i, xpts=6.0 - i * 0.9, owned=True,
                )
            )
            pid += 1
    return rows


def test_best_xi_is_legal_and_size_11():
    starters, bench, formation, xi_xpts = best_xi(_squad())
    assert len(starters) == 11
    assert len(bench) == 4
    counts = {p.position: 0 for p in starters}
    for p in starters:
        counts[p.position] += 1
    assert counts["GK"] == 1
    assert 3 <= counts["DEF"] <= 5
    assert 2 <= counts["MID"] <= 5
    assert 1 <= counts["FWD"] <= 3
    assert counts["DEF"] + counts["MID"] + counts["FWD"] == 10
    assert xi_xpts > 0
    assert formation.count("-") == 2


def test_captain_is_highest_xpts_starter():
    starters, *_ = best_xi(_squad())
    cap, vice = captain_pick(starters)
    ranked = sorted(starters, key=lambda p: -p.xpts)
    assert cap == ranked[0].player_id
    assert vice == ranked[1].player_id


def test_transfer_planner_takes_obvious_upgrade():
    squad = _squad()
    # A cheap, clearly better MID free agent than our worst MID.
    worst_mid = min((p for p in squad if p.position == "MID"), key=lambda p: p.xpts)
    upgrade = OptPlayer(
        player_id=999, name="Superstar", team="C5", club_id=5, position="MID",
        price=worst_mid.price, xpts=worst_mid.xpts + 4.0,
    )
    out = optimise(squad, squad + [upgrade], matchday=5, bank=5.0, free_transfers=1, horizon=2)
    assert out["transfers"], "expected at least one transfer suggestion"
    first = out["transfers"][0]
    assert first["in"]["playerId"] == 999
    assert first["netGain"] > 0


def test_no_transfer_when_squad_already_optimal():
    squad = _squad()
    # Pool = just the squad, nothing better available.
    out = optimise(squad, list(squad), matchday=5, bank=0.0, free_transfers=1, horizon=2)
    assert out["transfers"] == []
    assert out["formation"]
    assert len(out["bestXI"]) == 11


# ---- free transfers, 2026/27 rules --------------------------------------------------

STAY = "abcdefghijklmno"
REBUILT = "zyxwvutsrqponml"


@pytest.mark.parametrize(("squads", "left"), [
    ({1: "abcd", 2: "abcd"}, 2),  # matchday 1's changes are unlimited: nothing carries
    ({1: "abcd", 2: "abce"}, 1),
    ({1: "abcd", 2: "abcd", 3: "abcd"}, 3),  # one unused one carries
    ({1: "abcd", 2: "abcd", 3: "abcd", 4: "abcd"}, 3),  # never more than one
    ({1: "abcd", 2: "abce", 3: "abfg"}, 1),
    ({1: "abcd", 2: "abcd", 3: "wxyz"}, 0),  # never below zero
    ({1: STAY, 2: STAY, 3: REBUILT, 4: REBUILT}, 2),  # a wildcard uses up the one carried
    ({1: STAY, 2: STAY, 3: REBUILT, 4: STAY}, 2),  # after Limitless the old squad is back, for free
    ({1: STAY, 2: STAY, 3: REBUILT, 4: STAY[:-1] + "z"}, 1),
])
def test_free_transfers_are_counted_from_the_saved_squads(squads: dict[int, str], left: int) -> None:
    assert transfers_left(squads, max(squads)) == (left, True)


@pytest.mark.parametrize(("matchday", "left"), [
    (1, 15), (2, 2), (3, 3), (8, 3),  # the league phase, using none
    (9, 15), (10, 2),  # play-offs
    (11, 15), (12, 3),  # round of 16
    (13, 5), (14, 3), (15, 5), (16, 3), (17, 5),  # nothing carries in the knockouts
])
def test_every_stage_has_its_own_number(matchday: int, left: int) -> None:
    assert transfers_left({md: STAY for md in range(1, matchday + 1)}, matchday) == (left, True)


def test_a_new_league_matchday_never_starts_below_two() -> None:
    for before in (STAY, "abcdefghijklmnz", REBUILT):
        assert transfers_left({1: STAY, 2: STAY, 3: before, 4: before}, 4)[0] >= 2


def test_changes_nobody_saw_before_a_deadline_count_for_that_matchday() -> None:
    """The laptop was off from three days before matchday 6 until after it: two
    changes turned up in the next squad."""
    squads = {5: STAY, 6: STAY, 7: STAY[:-2] + "yz"}
    assert transfers_left(squads, 7) == (1, True)  # matchday 6's squad is the one that played
    assert transfers_left(squads, 7, early=[6]) == (2, False)
    assert transfers_left({5: STAY, 6: STAY, 7: STAY}, 7, early=[6]) == (3, True)  # nothing changed at all


def test_a_missing_squad_is_an_estimate() -> None:
    assert transfers_left({1: STAY, 3: STAY}, 3) == (2, False)
    assert transfers_left({7: STAY}, 7) == (2, False)
    assert transfers_left({}, 7) == (2, False)


def test_the_number_in_uefas_app_wins() -> None:
    squads = {5: STAY, 6: STAY, 7: STAY[:-1] + "z"}
    assert transfers_left(squads, 7, early=[6], told=(7, 2, squads[7])) == (2, True)
    assert transfers_left(squads, 7, told=(7, 2, STAY)) == (1, True)  # one more made since
    squads[8] = squads[7]
    assert transfers_left(squads, 8, told=(7, 2, squads[7])) == (3, True)  # and it carries on
    assert transfers_left(squads, 8, told=(7, 0, squads[7])) == (2, True)


def test_an_early_match_counts_when_picking_the_eleven():
    """He can still go off for someone who plays on the last day, not the other way round."""
    squad = _squad()  # defenders 6.0 to 2.4, midfielders the same, forwards 6.0 to 4.2
    by_name = {p.name: p for p in squad}
    plain = optimise(squad, squad, matchday=5)
    assert plain["waiting"] == [] and plain["optimisedXpts"] == plain["highestXpts"]
    on_paper = {p["name"] for p in plain["bestXI"]}
    assert "DEF3" in on_paper and "DEF4" not in on_paper  # 3.3 and 2.4

    early = {by_name["DEF4"].player_id, by_name["FWD1"].player_id}
    out = optimise(squad, squad, matchday=5, early=early)
    assert "DEF4" in {p["name"] for p in out["bestXI"]} and len(out["bestXI"]) == 11
    assert out["waiting"] == ["DEF3"]
    # the totals stay what the players are projected for
    assert out["highestXpts"] == plain["optimisedXpts"]
    # 0.9 less for the defender and 0.9 less for the captain: 5.1 and the armband
    # can still move, or 6.0 on the last day
    assert next(p["name"] for p in out["bestXI"] if p["isCaptain"]) == "FWD1"
    assert out["optimisedXpts"] == pytest.approx(out["highestXpts"] - 1.8)
