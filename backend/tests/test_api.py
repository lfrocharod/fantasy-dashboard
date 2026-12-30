"""API integration tests against a freshly migrated, demo-seeded database."""

from __future__ import annotations

import os
import time
import uuid
import warnings
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

import bcrypt
import psycopg
import pytest

pytestmark = pytest.mark.db

PAGES = [
    "/api/home",
    "/api/settings/ucl", "/api/settings/draft?sport=fpl", "/api/settings/draft?sport=nfl",
    "/api/settings/draft?sport=nba",
    "/api/ucl/overview", "/api/ucl/players", "/api/ucl/players?position=MID&maxPrice=8",
    "/api/ucl/teams", "/api/ucl/fixtures", "/api/ucl/optimizer", "/api/ucl/team",
    "/api/fpl/board", "/api/fpl/overview", "/api/fpl/teams", "/api/fpl/starts", "/api/fpl/fixtures",
    "/api/fpl/optimizer?horizon=short", "/api/fpl/optimizer?horizon=medium",
    "/api/fpl/optimizer?horizon=season", "/api/fpl/rivals", "/api/fpl/standings",
    "/api/fpl/trade?horizon=medium",
    "/api/nfl/overview", "/api/nfl/players", "/api/nfl/players?horizon=week&position=WR",
    "/api/nfl/teams", "/api/nfl/fixtures", "/api/nfl/optimizer", "/api/nfl/rivals",
    "/api/nfl/standings", "/api/nfl/standings?seeding=TOTAL_POINTS_SCORED", "/api/nfl/trade",
    "/api/draft/board?sport=nfl", "/api/freshness",
    "/api/nba/overview", "/api/nba/lineup", "/api/nba/players",
    "/api/nba/players?sort=ros&position=C&show=all", "/api/nba/players?sort=trend",
    "/api/nba/schedule", "/api/nba/standings", "/api/nba/rivals", "/api/nba/trade",
    "/api/nba/trade?rival=1",
]


def _reset_engine() -> None:
    from fantasy.core import database

    if database.engine.cache_info().currsize:
        database.engine().dispose()
    database.engine.cache_clear()
    database.session_factory.cache_clear()


