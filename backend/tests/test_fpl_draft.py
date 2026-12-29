import httpx
import pytest

from fantasy.leagues.fpl.board import (
    _SCORING,
    _anchor,
    _anchor_fix_mult,
    _depth_bump,
    _every,
    _gw_projection,
    _p_start,
    _pos_fdr,
    _rank_pstart,
    _reaches,
    set_piece_takers,
)
from fantasy.leagues.fpl.league import parse_choices, parse_standings


def _el(**kw):
    base = {
        "id": 1, "status": "a", "chance_of_playing_next_round": None, "starts": 3, "minutes": 270,
        "expected_goals": 1.5, "expected_assists": 0.4, "saves": 0, "bps": 60,
        "defensive_contribution": 0, "draft_rank": 50, "web_name": "X",
    }
    base.update(kw)
    return base


def _proj(el, pos, own="ARS", opp="HUL", home=True, ps=0.9, pa=0.95):
    return _gw_projection(el, pos, _SCORING, own, opp, home, ps, pa)


def test_out_players_score_zero():
    assert _p_start(_el(status="i"), 3, [], 0.0, None, False) == (0.0, 0.0)
    assert _p_start(_el(status="s"), 3, [], 0.0, None, False) == (0.0, 0.0)


def test_nailed_starter_high_pstart():
    ps, pa = _p_start(_el(starts=3, minutes=270), 3, [90, 90, 90], 0.0, None, False)
    assert ps > 0.85 and pa >= ps


def test_new_signing_gets_role_prior_not_cameo_score():
    # elite draft_rank, barely any minutes, no recent data -> tentatively a
    # starter on pedigree (not written off as a bench body)
    ps, _pa = _p_start(_el(draft_rank=8, starts=0, minutes=26), 3, [], 0.0, None, False)
    assert ps >= 0.5


def test_deep_bench_stays_low_even_after_a_cameo():
    ps, _pa = _p_start(_el(draft_rank=450, starts=1, minutes=95), 3, [12, 0, 5], 0.0, None, False)
    assert ps < 0.5


def test_a_doubt_starts_less_often_than_his_chance_of_playing():
    fit, _ = _p_start(_el(), 3, [90, 90, 90], 0.0, None, False)
    share = [_p_start(_el(status="d", chance_of_playing_next_round=c), 3, [90, 90, 90], 0.0, None, False)[0] / fit
             for c in (100, 75, 50, 25, 0)]
    assert share == pytest.approx([1.0, 0.55, 0.28, 0.10, 0.0], abs=0.01)


def test_depth_bump_when_starter_ahead_is_injured():
    me = _el(id=2, draft_rank=441)
    ahead_out = _el(id=3, draft_rank=190, status="d", chance_of_playing_next_round=25)
    bump = _depth_bump(me, [me, ahead_out])
    assert bump > 0
    ps_no, _ = _p_start(me, 3, [], 0.0, None, False)
    ps_yes, _ = _p_start(me, 3, [], bump, None, False)
    assert ps_yes > ps_no


def test_role_override_forces_pstart():
    ps, _pa = _p_start(_el(starts=0, minutes=0, draft_rank=600), 3, [], 0.0, 0.85, False)
    assert ps >= 0.8


def test_rank_prior_monotonic():
    assert _rank_pstart(5) > _rank_pstart(120) > _rank_pstart(400)


def test_gw_projection_scales_with_fixture():
    easy = _proj(_el(), "FWD", opp="HUL", home=True)[0]
    hard = _proj(_el(), "FWD", opp="MCI", home=False)[0]
    assert easy > hard > 0


def test_strong_defence_clean_sheet_prob_high():
    _x1, cs_ars, _c1 = _proj(_el(), "DEF", own="ARS", opp="HUL", home=True)
    _x2, cs_hul, _c2 = _proj(_el(), "DEF", own="HUL", opp="MCI", home=False)
    assert cs_ars > 0.45 and cs_ars > cs_hul


def test_keeper_save_component():
    comp = _proj(_el(saves=12), "GKP", own="HUL", opp="MCI", home=False)[2]
    assert comp["saves"] > 0


