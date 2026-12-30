from types import SimpleNamespace

from fantasy.leagues.draft.types import DraftRow
from fantasy.leagues.nfl import analysis as A
from fantasy.leagues.nfl import draft_board, espn
from fantasy.leagues.nfl.players import NflPlayer
from fantasy.leagues.nfl.season import (
    _matchup_rating,
    _vor,
    _weekly_projs,
    parse_league,
    parse_standings,
)


def _lg():
    return {
        "status": {"currentMatchupPeriod": 3},
        "settings": {
            "scheduleSettings": {"matchupPeriodCount": 15, "playoffTeamCount": 4},
            "rosterSettings": {"lineupSlotCounts": {"0": 1, "2": 2, "4": 2, "6": 1, "23": 1, "20": 6}},
        },
        "teams": [
            {"id": 8, "name": "Edelman MVP", "record": {"overall": {"wins": 2, "losses": 1, "pointsFor": 300}},
             "roster": {"entries": [
                 {"playerId": 111, "lineupSlotId": 2}, {"playerId": 222, "lineupSlotId": 20},
             ]}},
            {"id": 3, "name": "Rival", "record": {"overall": {"wins": 1, "losses": 2, "pointsFor": 250}},
             "roster": {"entries": [{"playerId": 333, "lineupSlotId": 0}]}},
        ],
        "schedule": [
            {"matchupPeriodId": 3, "home": {"teamId": 8, "totalPoints": 0},
             "away": {"teamId": 3, "totalPoints": 0}},
        ],
    }


def test_parse_league_week_playoffs_slots():
    L = parse_league(_lg())
    assert L["week"] == 3
    assert L["reg_weeks"] == 15
    assert L["playoff_weeks"] == [16, 17]
    assert L["slots"]["RB"] == 2 and L["slots"]["FLEX"] == 1
    assert L["owner_of"][111] == 8 and 333 in L["owner_of"]
    assert L["rosters"][8] == [111, 222]


def test_parse_standings_sorted_by_wins():
    st = parse_standings(_lg())
    assert st[0]["name"] == "Edelman MVP" and st[0]["wins"] == 2


def test_matchup_rating_easy_vs_generous_defence():
    # team id 15 is a generous rush defence in NFL_DEF (1.12)
    _opp, fdr_easy = _matchup_rating("MIA", uses_rush=True, sched_ids={"MIA": 15})
    _opp, fdr_hard = _matchup_rating("DEN", uses_rush=True, sched_ids={"DEN": 7})
    assert 1 <= fdr_easy <= fdr_hard <= 5


def test_weekly_projections_are_this_seasons():
    """ESPN lists last season's weeks under the same numbers: a QB who sat out
    last year's week 6 still has this year's projection for it."""
    stats = [
        {"seasonId": 2025, "statSourceId": 1, "statSplitTypeId": 1, "scoringPeriodId": 6, "appliedTotal": 0},
        {"seasonId": 2026, "statSourceId": 1, "statSplitTypeId": 1, "scoringPeriodId": 6, "appliedTotal": 21.4},
        {"seasonId": 2026, "statSourceId": 0, "statSplitTypeId": 1, "scoringPeriodId": 5, "appliedTotal": 16.2},
        {"seasonId": 2026, "statSourceId": 1, "statSplitTypeId": 0, "scoringPeriodId": 0, "appliedTotal": 241.7},
    ]
    assert _weekly_projs({"stats": stats}, 2026) == {6: 21.4}


def _qb(week_projs: dict[str, float] | None) -> NflPlayer:
    raw = {"weekProj": 21.4, "rosProj": 180.0, "matchups": [
        {"week": 6, "opp": "WSH", "home": True, "fdr": 5},
        {"week": 7, "opp": "LAR", "home": False, "fdr": 1},
    ]}
    if week_projs is not None:
        raw["weekProjs"] = week_projs
    return NflPlayer.from_row(SimpleNamespace(
        ext_id="1", name="QB", team="SF", primary_pos="QB", proj_points=21.4, vbd=0,
        ecr_rank=None, ecr_tier=None, raw=raw))


