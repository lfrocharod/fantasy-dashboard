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


# ---- free transfers ----------------------------------------------------------------


@pytest.mark.parametrize(("squads", "left"), [
    ({1: "abcd", 2: "abcd"}, 2),  # matchday 1's changes are unlimited: nothing carries
    ({1: "abcd", 2: "abce"}, 1),
    ({1: "abcd", 2: "abcd", 3: "abcd"}, 3),  # one unused one carries
    ({1: "abcd", 2: "abcd", 3: "abcd", 4: "abcd"}, 3),  # never more than one
    ({1: "abcd", 2: "abce", 3: "abfg"}, 1),
    ({1: "abcd", 2: "wxyz", 3: "wxyz"}, 2),  # a wildcard, then nothing to carry
    ({1: "abcd", 2: "abcd", 3: "wxyz"}, 0),  # never below zero
    ({1: "abcd", 3: "abcd"}, 2),  # a matchday it never saw
    ({}, 2),
])
def test_free_transfers_are_counted_from_the_saved_squads(squads: dict[int, str], left: int) -> None:
    md = max(squads, default=5)
    assert transfers_left(squads, md, {m: (2, 1) for m in range(1, 9)}) == left


def test_a_matchday_can_give_more() -> None:
    assert transfers_left({7: "abcd", 8: "abce", 9: "abce"}, 9, {8: (2, 1), 9: (5, 1)}) == 6