def test_defcon_rewards_high_rate():
    lo = _proj(_el(defensive_contribution=6), "DEF")[2]["defcon"]
    hi = _proj(_el(defensive_contribution=40), "DEF")[2]["defcon"]
    assert hi > lo >= 0


def test_set_piece_takers_come_from_the_main_game() -> None:
    draft = [_el(id=1, code=11, team=1), _el(id=2, code=22, team=1, status="i"),
             _el(id=3, code=33, team=1), _el(id=4, code=44, team=2)]
    main = [  # other ids, same codes
        {"id": 90, "code": 11, "penalties_order": 2, "corners_and_indirect_freekicks_order": 1},
        {"id": 91, "code": 22, "penalties_order": 1, "direct_freekicks_order": 1},
        {"id": 92, "code": 33, "penalties_order": 3, "direct_freekicks_order": None},
        {"id": 93, "code": 44, "penalties_order": 1},
    ]
    # 22 is injured: the penalties pass to the next in line
    assert set_piece_takers(draft, main) == {1: "P,C", 4: "P"}
    assert set_piece_takers(draft, []) == {}


def test_penalties_are_counted_once() -> None:
    """A settled taker's expected goals include his penalties, so what the duty adds
    fades as he plays."""
    settled, new = {"minutes": 1400, "expected_goals": 7.0}, {"minutes": 60, "expected_goals": 0.0}

    def more(el: dict) -> float:
        return _proj(_el(**el, duties="P,C"), "FWD")[2]["goals"] - _proj(_el(**el), "FWD")[2]["goals"]

    assert 0 < more(settled) < 0.5 * more(new)


def test_every_way_of_scoring_counts_with_his_own_record() -> None:
    """Each thing FPL gives points for moves the number of the player who does it."""
    base = {"minutes": 1400, "starts": 16}

    def part(pos: str, key: str, **own: object) -> float:
        return _proj(_el(**{**base, **own}), pos)[2][key]

    assert part("DEF", "goals", expected_goals=3.0) > part("DEF", "goals", expected_goals=0.5) > 0
    assert part("MID", "assists", expected_assists=5.0) > part("MID", "assists", expected_assists=1.0) > 0
    assert part("DEF", "defcon", defensive_contribution=160) > part("DEF", "defcon", defensive_contribution=60) > 0
    assert part("MID", "bonus", bps=450) > part("MID", "bonus", bps=200) > 0
    assert part("GKP", "saves", saves=80) > part("GKP", "saves", saves=30) > 0
    assert part("MID", "discipline", yellow_cards=8) < part("MID", "discipline", yellow_cards=0) < 0
    assert part("FWD", "discipline", duties="P") < part("FWD", "discipline", duties="")  # he can miss one


def test_a_point_per_two_or_three_counts_full_ones_only() -> None:
    assert _every(1.42, 2) == pytest.approx(0.475, abs=0.005)  # one goal conceded costs nothing
    assert _every(3.0, 3) == pytest.approx(0.67, abs=0.01)
    assert _every(0.0, 2) == 0


def test_averaging_the_limit_is_a_coin_flip() -> None:
    assert 0.4 < _reaches(10.0, 10) < 0.6
    assert _reaches(5.0, 10) < 0.1 < _reaches(8.0, 10) < 0.35


def test_parse_standings_maps_names():
    det = {
        "league_entries": [
            {"id": 5, "entry_id": 900, "entry_name": "My FC",
             "player_first_name": "A", "player_last_name": "B"},
        ],
        "standings": [
            {"league_entry": 5, "rank": 1, "total": 12, "points_for": 300,
             "points_against": 250, "matches_won": 4, "matches_drawn": 0, "matches_lost": 1},
        ],
    }
    rows = parse_standings(det)
    assert rows[0]["name"] == "My FC" and rows[0]["entry_id"] == 900 and rows[0]["rank"] == 1


class _FakeClient:
    def get(self, url):
        class R:
            status_code = 200

            @staticmethod
            def raise_for_status():
                return None

            @staticmethod
            def json():
                return {"choices": [
                    {"index": 1, "round": 1, "pick": 1, "entry": 900,
                     "entry_name": "My FC", "element": 42},
                    {"index": 2, "round": 1, "pick": 2, "entry": 901,
                     "entry_name": "Rival", "element": None},
                ]}
        return R()


