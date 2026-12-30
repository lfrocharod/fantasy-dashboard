from fantasy.leagues.ucl.model.captains import analyse_captains, armband
from fantasy.leagues.ucl.model.chips import chips_played, evaluate_chips
from fantasy.leagues.ucl.model.optimizer import OptPlayer


def _squad(scale=1.0):
    rows = []
    pid = 1
    for pos, n in [("GK", 2), ("DEF", 5), ("MID", 5), ("FWD", 3)]:
        for i in range(n):
            rows.append(
                OptPlayer(
                    player_id=pid, name=f"{pos}{i}", team=f"C{pid % 6}", club_id=pid % 6,
                    position=pos, price=5.0 + i, xpts=(6.0 - i * 0.8) * scale, owned=True,
                )
            )
            pid += 1
    return rows


def test_analyse_captains_picks_top_ev_and_differential():
    rows = [
        {"playerId": 1, "name": "Star", "team": "A", "position": "FWD",
         "xpts": 7.0, "xptsHigh": 12.0, "xptsLow": 3.0, "selectedPct": 60.0},
        {"playerId": 2, "name": "Punt", "team": "B", "position": "MID",
         "xpts": 5.0, "xptsHigh": 14.0, "xptsLow": 1.0, "selectedPct": 4.0},
        {"playerId": 3, "name": "Bench", "team": "C", "position": "DEF",
         "xpts": 0.0, "xptsHigh": 0.0, "xptsLow": 0.0, "selectedPct": 1.0},
    ]
    out = analyse_captains(rows)
    assert {c["playerId"] for c in out["candidates"]} == {1, 2}  # zero-xpts dropped
    assert out["safePick"]["playerId"] == 1
    assert out["differentialPick"]["playerId"] == 2  # low owned, huge ceiling
    rows[1]["xpts"] = 3.0  # under 65% of the best: a lottery ticket, not an option
    assert analyse_captains(rows)["differentialPick"] is None


def test_one_rule_for_who_is_captain() -> None:
    points = {1: 5.0, 2: 5.2, 3: 4.4}
    assert armband(points, points, (), 1) == 1  # yours stays when it's close
    assert armband(points, points, (), 3) == armband(points, points, ()) == 2
    assert armband(points, points, (3,), 1) == 3  # he plays first: another can still take over
    assert armband([1, 3], points, (), 2) == 1  # yours isn't in the eleven


def test_evaluate_chips_returns_per_md_and_recommendations():
    # weak owned squad; the pool has a much stronger set of distinct players
    squad_by_md = {6: _squad(1.0), 7: _squad(1.0), 8: _squad(1.0)}
    pool_by_md = {}
    for md in (6, 7, 8):
        extra = _squad(2.2)
        for j, p in enumerate(extra):
            p.player_id = 1000 + j
            p.club_id = 20 + (j % 6)
        pool_by_md[md] = extra
    out = evaluate_chips(squad_by_md, pool_by_md, start_md=6)
    assert [r["matchday"] for r in out["perMatchday"]] == [6, 7, 8]
    for r in out["perMatchday"]:
        assert r["limitless"] >= 0 and r["wildcard"] >= 0
        assert "benchBoost" not in r and "tripleCaptain" not in r
    assert set(out["recommend"]) == {"wildcard", "limitless"}
    # a squad this far below the pool -> Limitless should be recommended
    assert out["recommend"]["limitless"] is not None
    # a Wildcard squad is kept to matchday 8, so each one later is worth less
    kept = [r["wildcard"] for r in out["perMatchday"]]
    assert kept[0] > kept[1] > kept[2]
    # and never on Limitless's matchday: only one of the two can shape the team
    assert out["recommend"]["wildcard"]["matchday"] != out["recommend"]["limitless"]["matchday"]


def _stars(first_id, xpts, *, club=None):
    """A full squad's worth of players from other clubs, all projected `xpts`."""
    out = _squad()
    for j, p in enumerate(out):
        p.player_id, p.xpts, p.owned = first_id + j, xpts, False
        p.club_id = club if club is not None else 20 + j % 6
    return out


def test_a_wildcard_is_worth_the_matchdays_its_squad_lasts():
    # nothing to gain in MD7, a lot in MD8 — and in MD9 everyone picks a new squad
    squads = {md: _squad() for md in (7, 8, 9)}
    pools = {7: _stars(100, 1.0), 8: _stars(100, 12.0), 9: _stars(100, 12.0)}
    rows = {r["matchday"]: r for r in evaluate_chips(squads, pools, start_md=7)["perMatchday"]}
    assert set(rows) == {7, 8}  # no chip can be played in MD9
    # for one matchday Limitless does whatever a Wildcard does, without the budget
    assert 0 < rows[8]["wildcard"] <= rows[8]["limitless"]


def test_limitless_keeps_to_three_players_a_club():
    pool = {8: _stars(100, 20.0, club=30)}
    row = evaluate_chips({8: _squad()}, pool, start_md=8, free_transfers=0)["perMatchday"][0]
    # three stars, one of them captain, in for three of your own
    assert row["limitless"] < 4 * 20


def test_evaluate_chips_marks_used_chip_unavailable():
    squad_by_md = {3: _squad()}
    pool_by_md = {3: _squad()}
    out = evaluate_chips(squad_by_md, pool_by_md, start_md=3, used={"wildcard": 2})
    assert out["recommend"]["wildcard"] is None
    both = evaluate_chips(squad_by_md, pool_by_md, start_md=3, used={"wildcard": 2, "limitless": 1})
    assert both["perMatchday"] == [] and both["used"] == {"wildcard": 2, "limitless": 1}


def test_your_squads_show_which_chips_are_gone():
    def squad(new=0, base=0):  # `new` players swapped in, out of a set starting at `base`
        return [*range(new, 15), *range(base + 100, base + 100 + new)]

    first, limitless, rebuilt = squad(), squad(12), squad(12, base=50)
    # matchday 3 changes everything and matchday 4 goes back; matchday 5 changes everything and stays
    season = {2: first, 3: limitless, 4: squad(2, base=30), 5: rebuilt, 6: rebuilt}
    assert chips_played(season) == {"limitless": 3, "wildcard": 5}
    # matchday 5 only just played: it was the one chip left
    assert chips_played({md: s for md, s in season.items() if md < 6}) == {"limitless": 3, "wildcard": 5}
    # matchday 3 only just played: it could be either
    assert chips_played({2: first, 3: limitless}) == {}
    # five transfers, two of them paid for, are no chip; and in matchday 9 everyone may change everything
    assert chips_played({6: first, 7: squad(5), 8: squad(5)}) == {}
    assert chips_played({8: first, 9: limitless, 10: limitless}) == {}


def test_a_new_squad_may_cost_what_yours_is_worth_now():
    squads, pools = {8: _squad()}, {8: _stars(100, 9.0)}
    for p in pools[8]:
        p.price = 9.0  # too dear to field eleven of them

    def gain(budget):
        return evaluate_chips(squads, pools, start_md=8, budget=budget)["perMatchday"][0]["wildcard"]

    assert gain(110.0) > gain(100.0) > 0