def test_espns_weekly_projection_is_not_nudged_again_for_the_matchup():
    qb = _qb({"6": 21.4, "7": 19.6})
    assert A.week_points(qb, 0) == 21.4 and A.week_points(qb, 1) == 19.6
    # without ESPN's weekly numbers the static matchup table still adjusts
    assert A.week_points(_qb(None), 0) == 21.4 * (1 + (3 - 5) * 0.05)


def test_vor_replacement_by_position():
    rows = [
        DraftRow(sport="nfl", ext_id=str(i), name=f"RB{i}", primary_pos="RB", positions=["RB"],
                 raw={"rosProj": 200 - i * 5})
        for i in range(20)
    ]
    _vor(rows, {"RB": 2, "FLEX": 1}, teams=10)
    assert rows[0].vbd > 0 and rows[-1].vbd < rows[0].vbd


def test_game_state_from_the_scoreboard():
    from fantasy.leagues.nfl.season import game_state

    assert game_state({"date": "2026-10-18T17:00Z", "status": {"type": {"state": "pre"}}})["left"] == 1.0
    mid = game_state({"status": {"type": {"state": "in"}, "period": 3, "clock": 450.0}})
    assert mid["state"] == "in" and mid["left"] == 0.375  # the 4th quarter + half the 3rd
    assert game_state({"status": {"type": {"state": "post"}}})["left"] == 0.0


def test_a_matchup_side_reads_espns_running_total():
    from fantasy.leagues.nfl.season import _side_points

    assert _side_points({"totalPoints": 0, "totalPointsLive": 87.46}) == 87.5
    assert _side_points({"totalPoints": 112.3}) == 112.3


def _starter(pid: str, proj: float, state: str, left: float) -> NflPlayer:
    raw = {"weekProj": proj, "slot": "WR", "matchups": [{"week": 6, "opp": "SF", "fdr": 3}],
           "weekProjs": {"6": proj}, "game": {"state": state, "left": left}}
    return NflPlayer.from_row(SimpleNamespace(
        ext_id=pid, name=pid, team="X", primary_pos="WR", proj_points=proj, vbd=0,
        ecr_rank=None, ecr_tier=None, raw=raw))


def test_the_win_chance_mid_week_counts_points_already_scored():
    """Up 100-80 with every one of your starters done and one of theirs (25
    projected) still to play: behind on the projection, but not by much."""
    mine = [_starter("a", 20, "post", 0.0), _starter("b", 20, "post", 0.0)]
    theirs = [_starter("c", 20, "post", 0.0), _starter("d", 25, "pre", 1.0)]
    chance = A.live_win_prob(100, 80, mine, theirs)
    assert 0 < chance < 50
    # with that starter halfway through his game, half his projection is left
    theirs[1].game_state, theirs[1].game_left = "in", 0.5
    assert A.live_win_prob(100, 80, mine, theirs) > 50
    # nothing left to play: the score decides it
    theirs[1].game_state = "post"
    assert A.live_win_prob(100, 80, mine, theirs) == 100


def test_floors_and_ceilings():
    def ranged(pos, proj):
        p = _starter("p", proj, "pre", 1.0)
        p.pos = pos
        return A.week_range(p)

    # a 16-point quarterback: one week in ten under 5.4, one in ten over 25.6
    assert ranged("QB", 16) == (5.4, 25.6)
    # a defence can end with nothing, and the more a player is projected for,
    # the narrower his range is next to it
    assert ranged("DST", 4)[0] == 0
    assert ranged("RB", 20)[1] / 20 < ranged("RB", 8)[1] / 8
    # nine starters don't all have their worst week at once
    team = [_starter(str(i), 12, "pre", 1.0) for i in range(9)]
    lo, hi = A.team_range(team)
    assert 9 * A.week_range(team[0])[0] < lo < 108 < hi < 9 * A.week_range(team[0])[1]