@pytest.fixture(scope="session")
def demo_db(pg_server_url: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """One migrated + demo-seeded database for the whole session (~20 s)."""
    from fantasy import advice
    from fantasy.core import migrations
    from fantasy.demo.seed import seed

    def offline(rnd: int) -> None:
        raise AssertionError("the demo asked UEFA for points")

    name = f"fantasy_api_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(pg_server_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    url = urlunsplit(urlsplit(pg_server_url)._replace(path=f"/{name}"))
    saved = {k: os.environ.get(k) for k in ("DATABASE_URL", "FANTASY_CACHE_DIR")}
    os.environ["DATABASE_URL"] = url
    os.environ["FANTASY_CACHE_DIR"] = str(tmp_path_factory.mktemp("cache"))
    try:
        _reset_engine()
        migrations.upgrade("head")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(advice, "_from_uefa", offline)
            seed(url)
        yield url
    finally:
        _reset_engine()
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        with psycopg.connect(pg_server_url, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def client(demo_db: str, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    from fastapi.testclient import TestClient

    from fantasy.api.main import create_app

    monkeypatch.setenv("DATABASE_URL", demo_db)
    monkeypatch.setenv("SESSION_SECRET", "test-secret-test-secret-test-secret")
    monkeypatch.setenv("APP_PASSWORD_HASH", bcrypt.hashpw(b"letmein", bcrypt.gensalt(4)).decode())
    monkeypatch.setenv("COOKIE_SECURE", "0")
    monkeypatch.delenv("DEMO_MODE", raising=False)
    from fantasy.api.routers import auth

    monkeypatch.setattr(auth, "throttle", auth.LoginThrottle())
    _reset_engine()
    with TestClient(create_app()) as c:
        yield c
    _reset_engine()


def _login(client) -> None:  # type: ignore[no-untyped-def]
    r = client.post("/api/auth", json={"password": "letmein"})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("path", PAGES)
def test_every_page_renders(client, path: str) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    r = client.get(path)
    assert r.status_code == 200, r.text[:500]
    assert r.headers["cache-control"] == "no-store"


def test_pages_need_a_session(client) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/api/home").status_code == 401
    assert client.get("/api/session").json() == {"authenticated": False, "demo": False}
    assert client.post("/api/auth", json={"password": "nope"}).status_code == 401
    _login(client)
    assert client.get("/api/session").json()["authenticated"] is True
    assert client.get("/api/home").status_code == 200
    client.delete("/api/auth")
    assert client.get("/api/home").status_code == 401


def test_a_visit_renews_the_session(client) -> None:  # type: ignore[no-untyped-def]
    from fantasy.api import security

    day = 86_400

    def visit(age_days: float):  # type: ignore[no-untyped-def]
        client.cookies.clear()
        client.cookies.set(security.SESSION_COOKIE, security.create_session_token(time.time() - age_days * day))
        return client.get("/api/session")

    late = visit(29)
    assert late.json()["authenticated"] is True
    assert f"Max-Age={30 * day}" in late.headers["set-cookie"] and "HttpOnly" in late.headers["set-cookie"]
    fresh = late.cookies[security.SESSION_COOKIE]
    age = security.session_age(fresh)
    assert age is not None and age < 60
    assert "set-cookie" not in visit(0.5).headers  # once a day is enough
    gone = visit(31)
    assert gone.json()["authenticated"] is False and "set-cookie" not in gone.headers


def test_login_is_throttled(client, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    from fantasy.api.routers import auth

    monkeypatch.setattr(auth, "throttle", auth.LoginThrottle(limit=3, window_s=600))
    for _ in range(3):
        assert client.post("/api/auth", json={"password": "wrong"}).status_code == 401
    assert client.post("/api/auth", json={"password": "letmein"}).status_code == 429


def test_demo_mode_is_open_but_read_only(client, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("DEMO_MODE", "1")
    assert client.get("/api/home").status_code == 200
    assert client.post("/api/settings/ucl", json={"matchdayOverride": 3}).status_code == 403
    assert client.post("/api/draft/pick", json={"extId": "1"}).status_code == 403
    assert client.post("/api/fpl/squads").status_code == 403


def test_the_demo_has_a_matchday_behind_it_and_one_ahead(client) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    ucl = client.get("/api/ucl/overview").json()
    assert ucl["matchday"] == 2
    assert datetime.fromisoformat(ucl["deadlineIso"]) > datetime.now(UTC) + timedelta(days=6)
    starts = client.get("/api/ucl/starts").json()["squad"]
    assert any(p["startWhy"] != "No recent matches to go by" for p in starts)
    leagues = {x["league"]: x for x in client.get("/api/advice").json()["leagues"]}
    waiting, over = leagues["UCL"]["lineups"]
    assert (waiting["round"], waiting["gain"]) == (2, None)
    assert over["round"] == 1 and over["gain"] is not None
    assert leagues["FPL"]["lineups"][0]["you"] is None  # its gameweek hasn't begun


def test_the_demo_moves_its_dates_on(client, demo_db: str, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    from fantasy.demo import dates

    monkeypatch.setenv("DEMO_MODE", "1")

    def first_matches() -> list[datetime]:
        rows = client.get("/api/ucl/overview").json()
        return [datetime.fromisoformat(rows["deadlineIso"]), datetime.fromisoformat(rows["fixtures"][0]["kickoff"])]

    before = first_matches()
    client.get("/api/session")
    assert first_matches() == before  # nothing has passed yet

    def age(days: int) -> None:
        with psycopg.connect(demo_db) as c:
            c.execute("update leagues set deadline = deadline - make_interval(days => %s) where sport = 'ucl'", (days,))
            c.execute("update fixtures set kickoff = kickoff - make_interval(days => %s)", (days,))
            c.execute("""update documents set payload = payload || '{"waivers_at": "2026-01-01T10:00:00+00:00",
                         "deadline": "2026-01-02T10:00:00+00:00"}' where key = 'fpl.waivers'""")

    age(70)
    assert client.get("/api/session").json()["demo"] is True
    now = datetime.now(UTC)
    deadline, kickoff = first_matches()
    assert timedelta(days=7) <= deadline - now + timedelta(minutes=1) and deadline - now <= timedelta(days=14)
    assert kickoff - deadline == before[1] - before[0]
    assert deadline.weekday() == before[0].weekday()
    plan = client.get("/api/fpl/optimizer").json()["waivers"]
    closes = datetime.fromisoformat(plan["closesAt"])
    assert timedelta(0) < closes - now <= timedelta(days=2)
    assert datetime.fromisoformat(plan["deadline"]) - closes == timedelta(days=1)

    # anyone else's league stays as it is
    age(70)
    with psycopg.connect(demo_db) as c:
        c.execute("update leagues set name = 'Real' where sport = 'fpl'")
    aged = first_matches()
    client.get("/api/session")
    assert first_matches() == aged
    with psycopg.connect(demo_db) as c:
        c.execute("update leagues set name = %s where sport = 'fpl'", (dates.LEAGUE,))
    client.get("/api/session")
    assert first_matches()[0] > now


def _all_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every league's data is old, and nobody has confirmed the Champions League squad."""
    from datetime import timedelta

    from fantasy import home

    monkeypatch.setattr(home, "STALE", timedelta(0))
    monkeypatch.setattr(home, "STALE_AFTER", {})
    monkeypatch.setattr(home.ucl_team, "confirmed", lambda _s: False)


def test_home_warns_about_old_data_and_an_unconfirmed_squad(client, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    _all_stale(monkeypatch)
    _login(client)
    h = client.get("/api/home").json()
    texts = [a["text"] for a in h["alerts"]]
    assert any("data is" in t and "old" in t for t in texts)
    assert any("Check the Champions League squad" in t for t in texts)
    assert all(f["stale"] for f in h["freshness"])


def test_demo_home_hides_both(client, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    _all_stale(monkeypatch)
    monkeypatch.setenv("DEMO_MODE", "1")
    h = client.get("/api/home").json()
    texts = [a["text"] for a in h["alerts"]]
    assert not any("data is" in t and "old" in t for t in texts)
    assert not any("Check the Champions League squad" in t for t in texts)
    assert not any(f["stale"] for f in h["freshness"])


def test_home_ranks_alerts_by_urgency(client) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    h = client.get("/api/home").json()
    assert h["ucl"]["active"] and h["fpl"]["active"] and h["nfl"]["active"] and h["nba"]["active"]
    order = {"bad": 0, "warn": 1, "accent": 2}
    tones = [order[a["tone"]] for a in h["alerts"]]
    assert tones == sorted(tones)


def test_settings_round_trip(client) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    assert client.post("/api/settings/ucl", json={"matchdayOverride": 3}).status_code == 200
    assert client.get("/api/settings/ucl").json()["matchdayOverride"] == "3"
    assert client.post("/api/settings/ucl", json={"matchdayOverride": 0}).status_code == 200
    assert client.get("/api/settings/ucl").json()["matchdayOverride"] == ""
    bad = client.post("/api/settings/ucl", json={"modelParams": "{not json"})
    assert bad.status_code == 400


def test_fpl_trade_evaluation(client) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    lab = client.get("/api/fpl/trade").json()
    mine = lab["me"]["players"]
    rival = lab["rivals"][0]["players"]
    give = next(p for p in mine if p["pos"] == "MID")
    get = next(p for p in rival if p["pos"] == "MID")
    ev = client.post("/api/fpl/trade/evaluate", json={"give": [give["extId"]], "get": [get["extId"]]}).json()
    assert ev["balanced"] is True and ev["posGive"] == "MID" and ev["verdict"]
    lopsided = client.post(
        "/api/fpl/trade/evaluate", json={"give": [give["extId"]], "get": []}
    ).json()
    assert lopsided["balanced"] is False


def test_nba_catches_the_lineup_mistake(client) -> None:  # type: ignore[no-untyped-def]
    """The demo leaves an idle player in a UT slot and a playing one on the bench."""
    _login(client)
    o = client.get("/api/nba/overview").json()
    assert o["period"] == 4 and o["daysLeft"] == 5 and o["score"]["oppName"]
    assert not o["checklist"][0]["ok"] and o["checklist"][0]["text"].startswith("Tonight: start")
    lineup = client.get("/api/nba/lineup").json()
    assert lineup["todayStart"] and len(lineup["todayBench"]) <= len(lineup["todayStart"])
    assert lineup["days"][0]["date"] == o["todayDate"]
    ir = [r for r in o["roster"] if r["today"] == "IR"]
    assert len(ir) == 1 and ir[0]["player"]["slot"] == "IR"
    # one pickup per NBA game day: matchup 4 has seven, two already used
    m = o["moves"]
    assert (m["perDay"], m["gameDays"], m["limit"], m["used"], m["left"]) == (True, 7, 7, 2, 5)


def test_nba_pickup_plan_adds_points_and_home_agrees(client) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    o = client.get("/api/nba/overview").json()
    plan, moves = o["plan"], o["moves"]
    assert plan and 0 < len(plan["moves"]) <= (moves["left"] if moves["left"] is not None else 99)
    assert plan["after"] - plan["before"] == pytest.approx(sum(m["gain"] for m in plan["moves"]), abs=0.5)
    assert plan["winPct"] >= o["score"]["winPct"]
    assert [m["date"] for m in plan["moves"]] == sorted(m["date"] for m in plan["moves"])
    first = plan["moves"][0]
    assert any(first["add"]["name"] in c["text"] for c in o["checklist"])
    pickup = client.get("/api/home").json()["nba"]["pickup"]
    assert (pickup and pickup["name"]) == (first["add"]["name"] if first["date"] == o["todayDate"] else None)


def test_nba_trade_two_for_one_frees_a_spot(client) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    lab = client.get("/api/nba/trade").json()
    mine = lab["me"]["players"]
    theirs = lab["rivals"][0]["players"]
    ev = client.post("/api/nba/trade/evaluate", json={
        "give": [mine[-1]["extId"], mine[-2]["extId"]], "get": [theirs[0]["extId"]],
    }).json()
    assert any(m.startswith("add ") for m in ev["rosterMoves"]) and ev["verdict"]
    one_for_two = client.post("/api/nba/trade/evaluate", json={
        "give": [mine[-1]["extId"]], "get": [theirs[-1]["extId"], theirs[-2]["extId"]],
    }).json()
    assert any(m.startswith("drop ") for m in one_for_two["rosterMoves"])


def test_nba_setup_round_trip(client) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    body = {"sport": "nba", "leagueId": " 1727 ", "myTeamId": 4, "year": 2027}
    assert client.post("/api/settings/draft", json=body).status_code == 200
    cfg = client.get("/api/settings/draft?sport=nba").json()
    assert (cfg["leagueId"], cfg["myTeamId"], cfg["year"]) == ("1727", "4", "2027")
    assert cfg["hasCookies"] is False


def test_nfl_standings_seeding_toggle(client) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    h2h = client.get("/api/nfl/standings").json()
    pts = client.get("/api/nfl/standings?seeding=TOTAL_POINTS_SCORED").json()
    assert h2h["rule"] == "H2H_RECORD" and not h2h["byPoints"]
    assert pts["byPoints"] and pts["pace"] is not None
    assert [r["pf"] for r in pts["rows"]] == sorted((r["pf"] for r in pts["rows"]), reverse=True)


def test_draft_pick_tracker(client) -> None:  # type: ignore[no-untyped-def]
    _login(client)
    board = client.get("/api/draft/board?sport=nfl").json()
    ext = board["players"][0]["extId"]
    first = client.post("/api/draft/pick", json={"sport": "nfl", "extId": ext, "isMine": True}).json()
    assert first["overall"] == 1
    assert client.get("/api/draft/board?sport=nfl").json()["picks"][0]["isMine"] is True
    assert client.delete("/api/draft/pick?sport=nfl").json()["ok"] is True
    assert client.get("/api/draft/board?sport=nfl").json()["picks"] == []


def test_openapi_names_are_clean() -> None:
    """Every response model gets a plain, unique component name — a clash
    would surface in the generated client as `fantasy__api__schemas__…`."""
    from fantasy.api.main import create_app

    names = create_app().openapi()["components"]["schemas"]
    assert not [n for n in names if "__" in n or "-" in n]


def test_model_predictions_are_graded_and_reported(client, demo_db: str) -> None:  # type: ignore[no-untyped-def]
    from fantasy.core.db import DB

    _login(client)
    board = client.get("/api/fpl/board").json()
    ids = [p["extId"] for p in board["players"][:30]]
    db = DB(demo_db)
    try:
        # two played rounds: the learned model is closer to what happened
        for rnd in (3, 4):
            db.put_predictions("fpl", rnd, "ml", {e: 3.0 for e in ids})
            db.put_predictions("fpl", rnd, "structural", {e: 5.0 for e in ids})
            db.put_predictions("fpl", rnd, "fpl_ep", {e: 1.0 for e in ids})
            db.put_predictions("fpl", rnd, "shown", {e: 2.5 for e in ids})
        assert db.predictions("fpl", "ml", 4) == {4: {e: 3.0 for e in ids}}
        assert db.ungraded_rounds("fpl", 5) == [3, 4]
        assert db.grade_predictions("fpl", 3, {e: 2.0 for e in ids}) == 120
        db.grade_predictions("fpl", 4, {e: 4.0 for e in ids[:10]})  # the rest scored nothing
        assert db.ungraded_rounds("fpl", 5) == []
        # a graded round never changes again
        db.put_predictions("fpl", 3, "ml", {e: 9.0 for e in ids})

        check = client.get("/api/fpl/overview").json()["modelCheck"]
        assert [r["round"] for r in check] == [4, 3]
        gw3 = check[1]
        assert gw3 == {"round": 3, "n": 30, "shown": 0.5, "ml": 1.0, "structural": 3.0, "fplEp": 1.0}

        current = client.get("/api/fpl/overview").json()["nextGw"]
        db.put_predictions("fpl", current, "ml", {ids[0]: 7.5})
        players = {p["extId"]: p for p in client.get("/api/fpl/board").json()["players"]}
        assert players[ids[0]]["ml"] == 7.5 and players[ids[1]]["ml"] is None
    finally:
        with db.conn() as c:
            c.execute("delete from model_predictions")
        db.close()