def test_parse_choices_skips_empty():
    picks = parse_choices(_FakeClient(), "1")
    assert len(picks) == 1 and picks[0]["player_ext_id"] == 42 and picks[0]["source"] == "fpl"


def test_pos_fdr_is_position_aware():
    # ARS: elite defence (0.56), strong attack (1.28). Away fixture.
    fwd = _pos_fdr("FWD", "ARS", is_home=False)
    gk = _pos_fdr("GKP", "ARS", is_home=False)
    dfd = _pos_fdr("DEF", "ARS", is_home=False)
    mid = _pos_fdr("MID", "ARS", is_home=False)
    # forward: hard to score on that back line
    assert fwd[0] >= 4 and fwd[2] == fwd[0]
    # keeper: their attack is strong-ish -> some clean-sheet risk, but the
    # attacking axis (which kills the forward) doesn't apply
    assert gk[2] == gk[1] and gk[2] < fwd[2]
    # defender sits between keeper and midfielder because of the set-piece upside
    assert gk[2] <= dfd[2] <= mid[2]

    # A leaky minnow (COV: attack 0.82, defence 1.18) at home -> green for attackers
    weak = _pos_fdr("FWD", "COV", is_home=True)
    assert weak[2] <= 2


def test_anchor_fix_mult_punishes_defenders_vs_strong_attacks():
    # a promoted-club DEF away at MCI (attack 1.42) should be marked well below
    # neutral; the same DEF at home to a minnow (COV) well above.
    hard = _anchor_fix_mult("DEF", "MCI", "HUL", is_home=False)
    easy = _anchor_fix_mult("DEF", "COV", "HUL", is_home=True)
    assert hard < 0.85
    assert easy > 1.15
    assert easy - hard > 0.4
    # keepers key entirely off the opponent's attack; forwards off its defence
    gk_hard = _anchor_fix_mult("GKP", "MCI", "HUL", is_home=False)
    fwd_vs_solid = _anchor_fix_mult("FWD", "ARS", "HUL", is_home=False)  # ARS D 0.56
    assert gk_hard < 0.85 and fwd_vs_solid < 0.9


def test_anchor_regresses_a_tiny_sample_and_respects_the_fixture():
    el = {"draft_rank": 240, "minutes": 250}  # deep squad DEF, real-ish minutes
    # 3 GW of an 8.0 ppg clean-sheet streak, away at a top attack
    hot_hard = _anchor(el, "DEF", ppg=8.0, frm=8.0, opp_code="MCI",
                       is_home=False, p_start=0.95, games=3, own_code="HUL")
    # same rate but a full season behind it and a soft home fixture
    seasoned_easy = _anchor(el, "DEF", ppg=8.0, frm=8.0, opp_code="COV",
                            is_home=True, p_start=0.95, games=20, own_code="HUL")
    assert hot_hard < 3.0 < seasoned_easy


def test_best_xi_can_field_two_midfielders():
    """FPL Draft's minimum is two midfielders (5-2-3 is legal): with five strong
    defenders, three strong forwards and weak midfielders, that's the best XI."""
    from types import SimpleNamespace

    from fantasy.leagues.fpl.analysis import best_xi
    from fantasy.leagues.fpl.players import FplPlayer

    def player(i: int, pos: str, pts: float) -> FplPlayer:
        return FplPlayer.from_row(SimpleNamespace(
            ext_id=str(i), name=f"P{i}", team="AAA", primary_pos=pos, proj_points=pts,
            provider_rank=None, vbd=0.0, injury_status="", outlook="", raw={}))

    squad = ([player(1, "GKP", 4), player(2, "GKP", 3)]
             + [player(10 + i, "DEF", 6) for i in range(5)]
             + [player(20 + i, "MID", 2) for i in range(5)]
             + [player(30 + i, "FWD", 7) for i in range(3)])
    xi = best_xi(squad)
    assert xi.formation == "5-2-3" and len(xi.xi) == 11


# ---- the live gameweek -------------------------------------------------------------


def _mock_client(handler, **kw) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), **kw)


