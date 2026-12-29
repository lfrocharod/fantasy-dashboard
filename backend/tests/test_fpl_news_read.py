"""Reading what a club's articles say about its players."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from fantasy.leagues.fpl import news_read as R

DEADLINE = datetime(2026, 12, 29, 18, tzinfo=UTC)
SQUAD = [R.Man(str(i), first, second, web) for i, (first, second, web) in enumerate([
    ("David", "Raya Martín", "Raya"), ("Ben", "White", "White"), ("William", "Saliba", "Saliba"),
    ("Gabriel", "dos Santos Magalhães", "Gabriel"), ("Riccardo", "Calafiori", "Calafiori"),
    ("Declan", "Rice", "Rice"), ("Martin", "Ødegaard", "Ødegaard"), ("Bukayo", "Saka", "Saka"),
    ("Kai", "Havertz", "Havertz"), ("Jacob", "Murphy", "J.Murphy"), ("Alex", "Murphy", "A.Murphy")])]
ID = {m.web: m.id for m in SQUAD}


def article(text: str, hours: float = 10, url: str = "https://news.example/a", title: str = "") -> dict[str, str]:
    return {"url": url, "title": title, "text": text, "at": (DEADLINE - timedelta(hours=hours)).isoformat()}


def said(*articles: dict[str, str], web: str) -> dict[str, float]:
    f = R.read(articles, SQUAD, DEADLINE)[ID[web]]
    return {**f.features, "xi_in": f.named, "xi_not": f.left_out}


def test_a_predicted_lineup_says_who_is_in_and_who_isnt() -> None:
    a = article("Predicted lineup (4-2-3-1): Raya; White, Saliba, Gabriel, Calafiori; Rice, Odegaard; Murphy, Havertz. Subs: Saka.")
    assert said(a, web="Ødegaard")["xi_in"] > 0 == said(a, web="Ødegaard")["xi_not"]
    assert said(a, web="Saka")["xi_not"] > 0 == said(a, web="Saka")["xi_in"]


def test_a_few_names_are_no_lineup() -> None:
    r = said(article("The lineup had Raya, White and Rice in it."), web="Rice")
    assert r["xi_in"] == r["xi_not"] == r["lineups"] == 0


@pytest.mark.parametrize(("text", "web", "cue"), [
    ("Rice could be rested for this one.", "Rice", "rest"),
    ("Rice was dropped to the bench last time out.", "Rice", "rest"),
    ("Mikel Arteta may bring in Havertz instead of Saka.", "Saka", "rest"),
    ("Havertz is expected to start on Saturday.", "Havertz", "start"),
])
def test_what_stands_next_to_a_name(text: str, web: str, cue: str) -> None:
    assert said(article(text), web=web)[cue] > 0
    assert not any(said(article(text), web="Raya").values())


def test_a_list_shares_what_is_said_and_a_neighbour_doesnt() -> None:
    a = article("Saka, Rice and White were rested, while Havertz is expected to start.")
    assert all(said(a, web=w)["rest"] > 0 for w in ("Saka", "Rice", "White"))
    assert said(a, web="Havertz")["rest"] == 0 < said(a, web="Havertz")["start"]
    assert said(article("Saka was not rested."), web="Saka")["rest"] == 0
    assert said(article("A rest day for some, and training for Rice."), web="Rice")["rest"] == 0


def test_articles_about_another_match_or_a_copy_dont_count() -> None:
    xi = "Predicted lineup: Raya; White, Saliba, Gabriel, Calafiori; Rice, Odegaard; Saka, Murphy, Havertz."

    def raya(*a: dict[str, str]) -> int:
        return R.read(a, SQUAD, DEADLINE, 18, ["Man City"])[ID["Raya"]].named

    league = article(xi, title="Arsenal vs Manchester City: team news")
    assert raya(league) == 1
    assert raya(article(xi, title="Arsenal vs Bayern: team news")) == raya(article(xi)) == 0
    assert raya(article(xi, title="Arsenal v Manchester City, gameweek 3")) == 0
    assert raya(league, {**league, "url": "https://copy.example"}) == 1


def test_newer_articles_count_more() -> None:
    text = "Saka could be rested."
    assert said(article(text, 5), web="Saka")["rest"] > said(article(text, 60), web="Saka")["rest"]


def test_a_shared_surname_is_the_regulars_unless_the_first_name_says_otherwise() -> None:
    assert said(article("Murphy was rested."), web="J.Murphy")["rest"] > 0
    a = article("Alex Murphy was rested.")
    assert said(a, web="A.Murphy")["rest"] > 0 == said(a, web="J.Murphy")["rest"]


@pytest.mark.parametrize("a", [
    article("Saka was rested.", url="https://www.whoscored.com/x"),
    article("Saka was rested. Arsenal 2-0 Everton (FT)"),
    article("Confirmed lineup: Saka was rested."),
    article("Saka was rested.", url="https://a.example/predicted-lineup", title="Starting lineup for Arsenal"),
])
def test_a_page_that_may_know_the_result_isnt_read(a: dict[str, str]) -> None:
    assert not any(said(a, web="Saka").values())


def test_the_lineup_of_the_last_match_isnt_a_prediction() -> None:
    xi = "Raya; White, Saliba, Gabriel, Calafiori; Rice, Odegaard; Saka, Murphy, Havertz."
    assert said(article(f"The lineup that beat Everton: {xi}"), web="Raya")["xi_in"] == 0
    assert said(article(f"Predicted lineup: {xi}"), web="Raya")["xi_in"] == 1


def test_a_surname_that_is_a_team_mates_first_name() -> None:
    squad = [R.Man("1", "Daniel", "James", "James"), R.Man("2", "James", "Trafford", "Trafford")]
    r = R.read([article("James Trafford was rested.")], squad, DEADLINE)
    assert r["2"].features["rest"] > 0 == r["1"].features["rest"]
