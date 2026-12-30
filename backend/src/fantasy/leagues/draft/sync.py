"""FPL Draft + ESPN NFL sync: build the player board, then pull league state
(ownership, standings, schedule, your lineup, live scores).

    fantasy sync fpl | nfl                          # board + league sync
    fantasy draft-board --sport nfl --sync --loop 20  # draft night: poll ESPN picks
"""

from __future__ import annotations

import json
from typing import Any

from fantasy.config import Docs, Env
from fantasy.core.db import DB
from fantasy.core.joblog import reason
from fantasy.core.secretbox import decrypt
from fantasy.leagues.draft.types import DEFAULT_ROSTER


def _log(m: str) -> None:
    print(f"[draft] {m}", flush=True)


def config_for(db: DB, sport: str) -> dict:
    keys = [
        f"draft.{sport}.league_id", f"draft.{sport}.espn_s2", f"draft.{sport}.swid",
        f"draft.{sport}.my_team_id", f"draft.{sport}.teams", f"draft.{sport}.roster",
        f"draft.{sport}.scoring", f"draft.{sport}.year",
        # FPL Draft
        f"draft.{sport}.entry_id",
        f"draft.{sport}.role_overrides",
    ]
    s = db.get_settings(keys)
    return {k.split(".")[-1]: v for k, v in s.items()}


def _espn_cookies(cfg: dict, env: Env | None) -> tuple[str | None, str | None]:
    s2, swid = cfg.get("espn_s2"), cfg.get("swid")
    if not (s2 and swid):
        return None, None
    if env and env.web_crypto_key:
        try:
            return decrypt(s2), decrypt(swid)
        except Exception as e:  # noqa: BLE001
            _log(f"could not decrypt ESPN cookies: {reason(e)}")
            return None, None
    return s2, swid  # allow plaintext for local use


def sync_picks(db: DB, env: Env, sport: str, cfg: dict) -> int:
    if sport == "fpl":
        return _sync_fpl(db, env, cfg)

    if sport == "nfl":
        # in-season NFL: rosters + schedule + projections are all done inside
        # build_board when cookies are present, so there's nothing extra here
        # unless we're still pre-draft.
        from fantasy.leagues.nfl import espn_league

        s2, swid = _espn_cookies(cfg, env)
        lid = cfg.get("league_id")
        if not (s2 and swid and lid):
            _log("nfl sync skipped — set league_id + espn_s2 + swid in Settings")
            return 0
        year = int(cfg.get("year") or 2026)
        data = espn_league.fetch_league(year, lid, s2, swid)
        settings = espn_league.parse_settings(data)
        # detected league rules: settings feed the board build, the leagues row
        # feeds the UI
        db.set_setting("draft.nfl.roster", json.dumps(settings["roster"]))
        db.set_setting("draft.nfl.teams", str(settings["teams"]))
        db.set_setting("draft.nfl.scoring", settings["scoring"])
        db.upsert_league(
            "nfl", name=settings["name"] or "", scoring=settings["scoring"],
            roster=settings["roster"], n_teams=int(settings["teams"]),
        )
        # In-season, rosters come from mRoster (handled in build_board); the
        # draft_picks table isn't used.
        _log(f"nfl league synced · {settings['teams']} teams · {settings['scoring']}")
        return 0

    from fantasy.leagues.nfl import espn_league

    lid = cfg.get("league_id")
    s2, swid = cfg.get("espn_s2"), cfg.get("swid")
    if not (lid and s2 and swid and env.web_crypto_key):
        _log("league sync skipped — set league_id + espn_s2 + swid in Settings")
        return 0
    try:
        s2, swid = decrypt(s2), decrypt(swid)
    except Exception as e:  # noqa: BLE001
        _log(f"could not decrypt ESPN cookies: {reason(e)}")
        return 0
    year = int(cfg.get("year") or 2026)
    data = espn_league.fetch_league(year, lid, s2, swid)
    settings = espn_league.parse_settings(data)
    my_team = int(cfg["my_team_id"]) if cfg.get("my_team_id") else None
    picks = espn_league.parse_picks(data, my_team)
    db.replace_draft_picks(sport, picks)
    # persist detected roster rules so the board's VBD matches the real league
    db.set_setting(f"draft.{sport}.roster", json.dumps(settings["roster"]))
    db.set_setting(f"draft.{sport}.teams", str(settings["teams"]))
    db.set_setting(f"draft.{sport}.scoring", settings["scoring"])
    _log(f"synced {len(picks)} ESPN picks · {settings['teams']} teams · {settings['scoring']} · roster {settings['roster']}")
    return len(picks)