def test_the_saved_login_is_never_read_or_sent(monkeypatch) -> None:
    from fantasy.leagues.draft.sync import config_for
    from fantasy.leagues.fpl import league

    class Settings:
        def get_settings(self, keys: list[str]) -> dict[str, str]:
            assert not [k for k in keys if "pl_profile" in k]
            return {}

    config_for(Settings(), "fpl")  # type: ignore[arg-type]
    with league._client() as c:
        assert not c.cookies and not [h for h in c.headers if "auth" in h]


def test_the_lineup_is_the_latest_fpl_shows() -> None:
    from fantasy.leagues.fpl.league import fetch_my_squad

    asked = []

    def handler(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path)
        if not req.url.path.endswith("/event/17"):
            return httpx.Response(404)  # GW18's deadline hasn't passed
        return httpx.Response(200, json={"picks": [{"element": 5, "position": 1}]})

    with _mock_client(handler) as c:
        assert [(p["element"], p["source"]) for p in fetch_my_squad(c, "9", 18)] == [(5, "event/17")]
    assert not [p for p in asked if "my-team" in p]


def test_a_classic_leagues_gameweek_ends_on_fpls_own_flag() -> None:
    from fantasy.leagues.draft.sync import _fpl_live_score, _gw_finished

    events = {"current": 6, "data": [{"id": 6, "finished": True}, {"id": 7, "finished": False}]}
    assert _gw_finished(events, 6) and not _gw_finished(events, 7)

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/event/6/live"
        return httpx.Response(200, json={"elements": {
            "1": {"stats": {"total_points": 6, "minutes": 90}},
            "2": {"stats": {"total_points": 2, "minutes": 90}},
        }})

    lineup = [{"element": 1, "slot": 1, "starter": True, "source": "event/6"},
              {"element": 2, "slot": 12, "starter": False, "source": "event/6"}]
    # a classic-scoring league has no head-to-head matches to say it's over
    with _mock_client(handler) as c:
        live = _fpl_live_score(c, 6, lineup, {"league_entries": [], "matches": []}, "900",
                               finished=True)
    assert live is not None
    assert (live["state"], live["secured"], live["lineupSource"]) == ("finished", 6, "event/6")
    assert [(p["element"], p["starter"]) for p in live["lineup"]] == [(1, True), (2, False)]


def test_a_match_is_over_at_the_final_whistle_not_when_the_bonus_is_in() -> None:
    from fantasy.leagues.draft.sync import _fpl_live_score
    from fantasy.leagues.fpl.board import match_over

    over = {"id": 1, "team_h": 1, "team_a": 2, "finished": False, "finished_provisional": True}
    later = {"id": 2, "team_h": 3, "team_a": 1, "finished": False, "finished_provisional": False}
    his = {"explain": [[[], 1]]}
    assert match_over(his, [over]) and not match_over({"explain": []}, [over])
    assert not match_over(his, [over, later])  # his club plays again this gameweek

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"fixtures": [over, {**later, "team_a": 4}], "elements": {
            "1": {"stats": {"total_points": 6, "minutes": 90}, "explain": [[[], 1]]},
            "2": {"stats": {"total_points": 0, "minutes": 0}, "explain": [[[], 1]]},
            "3": {"stats": {"total_points": 0, "minutes": 0}, "explain": [[[], 2]]},
        }})

    lineup = [{"element": i, "slot": i, "starter": True, "source": "event/6"} for i in (1, 2, 3)]
    with _mock_client(handler) as c:
        live = _fpl_live_score(c, 6, lineup, {}, "900")
    assert live is not None and live["state"] == "live"
    assert live["elements"] == {"1": [6, 90, 1], "2": [0, 0, 1], "3": [0, 0, 0]}


def test_only_a_gameweeks_own_lineup_is_kept_between_syncs() -> None:
    from fantasy.leagues.draft.sync import _kept_lineup

    doc = {"gw": 6, "lineupSource": "event/6",
           "lineup": [{"element": 1, "slot": 1, "starter": True}]}
    assert _kept_lineup(doc, 6) == [{"element": 1, "slot": 1, "starter": True, "source": "event/6"}]
    assert _kept_lineup(doc, 7) == []
    assert _kept_lineup({**doc, "lineupSource": "event/5"}, 6) == []  # a stand-in, not GW6's