def test_the_draft_board_needs_only_espn(monkeypatch):
    def player(i, points, rank, team):
        return {"player": {"id": i, "fullName": f"P{i}", "defaultPositionId": 2, "eligibleSlots": [2],
                           "proTeamId": team, "draftRanksByRankType": {"PPR": {"rank": rank}},
                           "stats": [{"seasonId": 2026, "statSourceId": 1, "statSplitTypeId": 0,
                                      "appliedTotal": points}]}}

    monkeypatch.setattr(draft_board.espn_nfl, "fetch_players",
                        lambda _year: [player(1, 200, 9, 12), player(2, 200, 3, 28), player(3, 250, 5, 12)])
    schedule = {1: {"KC": ("WSH", True), "WSH": ("KC", False)}, 2: {"KC": ("LV", True)}, 3: {"WSH": ("LV", True)}}
    monkeypatch.setattr(draft_board, "_pro_schedule", lambda *_: schedule)
    rows = draft_board.build(2026, {"RB": 1}, 2)
    assert [(r.ext_id, r.provider_rank) for r in rows] == [("3", 5), ("2", 3), ("1", 9)]  # ties by ESPN's rank
    assert rows[1].bye_week == 2  # Washington, WAS in the player list and WSH in the schedule

    monkeypatch.setattr(draft_board, "_pro_schedule", lambda *_: 1 / 0)
    assert len(draft_board.build(2026, {"RB": 1}, 2)) == 3  # a board without byes still ranks


def test_totals_are_in_the_leagues_own_scoring():
    """ESPN's list is in its standard PPR scoring. This league gives its defences
    2 for a sack and 5 for a shutout, and its tight ends an extra half a catch."""
    league = {"settings": {"scoringSettings": {"scoringItems": [
        {"statId": 53, "points": 1.0, "pointsOverrides": {"6": 1.5}}, {"statId": 42, "points": 0.1},
        {"statId": 99, "points": 0.0, "pointsOverrides": {"16": 2.0}},
        {"statId": 89, "points": 0.0, "pointsOverrides": {"16": 5.0}}]}}}

    def player(pos, stats, total=1.0):
        return {"player": {"defaultPositionId": pos, "stats": [{"stats": stats, "appliedTotal": total}]}}

    players = [player(3, {"53": 5, "42": 60, "999": 7}), player(4, {"53": 5, "42": 60}),
               player(16, {"99": 3, "89": 0.5}), player(3, {}, 8.8)]
    espn.rescore(players, espn.scoring_rules(league))
    assert [round(p["player"]["stats"][0]["appliedTotal"], 2) for p in players] == [11.0, 13.5, 8.5, 8.8]
    espn.rescore(players, espn.scoring_rules({}))  # settings that didn't come: nothing changes
    assert players[2]["player"]["stats"][0]["appliedTotal"] == 8.5


def _roster(*players: tuple[str, str, float]) -> list[NflPlayer]:
    return [NflPlayer.from_row(SimpleNamespace(
        ext_id=i, name=i, team="X", primary_pos=pos, proj_points=pts, vbd=0, ecr_rank=None, ecr_tier=None,
        raw={"weekProj": pts, "matchups": [{"week": 6, "opp": "SF", "fdr": 3}], "weekProjs": {"6": pts}}))
        for i, pos, pts in players]


def test_every_kind_of_flex_slot_is_filled():
    roster = _roster(("qb1", "QB", 20), ("qb2", "QB", 17), ("rb1", "RB", 15), ("rb2", "RB", 9),
                     ("wr1", "WR", 14), ("te1", "TE", 8), ("te2", "TE", 7))
    lineup = A.optimal_lineup(roster, {"QB": 1, "RB": 1, "RB/WR": 1, "WR/TE": 1, "FLEX": 1, "OP": 1})
    assert [(s.slot, s.player.ext_id if s.player else None) for s in lineup.starters] == [
        ("QB", "qb1"), ("RB", "rb1"), ("RB/WR", "wr1"), ("WR/TE", "te1"), ("FLEX", "rb2"), ("OP", "qb2")]