def _sync_fpl(db: DB, env: Env, cfg: dict) -> int:
    from fantasy.leagues.fpl.league import (
        _client,
        fetch_gw_lineup,
        fetch_my_squad,
        league_details,
        parse_choices,
        parse_standings,
        parse_waivers,
    )

    league_id = cfg.get("league_id")
    if not league_id:
        _log("fpl sync skipped — set draft.fpl.league_id in Settings")
        return 0
    entry_id = cfg.get("entry_id")
    with _client() as c:
        # draft.premierleague.com increasingly wants a live session cookie even
        # for the "public" league endpoints. A stale/expired token must NOT sink
        # the whole FPL refresh — the player board + projections already built
        # fine before this. Fall back to whatever's stored and carry on.
        try:
            det = league_details(c, league_id)
            standings = parse_standings(det)
        except Exception as e:  # noqa: BLE001
            _log(f"fpl standings: keeping stored ({type(e).__name__})")
            det = {}
            standings = []
        try:
            picks = parse_choices(c, league_id)
        except Exception as e:  # noqa: BLE001
            _log(f"fpl draft board: keeping stored ({type(e).__name__})")
            picks = []
        my_ids: list[int] = []
        my_lineup: list[dict] = []
        events: dict = {}
        if entry_id:
            try:
                events = _bootstrap_events()
                next_gw = events.get("next") or events.get("current") or 1
                my_lineup = fetch_my_squad(c, entry_id, next_gw)
                my_ids = [p["element"] for p in my_lineup]
                if my_lineup:
                    src = my_lineup[0].get("source", "?")
                    _log(f"fpl lineup: {len(my_ids)} picks from {src}")
            except Exception as e:  # noqa: BLE001
                _log(f"fpl my-squad skipped: {reason(e)}")
    for p in picks:
        p["is_mine"] = str(p.get("team_id")) == str(entry_id)
    if picks:  # never wipe a good stored board with an empty pull
        db.replace_draft_picks("fpl", picks, source="fpl")
    if standings:
        db.replace_league_entries("fpl", [
            {
                "entry_id": r.get("entry_id"), "name": r.get("name"),
                "is_mine": str(r.get("entry_id")) == str(entry_id),
                "rank": r.get("rank"), "total": r.get("total"),
                "points_for": r.get("points_for"), "points_against": r.get("points_against"),
                "wins": r.get("w"), "draws": r.get("d"), "losses": r.get("l"),
            }
            for r in standings
        ])
    # H2H schedule (which manager you face each gameweek)
    le_name = {}
    le_entry = {}
    for e in det.get("league_entries", []):
        nm = (e.get("entry_name")
              or f"{e.get('player_first_name','')} {e.get('player_last_name','')}".strip())
        le_name[e["id"]] = nm
        le_entry[e["id"]] = e.get("entry_id")
    sched = [{
        "event": m.get("event"),
        "home": le_name.get(m.get("league_entry_1"), ""),
        "away": le_name.get(m.get("league_entry_2"), ""),
        "home_entry": le_entry.get(m.get("league_entry_1")),
        "away_entry": le_entry.get(m.get("league_entry_2")),
        "home_pts": m.get("league_entry_1_points"),
        "away_pts": m.get("league_entry_2_points"),
        "finished": bool(m.get("finished")),
    } for m in det.get("matches", []) if m.get("event")]
    if sched:
        db.replace_matchups("fpl", [
            {
                "round": m["event"], "home_entry": m["home_entry"], "away_entry": m["away_entry"],
                "home_name": m["home"], "away_name": m["away"], "home_points": m["home_pts"],
                "away_points": m["away_pts"], "finished": m["finished"],
            }
            for m in sched
        ])
    if det.get("league", {}).get("scoring"):
        db.upsert_league("fpl", scoring=det["league"]["scoring"],
                         name=str(det["league"].get("name") or ""))
    if my_ids:
        src = my_lineup[0].get("source", "?") if my_lineup else ""
        # Draft has no captaincy: the API's captain/vice flags are vestigial.
        db.replace_my_lineup("fpl", [
            {"ext_id": p["element"], "position": p["slot"], "starter": p["starter"],
             "source": src}
            for p in my_lineup
        ])
    if det.get("league_entries"):
        n = len(det["league_entries"])
        db.set_setting("draft.fpl.teams", str(n))  # the board's VBD baseline
        db.upsert_league("fpl", n_teams=n)

    if det and events:  # else keep the last ones: the page checks their gameweek
        db.put_document(Docs.FPL_WAIVERS, parse_waivers(det, events))

    # Live gameweek: per-player points + your H2H matchup score for the current
    # GW, from its first kickoff until the next one's. The web FPL page turns
    # this into the same secured / projected-finish / auto-sub view the CL
    # overview has. It's scored with the lineup fielded for that gameweek:
    # `my_lineup` can be an older one, until FPL shows it.
    live = None
    try:
        if entry_id and my_lineup:
            events = events or _bootstrap_events()
            cur_gw = events.get("current")
            if cur_gw:
                gw = int(cur_gw)
                # a fresh client: the one above closed with its `with` block
                with _client() as c:
                    lineup = (fetch_gw_lineup(c, entry_id, gw)
                              or _kept_lineup(db.get_document(Docs.FPL_LIVE), gw)
                              or my_lineup)
                    live = _fpl_live_score(c, gw, lineup, det, entry_id,
                                           finished=_gw_finished(events, gw))
    except Exception as e:  # noqa: BLE001
        _log(f"fpl live skipped: {reason(e)}")
    db.put_document(Docs.FPL_LIVE, live)
    if live:
        _log(f"fpl live: GW{live['gw']} {live['state']} — {live['secured']} pts banked, "
             f"{live['played']}/{live['starters']} started, XI from {live['lineupSource']}")

    _log(f"fpl: {len(picks)} draft picks · {len(standings)} standings rows · "
         f"{len(my_ids)} in your squad")
    return 0


