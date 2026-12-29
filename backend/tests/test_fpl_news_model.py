"""What the team news does to a start chance."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from fantasy.leagues.fpl import board as B
from fantasy.leagues.fpl import news_model as NM
from fantasy.leagues.fpl.news_read import Said
from fantasy.leagues.fpl.starts import Mate, why

AT = datetime(2026, 12, 29, 18, tzinfo=UTC)
TEAMS = [{"id": 1, "name": "Arsenal", "short_name": "ARS"}, {"id": 2, "name": "Man City", "short_name": "MCI"}]
NAMES = "Raya White Saliba Gabriel Calafiori Rice Odegaard Eze Madueke Trossard Havertz Saka".split()
ELEMENTS = [{"id": i, "team": 1, "first_name": f"F{i}", "second_name": n, "web_name": n, "minutes": 900}
            for i, n in enumerate(NAMES, start=1)]
DOC = {"clubs": {"ARS": [{"url": "https://a.example", "title": "Arsenal v Man City: predicted lineup", "at": "2026-12-29T09:00:00+00:00",
                          "text": f"Predicted lineup: {', '.join(NAMES[:11])}. Saka could be rested."}]}}


def heard() -> dict[int, Said]:
    return NM.listen(DOC, 18, AT, TEAMS, ELEMENTS, [{"h": 1, "a": 2}])


def test_in_the_predicted_lineup_goes_up_and_rested_goes_down() -> None:
    news = heard()
    assert (news[1].named, news[1].left_out) == (1, 0) and (news[12].named, news[12].left_out) == (0, 1)
    assert NM.chance(0.5, news[1]) > 0.6 and NM.chance(0.5, news[12]) < 0.35


def test_no_news_and_no_chance_stay_as_they_were() -> None:
    assert NM.chance(0.5, None) == NM.chance(0.5, Said()) == 0.5
    assert NM.chance(0.0, heard()[1]) == 0.0
    assert NM.listen(None, 18, AT, TEAMS, ELEMENTS, []) == {}


def test_a_doubt_keeps_his_doubt() -> None:
    ps, pa = B._after_news(0.9, 0.95, 0.5, heard()[1])
    assert 0.45 < ps * 0.5 <= 0.5 and ps <= pa <= 0.99
    assert B._after_news(0.9, 0.95, 0.5, None) == (0.9, 0.95)


def test_the_board_does_without_news_it_cant_read(capsys: pytest.CaptureFixture[str]) -> None:
    data = {"events": {"data": [{"id": 18, "deadline_time": "2026-12-29T18:00:00Z"}]}, "teams": TEAMS, "elements": ELEMENTS}
    assert B._heard(DOC, 18, data, [{"h": 1, "a": 2}])[1].named == 1
    assert B._heard(DOC, 19, data, []) == B._heard(None, 18, data, []) == {}
    assert B._heard({"clubs": {"ARS": [{"url": "x"}]}}, 18, data, []) == {} and "news skipped" in capsys.readouterr().out


def test_the_reason_counts_the_lineups() -> None:
    me = Mate("1", "Rice", {16: True, 17: True})
    assert why({}, me, [me], lineups=(3, 1)) == "Started each of the last 2 · in 3 of 4 predicted lineups"
    assert why({}, me, [me], lineups=(0, 1)).endswith("not in the one predicted lineup found")


def test_the_fit_finds_what_was_put_in() -> None:
    from fantasy.ml.news import learn, told

    r = np.random.default_rng(0)
    base, x = r.normal(size=20_000), r.normal(size=(20_000, 1))
    y = (r.random(20_000) < 1 / (1 + np.exp(-(base + 0.8 * x[:, 0])))).astype(float)
    w = learn(base, x, y, 3.0)
    assert w == pytest.approx([0.8, 0, 0], abs=0.06)
    assert told(base, x, w).mean() == pytest.approx(y.mean(), abs=0.01)


def test_the_app_and_the_fit_agree() -> None:
    from fantasy.ml.news import told

    w = np.array([*NM.WEIGHTS.values(), NM.INTERCEPT, NM.STRETCH])
    s = heard()[12]
    x = np.array([[s.features[k] for k in NM.WEIGHTS]])
    assert told(np.array([NM.log_odds(0.7)]), x, w)[0] == pytest.approx(NM.chance(0.7, s))
