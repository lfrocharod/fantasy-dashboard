"""Reading a return date out of FPL's news (wording copied from the live feed)."""

from datetime import date

import pytest

from fantasy.leagues.fpl.availability import missed_gws, parse_return


@pytest.mark.parametrize(("news", "today", "expected"), [
    ("Thigh injury - Expected back 30 Dec", date(2026, 12, 27), date(2026, 12, 30)),
    ("Hamstring injury - Expected back 2 Jan", date(2026, 12, 27), date(2027, 1, 2)),
    ("Suspended until 2 Jan", date(2026, 12, 27), date(2027, 1, 2)),
    ("Ineligible to face parent club - Expected back 1 Jan", date(2026, 12, 27), date(2027, 1, 1)),
    ("Hamstring injury - Expected back 1 Feb", date(2026, 11, 3), date(2027, 2, 1)),
    # a date that has just passed stays in the past
    ("Concussion - Expected back 29 Dec", date(2027, 1, 2), date(2026, 12, 29)),
    ("Knee injury - Expected back 29 Feb", date(2028, 1, 10), date(2028, 2, 29)),
    ("Knee injury - Unknown return date", date(2026, 12, 27), None),
    ("Knock - 75% chance of playing", date(2026, 12, 27), None),
    ("Has joined Getafe on loan until 30 Jun", date(2026, 12, 27), None),
    ("", date(2026, 12, 27), None),
])
def test_parse_return(news, today, expected):
    assert parse_return(news, today) == expected


def test_missed_gameweeks_start_with_the_news():
    deadlines = {gw: date(2026, 12, gw) for gw in (1, 8, 15, 22)}
    el = {"status": "i", "news_added": "2026-12-10T09:00:00Z"}
    assert missed_gws(el, deadlines, {8: 90, 15: 0, 22: 0}) == {15, 22}
    # he has played since: the news is old
    assert missed_gws(el, deadlines, {8: 90, 15: 0, 22: 60}) == set()
    # fit again: only when the whole absence is in view
    el["status"] = "a"
    assert missed_gws(el, deadlines, {8: 90, 15: 0, 22: 0}) == {15, 22}
    assert missed_gws(el, deadlines, {22: 0}) == set()
    assert missed_gws({"status": "i", "news_added": None}, deadlines, {}) == set()