def _fpl_live_score(c, gw: int, lineup: list[dict], det: dict, entry_id, *,
                    finished: bool = False) -> dict | None:
    """Per-player live points for the user's squad this GW plus the H2H matchup
    score. Returns None if nobody has kicked off yet (caller clears the value).
    `finished` is FPL's own flag for the gameweek; an H2H league's matchup
    carries one too, but a classic league has no matchups to read it from."""
    from fantasy.leagues.fpl.board import match_over
    from fantasy.leagues.fpl.league import _get

    feed = _get(c, f"event/{gw}/live")
    els, fixtures = feed.get("elements", {}), feed.get("fixtures") or []
    items = els if isinstance(els, dict) else {str(e.get("id")): e for e in els}

    def stat(eid) -> tuple[int, int]:
        st = ((items.get(str(eid)) or {}).get("stats")) or {}
        return int(st.get("total_points") or 0), int(st.get("minutes") or 0)

    elements: dict[str, list[int]] = {}  # [points, minutes, 1 once his match is over]
    starters = [p for p in lineup if p.get("starter")]
    secured = played = 0
    any_minutes = False
    for p in lineup:
        pts, mins = stat(p["element"])
        elements[str(p["element"])] = [
            pts, mins, int(match_over(items.get(str(p["element"])) or {}, fixtures))]
        if p.get("starter"):
            secured += pts  # draft scores every starter once — no captain
            if mins > 0:
                played += 1
                any_minutes = True
    if not any_minutes:
        return None

    # H2H matchup score for this GW (live points update in league_details)
    le_entry = {e["id"]: e.get("entry_id") for e in det.get("league_entries", [])}
    le_name = {
        e["id"]: (e.get("entry_name")
                  or f"{e.get('player_first_name', '')} {e.get('player_last_name', '')}".strip())
        for e in det.get("league_entries", [])
    }
    my_pts = opp_pts = None
    opp_name = None
    for m in det.get("matches", []):
        if m.get("event") != gw:
            continue
        h, a = m.get("league_entry_1"), m.get("league_entry_2")
        if str(le_entry.get(h)) == str(entry_id):
            my_pts, opp_pts, opp_name = m.get("league_entry_1_points"), m.get("league_entry_2_points"), le_name.get(a)
        elif str(le_entry.get(a)) == str(entry_id):
            my_pts, opp_pts, opp_name = m.get("league_entry_2_points"), m.get("league_entry_1_points"), le_name.get(h)
        else:
            continue
        finished = finished or bool(m.get("finished"))
        break

    return {
        "gw": gw, "state": "finished" if finished else "live",
        "secured": secured, "played": played, "starters": len(starters),
        "elements": elements,
        "lineup": [{"element": p["element"], "slot": p["slot"], "starter": p["starter"]}
                   for p in lineup],
        "lineupSource": lineup[0].get("source") if lineup else None,
        "myPoints": my_pts, "oppPoints": opp_pts, "oppName": opp_name,
    }


def _gw_finished(events: dict, gw: int) -> bool:
    """FPL's flag on the bootstrap event: every match played, bonus confirmed."""
    return any(int(e.get("id") or 0) == gw and bool(e.get("finished"))
               for e in events.get("data") or [])


def _kept_lineup(doc: Any, gw: int) -> list[dict]:
    """The lineup an earlier sync read for gameweek `gw` itself, if one did."""
    if not isinstance(doc, dict) or doc.get("gw") != gw or doc.get("lineupSource") != f"event/{gw}":
        return []
    return [{**p, "source": f"event/{gw}"} for p in doc.get("lineup") or []]


def _bootstrap_events() -> dict:  # pragma: no cover - network
    # its own client: a request carrying an expired login can be refused
    from fantasy.leagues.fpl.board import bootstrap

    return bootstrap().get("events", {}) or {}


def build_board(db: DB, sport: str, cfg: dict, env: Env | None = None) -> None:
    if sport == "nfl":
        year = int(cfg.get("year") or 2026)
        s2, swid = _espn_cookies(cfg, env)
        lid = cfg.get("league_id")
        # In-season if we can reach the league; otherwise the pre-draft board.
        if s2 and swid and lid:
            from fantasy.leagues.nfl import season as nfl_season

            _log(f"building nfl IN-SEASON board · {year}")
            rows, meta = nfl_season.build(
                year, lid, s2, swid,
                int(cfg["my_team_id"]) if cfg.get("my_team_id") else None,
            )
            db.replace_draft_players(sport, rows)
            _store_nfl_league(db, meta, rows, cfg.get("my_team_id"))
            _log(f"wrote {len(rows)} players · week {meta['week']} · "
                 f"{len(meta['my_roster'])} on your roster · "
                 f"playoffs weeks {meta['playoff_weeks']} · seeding {meta['seeding_rule']}")
            return

        from fantasy.leagues.nfl import draft_board as nfl

        roster = json.loads(cfg["roster"]) if cfg.get("roster") else dict(DEFAULT_ROSTER)
        teams = int(cfg.get("teams") or 12)
        _log(f"building nfl DRAFT board · {year} · {teams} teams")
        rows = nfl.build(year, roster, teams)
        db.replace_draft_players(sport, rows)
        _log(f"wrote {len(rows)} players")
        return

    if sport == "fpl":
        from fantasy.leagues.draft.types import FPL_ROSTER
        from fantasy.leagues.fpl import news, start_record, starts
        from fantasy.leagues.fpl.board import bootstrap, build

        data = bootstrap()
        next_gw = _next_gw(data)
        # the learned model first, where it can run: the board uses the numbers
        # it stored, whichever machine that was on
        _fpl_model(db, data, next_gw)
        roster = json.loads(cfg["roster"]) if cfg.get("roster") else dict(FPL_ROSTER)
        teams = int(cfg.get("teams") or 8)
        league_id = cfg.get("league_id")
        try:
            overrides = json.loads(cfg["role_overrides"]) if cfg.get("role_overrides") else {}
        except (ValueError, TypeError):
            overrides = {}
        _log(f"building fpl board · GW{next_gw} · {teams} teams · {'league linked' if league_id else 'no league set'}"
             + (f" · {len(overrides)} role overrides" if overrides else ""))
        rows = build(next_gw, roster, teams, league_id, role_overrides=overrides,
                     learned=db.predictions("fpl", "ml", next_gw), news=news.kept(db, data, next_gw))
        kept = starts.remember(db.get_document(Docs.FPL_STARTS), next_gw,
                               {r.ext_id: r.raw["p_start"] for r in rows})
        db.put_document(Docs.FPL_STARTS, kept)
        over = {int(e["id"]) for e in data.get("events", {}).get("data") or [] if e.get("finished")}
        db.put_document(Docs.FPL_START_RECORD, start_record.update(
            db.get_document(Docs.FPL_START_RECORD), kept, over,
            (start_record.Outcome(r.ext_id, r.name, r.team, r.primary_pos == "GKP", r.raw.get("started", ())) for r in rows)))
        if (was := starts.before(kept, next_gw)) is not None:
            for r in rows:
                r.raw["start_was"] = was.get(r.ext_id, 0.0)
        if league_id and not any(r.owner for r in rows):
            _keep_owners(db, rows)
        db.replace_draft_players(sport, rows)
        db.upsert_league("fpl", current_round=next_gw)
        # kept per gameweek, to be graded: the board's own model, and the number
        # shown, which the live panel uses for a starter still to play
        db.put_predictions("fpl", next_gw, "structural", {r.ext_id: r.raw["own_next"] for r in rows})
        db.put_predictions("fpl", next_gw, "shown", {r.ext_id: r.proj_points for r in rows})
        _grade_fpl(db, data, next_gw)
        _log(f"wrote {len(rows)} players · {sum(1 for r in rows if r.owner)} owned in league · "
             f"{sum(1 for r in rows if r.available)} free agents")
        return

    _log(f"{sport} adapter not implemented yet")


def _keep_owners(db: DB, rows: list) -> None:
    """FPL gave no owners this time. Without them everyone looks like a free
    agent, your own players too, so the ones already stored stay."""
    kept = db.fpl_owners()
    for r in rows:
        if r.ext_id in kept:
            r.owner, r.owner_name, r.available = kept[r.ext_id]
    if kept:
        _log(f"fpl ownership: keeping the {sum(bool(o) for o, *_ in kept.values())} stored owners")


def _next_gw(data: dict) -> int:
    events = data.get("events", {})
    return int(events.get("next") or events.get("current") or 1)


def _fpl_model(db: DB, data: dict, next_gw: int) -> None:
    try:
        from fantasy.ml import serve
    except ImportError:  # the ml extra isn't installed here
        return
    serve.run(db, data, next_gw, say=lambda m: _log(f"ml: {m}"))


def predict_fpl(db: DB, stored: bool = False) -> None:
    """Only the learned model's part of the FPL sync: the trained model is on
    the home machine even when the board is synced elsewhere. That board picks
    its numbers up on its next sync."""
    from fantasy.leagues.fpl.board import bootstrap

    data = bootstrap()
    if stored:  # the model in the database, where no files are kept
        from fantasy.ml import serve
        from fantasy.ml.stored import load_or_train

        model = load_or_train(db, serve.season_label(data.get("events") or {}), _log)
        serve.predict(db, model, data, _next_gw(data), say=_log)
        return
    _fpl_model(db, data, _next_gw(data))


def _grade_fpl(db: DB, data: dict, next_gw: int) -> None:
    """Fill in what everyone scored in the gameweeks that are over."""
    from fantasy.leagues.fpl.league import _client, _get

    over = {int(e["id"]) for e in data.get("events", {}).get("data") or [] if e.get("finished")}
    for gw in over.intersection(db.ungraded_rounds("fpl", next_gw)):
        try:
            with _client() as c:
                els = _get(c, f"event/{gw}/live").get("elements") or {}
        except Exception as e:  # noqa: BLE001 - the next sync tries again
            _log(f"fpl: gameweek {gw} not graded: {reason(e)}")
            continue
        items = els.items() if isinstance(els, dict) else ((e.get("id"), e) for e in els)
        n = db.grade_predictions("fpl", gw, {
            str(k): float(((v or {}).get("stats") or {}).get("total_points") or 0) for k, v in items})
        _log(f"graded GW{gw}: {n} predictions")


def _store_nfl_league(db: DB, meta: dict, rows: list, my_team_id: str | None) -> None:
    """In-season NFL league state from one ESPN pull."""
    db.set_setting("draft.nfl.trade_deadline", meta["trade_deadline"])
    db.upsert_league(
        "nfl",
        current_round=int(meta["week"]),
        regular_rounds=int(meta["reg_weeks"]),
        playoff_rounds=[int(w) for w in meta["playoff_weeks"]],
        playoff_teams=int(meta["playoff_teams"]),
        seeding_rule=meta["seeding_rule"],
        lineup_slots=meta["slots"],
        n_teams=len(meta["teams"]),
    )
    db.replace_league_entries("nfl", [
        {
            "entry_id": r["team_id"], "name": r["name"],
            "is_mine": str(r["team_id"]) == str(my_team_id or ""),
            "wins": r.get("wins"), "draws": r.get("ties"), "losses": r.get("losses"),
            "points_for": r.get("pf"), "points_against": r.get("pa"),
        }
        for r in meta["standings"]
    ])
    db.replace_matchups("nfl", [
        {
            "round": m["week"], "home_entry": m["home"], "away_entry": m["away"],
            "home_name": m.get("home_name"), "away_name": m.get("away_name"),
            "home_points": m.get("home_pts"), "away_points": m.get("away_pts"),
            "winner": m.get("winner"), "finished": m.get("winner") in ("HOME", "AWAY", "TIE"),
        }
        for m in meta["schedule"]
        if m.get("week") is not None
    ])
    slot_of = {str(r.ext_id): (r.raw or {}).get("slot", "") for r in rows}
    db.replace_my_lineup("nfl", [
        {"ext_id": x, "starter": slot_of.get(str(x), "") not in ("", "BE", "IR"),
         "source": "espn"}
        for x in meta["my_roster"]
    ])
