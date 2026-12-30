"""Orchestrator for one UCL ingestion pass. Idempotent (all upserts are keyed)
and degrades: a failure of an outside source doesn't stop UEFA's own data and the
projections from being written. Your squad comes from the database (team.py).

    fantasy sync ucl                    # fast: UEFA feeds + projections + optimizer
    fantasy sync ucl --mode full        # + the recent-form scrape
    fantasy sync ucl --mode live        # matchday refresh (~15s)
    fantasy sync ucl --samples samples --dry-run   # offline, no DB
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fantasy import MODEL_VERSION
from fantasy.config import Docs, Env, Keys
from fantasy.core.db import DB
from fantasy.core.joblog import print_exception
from fantasy.leagues.ucl import fetch, live_window, rules
from fantasy.leagues.ucl.client import UefaClient, UefaRefused
from fantasy.leagues.ucl.model import club_strength, team_strength
from fantasy.leagues.ucl.model.optimizer import OptPlayer, optimise, xi_plus_captain
from fantasy.leagues.ucl.model.params import ModelParams
from fantasy.leagues.ucl.model.projections import (
    blank_projection,
    compose_start,
    fit_lineup,
    fitness,
    project_player,
)
from fantasy.leagues.ucl.types import Fixture, Player, SquadPick, Team, TeamSheet


def _log(m: str) -> None:
    print(f"[ingest] {m}", flush=True)


class _DryDB:
    def get_settings(self, keys):
        return {}

    def load_my_squad(self, md):
        return []

    def load_player_stats(self):
        return {}

    def conn(self):
        raise RuntimeError("dry-run: no database")

    def __getattr__(self, name):
        return lambda *a, **k: None


def _load_samples(path: Path) -> dict:
    out = {}
    for name in ("players", "fixtures", "teams", "my_team", "form"):
        f = path / f"{name}.json"
        out[name] = json.loads(f.read_text()) if f.exists() else None
    return out


def run(args: argparse.Namespace) -> int:
    env = Env.load(require_db=not args.dry_run)
    # --live is a fast matchday refresh: no scraping, current MD only.
    if getattr(args, "live", False):
        args.skip_sources = True
    db = _DryDB() if args.dry_run else DB(env.database_url)
    run_id = db.start_run("start") if not args.dry_run else -1
    notes: list[str] = []
    ok = True

    try:
        cfg = db.get_settings([Keys.MODEL_PARAMS, Keys.MATCHDAY_OVERRIDE])
        params = ModelParams.load(cfg.get(Keys.MODEL_PARAMS))
        samples = _load_samples(Path(args.samples)) if args.samples else None

        with UefaClient(bust_cache=getattr(args, "live", False)) as client:
            # ---- 1. public feeds -----------------------------------
            teams: dict[int, Team] = {}
            if samples:
                fixtures, tf, md_info = fetch.parse_fixtures(samples["fixtures"] or {})
                players, tp = fetch.parse_players(samples["players"] or {}, _finished_matches(fixtures))
                tt = fetch.parse_teams(samples["teams"] or {})
            else:
                tt = fetch.parse_teams(client.get_teams())
                fixtures, tf, md_info = fetch.parse_fixtures(client.get_fixtures())
                md_guess = _resolve_md(cfg, md_info, args.matchday)
                players, tp = fetch.parse_players(client.get_players(md_guess), _finished_matches(fixtures))

            for src in (tt, tf, tp):
                for tid, t in src.items():
                    teams.setdefault(tid, t)

            matchday = _resolve_md(cfg, md_info, args.matchday)
            _log(f"parsed {len(players)} players, {len(fixtures)} fixtures, "
                 f"{len(teams)} teams; matchday {matchday}")

            if not args.dry_run:
                db.upsert_teams(list(teams.values()))
                db.upsert_players(players)
                if fixtures:
                    db.upsert_fixtures(fixtures)
                    # local kickoff cache for the cheap `--if-live` gate
                    try:
                        live_window.write_kickoffs(f.kickoff for f in fixtures if f.kickoff)
                    except OSError as e:
                        _log(f"kickoff cache not written: {e}")
                _write_matchday_meta(db, md_info, matchday)

            # ---- 2. your squad, as the app keeps it ---------------
            picks: list[SquadPick] = []
            sheet: TeamSheet | None = None  # what you changed between match days
            if samples and samples.get("my_team") and not args.dry_run:
                db.replace_my_squad(matchday, _sample_squad(samples["my_team"]))
            if not args.dry_run:
                picks, sheet = _squad(matchday)

            # ---- 3. external form (Understat) + xG/xA ----------
            stats = {}
            form_by_id: dict = {}
            if not args.skip_sources and not env.skip_sources:
                try:
                    stats = _sources(db, env, players, teams, args.dry_run)
                except Exception as e:  # noqa: BLE001
                    notes.append(f"xG source failed: {e}")
                    _log(notes[-1])
                try:
                    form_by_id = _form_source(db, env, players, teams, args.dry_run)
                except Exception as e:  # noqa: BLE001
                    notes.append(f"form source failed: {e}")
                    _log(notes[-1])
            elif samples and samples.get("form"):
                form_by_id = _form_from_sample(db, samples, players, teams, args.dry_run)
            if not stats:
                stats = db.load_player_stats() if not args.dry_run else {}
            if not form_by_id and not args.dry_run:
                form_by_id = db.load_player_form()
            _drop_namesakes(players, form_by_id, stats)
            if not args.dry_run:
                try:
                    _league_now(db, players, teams)
                except Exception as e:  # noqa: BLE001 - the projections do without it
                    notes.append(f"league starts not read ({type(e).__name__})")
                    _log(notes[-1])

            # ---- 3b. confirmed XIs (matchday only) ------------
            # UEFA publishes the team sheets ~1h before each kickoff; they're
            # ground truth and override the model. One call per match, only in
            # the matchday window, so even the 5-minute --live run asks.
            confirmed_xi: dict[int, str] = {}
            if not args.dry_run:
                try:
                    confirmed_xi = _confirmed_xi(fixtures, matchday, players)
                except Exception as e:  # noqa: BLE001
                    notes.append(f"confirmed XI unavailable ({type(e).__name__})")
                    _log(notes[-1])

            # ---- 3c. live scoring overlay (matchday only) -----
            # The static players_/fixtures_ feeds lag: `curGDPts` stays 0 during
            # play and `matchStatus` sits at "1" long after FT. UEFA's dedicated
            # scoring feeds carry the truth — fold real points / minutes / FT
            # status onto the parsed objects so everything downstream (team
            # strength, projection freeze, live stage) sees reality.
            if not args.dry_run and any(
                f.status in ("live", "finished")
                for f in fixtures if f.matchday == matchday
            ):
                try:
                    _apply_live_scoring(client, players, fixtures, matchday)
                    db.upsert_fixtures([f for f in fixtures if f.matchday == matchday])
                except Exception as e:  # noqa: BLE001
                    notes.append(f"live scoring overlay skipped: {e}")
                    _log(notes[-1])

            # ---- 4. team strength -----------------------------
            # Start from static club priors (coefficients + squad quality), then
            # blend in whatever the finished UCL games say — weight grows with
            # the sample so by ~MD6 the live data dominates.
            observed = team_strength.ratings_from_fixtures(fixtures, teams.keys())
            played = _finished_matches(fixtures)
            ratings = {
                tid: club_strength.blend_prior_observed(tid, observed.get(tid), played.get(tid, 0))
                for tid in teams
            }
            team_strength.apply_ratings(teams, ratings)
            if not args.dry_run:
                db.upsert_teams(list(teams.values()))

            # ---- 5. projections — every remaining league-phase matchday -----
            params.league_avg_goals = team_strength.goals_a_match(fixtures, params.league_avg_goals)
            horizon = max(1, int(params.horizon))
            if getattr(args, "live", False):
                plan_mds = [matchday]  # matchday refresh: current MD only
            else:
                plan_mds = [
                    md for md in sorted({f.matchday for f in fixtures if f.matchday >= matchday})
                    if md <= max(rules.LEAGUE_PHASE, matchday + horizon - 1)  # later rounds once they're drawn
                ]
            if not any(f.matchday == matchday for f in fixtures):
                plan_mds = []  # between two rounds: nobody has a match to project
            # Freeze the current matchday's projections once its first game is
            # live — so start/sit xPts don't drift mid-match and the calibration
            # harness has the genuine pre-match numbers to grade.
            md_live_now = any(
                f.status in ("live", "finished") for f in fixtures if f.matchday == matchday
            )
            proj_by_md: dict[int, list] = {}
            reprojected: list = []  # this run's, for a frozen matchday's later team sheets
            for md in plan_mds:
                pr = _build_projections(
                    players, teams, fixtures, stats, md, params, form_by_id,
                    confirmed_xi if md == matchday else None,
                )
                proj_by_md[md] = pr
                if md == matchday:
                    reprojected = pr
                if args.dry_run:
                    continue
                if md == matchday and md_live_now and db.has_projections(md):
                    proj_by_md[md] = db.load_projections(md)
                    _log(f"projections MD{md} frozen (matchday underway) — kept pre-match values")
                else:
                    db.replace_projections(md, pr, MODEL_VERSION)
            projections = proj_by_md.get(matchday, [])
            _log(f"built projections for MD {plan_mds} ({len(projections)} players each)")
            if args.dry_run:
                _print_top(projections, players)

            # ---- 6. optimizer + chips ------------------------
            # Teams lock at a matchday's deadline, and changes saved after that
            # apply to the next matchday (rules 2026/27), so from then on the
            # advice plans the next. The 5-minute live refresh only
            # projects the current matchday: it leaves the last advice alone.
            locked = md_live_now or (samples is None and not args.dry_run and _locked(matchday))
            plan_md = _plan_matchday(matchday, locked, proj_by_md, fixtures)
            opt = None
            if not getattr(args, "live", False):
                if plan_md is None:
                    _log("optimizer: nothing to plan until the next round's matches are known")
                    if fixtures and not args.dry_run:
                        db.put_document(Docs.UCL_OPTIMIZER, None)
                else:
                    opt = _optimizer(db, players, teams, proj_by_md, plan_md, params, form_by_id)
                if opt and plan_md != matchday:
                    opt["lockedMatchday"] = matchday
            if opt:
                if opt.get("preSeason"):
                    _log(f"optimizer: pre-season squad {opt['formation']} "
                         f"€{opt.get('totalCost')}m, {opt.get('changesFromCurrent', '?')} changes")
                else:
                    _log(f"optimizer: {opt['formation']}, {len(opt.get('transfers', []))} transfer idea(s)")
                    cap = (opt.get("captains") or {}).get("safePick")
                    if cap:
                        _log(f"  captain: {cap['name']} (EV {cap['ev']}, ceil {cap['ceiling']})")
                    rec = (opt.get("chips") or {}).get("recommend") or {}
                    for chip, info in rec.items():
                        if info:
                            _log(f"  chip {chip}: MD{info['matchday']} (+{info['gain']})")
                if not args.dry_run:
                    db.put_document(Docs.UCL_OPTIMIZER, opt)

            # ---- 7. live matchday state (CL overview) -------------------
            # Once a matchday game is live/finished: archive per-player actuals,
            # turn your squad into secured + projected-finish points after
            # auto-subs, snap a history row, and (opt-in) push an alert when
            # something's actionable.
            try:
                _live_stage(
                    db, args, client, players, teams, fixtures,
                    proj_by_md.get(matchday, []), picks, matchday, notes,
                    confirmed=confirmed_xi, reprojected=reprojected, sheet=sheet,
                )
            except Exception as e:  # noqa: BLE001
                notes.append(f"live stage skipped: {e}")
                _log(notes[-1])

            # ---- 8. grade the model against finished matchdays ---------
            if not args.dry_run:
                try:
                    from fantasy.leagues.ucl.calibrate import compute_and_store

                    cal = compute_and_store(db)
                    if cal:
                        o = cal["overall"]
                        _log(f"calibration: MAE {o['mae']:.2f} bias {o['me']:+.2f} "
                             f"band {o['band'] * 100:.0f}% over MD {cal['matchdays']}")
                except Exception as e:  # noqa: BLE001
                    notes.append(f"calibration skipped: {e}")

    except Exception as e:  # noqa: BLE001
        ok = False
        notes.append(f"FATAL: {e}")
        print_exception(e)
    finally:
        if not args.dry_run and run_id >= 0:
            db.finish_run(run_id, ok, "done" if ok else "error", " | ".join(notes))
    return 0 if ok else 1


# --------------------------------------------------------------------------


def _plan_matchday(matchday: int, underway: bool, proj_by_md: Mapping[int, list],
                   fixtures: Sequence[Fixture] = ()) -> int | None:
    """The matchday transfers and chips can still change: the current one
    until its first kickoff locks it, then the next (when it's projected). None
    when the matches of a round are over and the next round's aren't known yet."""
    if underway and (matchday + 1) in proj_by_md:
        return matchday + 1
    now = [f.status for f in fixtures if f.matchday == matchday]
    waiting = matchday not in proj_by_md if not now else rules.LEAGUE_PHASE <= matchday < rules.FINAL and set(now) == {"finished"}
    return None if waiting else matchday


def _apply_live_scoring(client, players, fixtures, matchday: int) -> None:
    """Overlay UEFA's live scoring feeds onto the already-parsed players +
    fixtures for `matchday`: real per-player fantasy points + minutes, and the
    true live/FT status + score (the static feeds lag by many minutes)."""
    import time as _t

    feed = None
    for attempt in range(3):
        try:
            feed = client.get_live_player_points()
            break
        except UefaRefused:
            raise
        except Exception as e:
            if attempt == 2:
                raise
            _log(f"live-players-points retry {attempt + 1} ({type(e).__name__})")
            _t.sleep(2 + attempt * 3)
    val = feed.get("data", feed) if isinstance(feed, dict) else feed
    val = val.get("value", val) if isinstance(val, dict) else val
    if not isinstance(val, dict):
        return
    pts = {int(k): int(v) for k, v in (val.get("totalPoints") or {}).items()}
    scores = val.get("scores") or {}

    md_fx = [f for f in fixtures if f.matchday == matchday]
    fx_by_id = {f.uefa_match_id: f for f in md_fx}
    _DONE = {"FT", "AET", "PEN", "AP", "FT_PEN"}
    touched: list[int] = []
    for mid_s, sc in scores.items():
        try:
            f = fx_by_id.get(int(mid_s))
        except (TypeError, ValueError):
            f = None
        if not f:
            continue
        phase = str(sc.get("phase") or "").upper()
        f.status = "finished" if phase in _DONE else "live"
        if f.status == "finished":
            f.live_minute = 90
        else:
            try:
                f.live_minute = int(str(sc.get("minuteString") or "0").split("+")[0]) or (
                    45 if phase in ("HT", "HALFTIME") else 0
                )
            except (TypeError, ValueError):
                f.live_minute = 0
        goals = {int(s["tId"]): s.get("gS") for s in sc.get("scoreLine") or [] if s.get("tId") is not None}
        if f.home_team_id in goals:
            f.home_goals = goals[f.home_team_id]
        if f.away_team_id in goals:
            f.away_goals = goals[f.away_team_id]
        touched.append(f.uefa_match_id)

    # per-match detail for minutes played (drives the "did not feature" flag)
    minutes: dict[int, int] = {}
    for mid in touched:
        try:
            mv = client.get_live_match(mid)
            mv = mv.get("data", mv) if isinstance(mv, dict) else mv
            mv = mv.get("value", mv) if isinstance(mv, dict) else mv
            for ps in (mv or {}).get("pStats") or []:
                pid = ps.get("pId")
                if pid is not None:
                    minutes[int(pid)] = int(ps.get("oF") or 0)
        except UefaRefused:
            break
        except Exception:  # noqa: BLE001,S112
            continue

    started_clubs: set[int] = set()
    for f in md_fx:
        if f.status in ("live", "finished"):
            started_clubs |= {f.home_team_id, f.away_team_id}

    scored = 0
    for p in players:
        if p.team_id not in started_clubs:
            continue
        pid = p.uefa_player_id
        if pid in pts:
            p.live_points = pts[pid]
            scored += 1
        mins = minutes.get(pid)
        if mins is not None:
            p.live_played = mins > 0
        elif pid in pts and pts[pid] != 0:
            p.live_played = True
    n_ft = sum(1 for f in md_fx if f.status == "finished")
    _log(f"live scoring: {scored} players scored across {len(touched)} matches "
         f"({n_ft}/{len(md_fx)} MD{matchday} fixtures FT, {len(minutes)} minute records)")


def _recent_played_md(fixtures, current_md: int, grace_hours: float = 54.0) -> int | None:
    """The most recent matchday that has kicked off, if the current one hasn't —
    so a just-finished matchday's result stays on the overview until the next
    starts (then it clears). Bounded by a grace window off the last kickoff."""
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    cands = sorted(
        {f.matchday for f in fixtures
         if f.matchday < current_md and f.status in ("live", "finished")},
        reverse=True,
    )
    for md in cands:
        kos = [f.kickoff for f in fixtures if f.matchday == md and f.kickoff]
        if not kos:
            return md
        last = max(kos)
        last = last if last.tzinfo else last.replace(tzinfo=UTC)
        if now - last <= timedelta(hours=grace_hours):
            return md
    return None


def _live_stage(db, args, client, players, teams, fixtures, projections, picks, matchday,
                notes, *, confirmed=None, reprojected=None,
                sheet=None) -> None:
    """Section 7: archive per-player actuals, build the live-state
    blob, snapshot history, and (opt-in) push an alert. No-op until a matchday
    game is live/finished; clears the blob once the matchday is upcoming again.
    `confirmed` / `reprojected`: the current matchday's published team sheets and
    this run's projections that know them; `sheet`: what you
    changed between match days (see build_live_state)."""
    from fantasy.leagues.ucl.model.live import build_live_state

    dry = args.dry_run
    md_fx = [f for f in fixtures if f.matchday == matchday]
    started = any(f.status in ("live", "finished") for f in md_fx)
    # A replay re-scores the matchday that just finished while the next one
    # waits to kick off. `picks` is the *new* matchday's squad by then
    # (transfers, a new captain), so the replay scores the squad stored for
    # the finished matchday instead, and adds nothing to its history.
    replay = False
    if not started:
        # Current matchday hasn't kicked off — keep the last played matchday's
        # result up until this one starts.
        prev = _recent_played_md(fixtures, matchday)
        if prev is None:
            if not dry:
                db.put_document(Docs.UCL_LIVE_STATE, None)
            return
        _log(f"live: MD{matchday} not started — keeping MD{prev} result")
        matchday, replay = prev, True
        md_fx = [f for f in fixtures if f.matchday == matchday]
        if not dry:
            try:
                _apply_live_scoring(client, players, fixtures, matchday)
                db.upsert_fixtures(md_fx)
            except Exception as e:  # noqa: BLE001
                notes.append(f"live scoring (fallback MD) skipped: {e}")
            projections = db.load_projections(matchday)

    # Clubs this run really has points for. Every match gives its players some,
    # so a club with none is missing from the feed (it only covers the latest
    # matches), not on zero.
    scored_clubs = {p.team_id for p in players if p.live_points}

    # Fall back to the last archived actuals if this run's live-scoring overlay
    # didn't land (UEFA rate-limits the scoring feeds harder than the static
    # ones) — better slightly-stale points than a wall of zeros.
    if not dry:
        stored = db.load_player_scores(matchday)
        if stored:
            filled = 0
            for p in players:
                sc = stored.get(p.uefa_player_id)
                if sc and not p.live_points:
                    p.live_points, filled = sc[0], filled + 1
                    p.live_played = p.live_played or sc[1]
            if filled:
                _log(f"live: filled {filled} player points from the last archived run")

    # 7a. archive per-player actuals for every club that has kicked off
    live_clubs, final_clubs = set(), set()
    for f in md_fx:
        if f.status in ("live", "finished"):
            live_clubs |= {f.home_team_id, f.away_team_id}
        if f.status == "finished":
            final_clubs |= {f.home_team_id, f.away_team_id}
    lost = final_clubs - scored_clubs
    score_rows = [
        (p.uefa_player_id, matchday, int(p.live_points or 0),
         bool(p.live_played), p.team_id in final_clubs)
        for p in players if p.team_id in live_clubs - lost
    ]
    if score_rows and not dry:
        db.upsert_player_scores(score_rows)
    _log(f"live: archived {len(score_rows)} player scores for MD{matchday}"
         + (f" (no points in the feed for {len(lost)} finished clubs: kept what was saved)" if lost else ""))

    # 7b. my squad — secured / projected-finish after UEFA auto-subs. A replay
    # takes the squad stored for the finished matchday. With no squad at all it
    # has nothing to score: build_live_state returns None.
    if replay:
        live_picks, sheet = _squad(matchday) if not dry else ([], None)
    else:
        live_picks = picks or (db.load_my_squad(matchday) if not dry else [])
    live = build_live_state(
        players, teams, fixtures, projections, live_picks, matchday,
        confirmed=None if replay else confirmed, reprojected=None if replay else reprojected,
        sheet=sheet,
    )
    if live:
        _log(
            f"live: MD{matchday} {live['state']} — {live['securedPoints']} secured, "
            f"{live['projectedFinish']} projected ({live['played']}/{live['starters']} "
            f"played, {len(live['autoSubs'])} auto-sub, "
            f"{len(live['manualSubs'])} manual-sub idea)"
        )
    if not dry:
        db.put_document(Docs.UCL_LIVE_STATE, live)

    # 7c. snapshot the history row (a replay's matchday is already over)
    if live and not dry and not replay:
        try:
            db.insert_live_snapshot(
                matchday, live["securedPoints"], live["projectedFinish"],
                live["preMatchProjection"], live["state"], live,
            )
        except Exception as e:  # noqa: BLE001
            notes.append(f"live snapshot skipped: {e}")

    # 7d. opt-in push alert on still-actionable items
    if live and not dry and not replay:
        _maybe_alert(db, live)


def _squad(matchday: int) -> tuple[list[SquadPick], TeamSheet]:
    """The squad you had on a matchday. A new matchday begins with the last one's."""
    from fantasy.core.database import session_factory
    from fantasy.leagues.ucl import team

    with session_factory()() as session:
        if (source := team.carry_over(session)) is not None:
            _log(f"your squad: carried over from MD{source}")
        return list(team.load(session, matchday).picks), team.sheet(session, matchday)


def _sample_squad(payload: Any) -> list[SquadPick]:
    """The demo's squad (samples/my_team.json)."""
    return [SquadPick(player_id=int(r["id"]), is_starter=r["benchposition"] < 12, is_captain=bool(r["iscaptain"]),
                      bench_order=r["benchposition"] if r["benchposition"] >= 12 else 0, purchase_price=float(r["value"]))
            for r in payload["data"]["value"]["playerid"]]


def _maybe_alert(db, live: dict) -> None:
    """Tell the phone what to change between match days, once for each advice, again
    when the next line-ups are out, and if they make it wrong. Also when one of your
    starters isn't in them and it's best to change nothing."""
    import hashlib

    from fantasy.core.notify import notify
    from fantasy.leagues.ucl.official import absent

    subs, cap = live.get("manualSubs", []), live.get("captain") or {}
    move = cap.get("switch") if cap.get("recommendation") == "switch" else None
    md, last = live["matchday"], db.get_settings([Keys.LAST_ALERT_HASH]).get(Keys.LAST_ALERT_HASH) or ""
    coming = [r for r in live["squad"] if r["matchState"] == "upcoming"] if live.get("changesBy") else []
    sheets = any(r["confirmed"] for r in coming)
    missing = {r["name"]: r["confirmed"] for r in coming if r["isStarter"] and r["confirmed"] in ("bench", "out")}
    if subs or move or missing:
        names = [s[k] for s in subs for k in ("outName", "inName")] + ([move["toName"]] if move else [])
        mark = f"{md}:{hashlib.sha1('|'.join([*names, *sorted(missing), str(sheets)]).encode()).hexdigest()[:16]}"
        bits = [f"{s['outName']} off for {s['inName']} (+{s['gain']})" for s in subs]
        if move:
            bits.append(f"captain {move['toName']} (+{move['gain']})")
        said = [f"{absent(missing)}."] if missing else ["The line-ups are out."] if sheets else []
        if bits:
            said.append(f"{' · '.join(bits)}. Together +{live['changesGain']}, before the next match day's first kickoff.")
            said.append("It can't be undone." if sheets else "It can't be undone, so wait for the line-ups if you can.")
        else:
            said.append("Leave your team as it is" + (": UEFA's automatic subs are worth more than a change."
                                                      if not live.get("autoSubsOff") else ": nobody on your bench would add more."))
        body = " ".join(said)
    elif live.get("changesBy") and not live.get("autoSubsOff") and last.startswith(f"{md}:") and last != f"{md}:none":
        mark, body = f"{md}:none", "The changes are no longer worth it. If you haven't made them, leave your team as it is."
    else:
        return
    if last != mark and notify(f"CL MD{md}: your team between match days", body):
        db.set_setting(Keys.LAST_ALERT_HASH, mark)
        _log(f"live: pushed alert — {body}")


def _resolve_md(cfg: dict, md_info, cli_md: int | None) -> int:
    if cli_md:
        return cli_md
    s = (cfg.get(Keys.MATCHDAY_OVERRIDE) or "").strip()
    if s.isdigit():
        return int(s)
    return fetch.current_matchday(md_info)


def _write_matchday_meta(db, md_info, matchday: int) -> None:
    deadline = next((m.deadline for m in md_info if m.matchday == matchday), None)
    db.upsert_league("ucl", current_round=matchday, deadline=deadline)
    for m in md_info:
        if m.matchday == matchday:
            db.set_setting(Keys.SUBS_ALLOWED, str(m.subs_allowed))
            db.set_setting(Keys.SUBS_CARRY, str(m.subs_carry))


def _sources(db, env: Env, players, teams, dry):
    """Legacy xG layer. FBref now blocks scrapers, so this is Understat season
    stats only, and best-effort — the real signal comes from _form_source."""
    from fantasy.leagues.ucl.mapping.player_match import build_stats
    from fantasy.leagues.ucl.sources.domestic_xg import fetch_understat_rows

    leagues = [x.strip() for x in env.source_leagues.split(",") if x.strip()]
    understat_leagues = [lg for lg in leagues if lg.split("-")[0] in ("ENG", "ESP", "GER", "ITA", "FRA")]
    understat_rows = fetch_understat_rows(understat_leagues, env.fbref_season)
    team_names = {tid: t.name for tid, t in teams.items()}
    report = build_stats(players, team_names, [], understat_rows)
    _log(f"xG (Understat season): matched {len(report.matched)}/{len(players)}")
    if not dry and report.matched:
        db.upsert_player_stats(list(report.matched.values()))
    return report.matched


def _fdr(opp, is_home: bool) -> int:
    """1 (easiest) .. 5 (hardest) from opponent strength + home/away. Venue is a
    ~1/3-FDR-point nudge, not the ±0.77 the old ±0.35 gave it."""
    raw = 0.55 * (opp.attack_rating - 1) + 0.55 * (1 - opp.defence_rating) + (-0.15 if is_home else 0.15)
    return max(1, min(5, round(3 + 2.2 * raw)))


def _fixture_context(db, teams, matchday: int) -> dict[int, tuple[str, bool, int, int]]:
    """club_id -> (opponent name, is_home, fdr 1-5, day-of-matchday 1..N).

    UCL matchdays run over ~3 calendar days; the day index matters because you
    can still make bench changes after the early games kick off."""
    out: dict[int, tuple[str, bool, int, int]] = {}
    try:
        fixtures = [f for f in db.load_fixtures(matchday) if f.matchday == matchday]
    except Exception:  # noqa: BLE001
        return out
    days = sorted({f.kickoff.date() for f in fixtures if f.kickoff})
    day_of = {d: i + 1 for i, d in enumerate(days)}
    for f in fixtures:
        h, a = teams.get(f.home_team_id), teams.get(f.away_team_id)
        d = day_of.get(f.kickoff.date(), 1) if f.kickoff else 1
        if h and a:
            out[f.home_team_id] = (a.name, True, _fdr(a, True), d)
            out[f.away_team_id] = (h.name, False, _fdr(h, False), d)
    return out


def _early(context: dict[int, tuple[str, bool, int, int]], club_of: Mapping[int, int]) -> set[int]:
    """Players whose match is over before the matchday's last day begins."""
    last = max((day for *_, day in context.values()), default=1)
    return {pid for pid, club in club_of.items() if club in context and context[club][3] < last}


def _confirmed_xi(fixtures, matchday: int, players: Sequence[Player]) -> dict[int, str]:
    """{uefa_player_id: "start"|"bench"|"out"} from UEFA's published team sheets
    for the matchday's unfinished games. Empty outside the matchday window or
    before any is out."""
    from fantasy.leagues.ucl.sources.confirmed_xi import (
        fetch_confirmed_xi,
        roles,
        within_matchday_window,
    )

    md_fx = [f for f in fixtures if f.matchday == matchday and f.status != "finished"]
    if not md_fx or not within_matchday_window(md_fx):
        return {}
    got: dict[int, str] = {**roles(fetch_confirmed_xi(md_fx, log=_log), players)}
    if got:
        _log(f"confirmed XI: applied to {len(got)} players for MD{matchday}")
    return got


def _start_chances(players, stats, form_by_id, confirmed_by_id, ahead=None) -> dict[int, float]:
    """player_id -> chance to start, with each club's adding up to one eleven.
    Clubs whose lineup is out are left alone: that is the eleven. `ahead`: how
    many days off each club's match is, and whether it's the club's next."""
    ahead = ahead or {}
    out: dict[int, float] = {}
    named = {p.team_id for p in players if p.uefa_player_id in confirmed_by_id}
    groups: dict[tuple[int, bool], list[Player]] = {}
    for p in players:
        form = form_by_id.get(p.uefa_player_id)
        if p.status_code < 2 and p.team_id not in named and (form is None or form.team_ok):
            groups.setdefault((p.team_id, p.position == "GK"), []).append(p)
    for (_, keepers), group in groups.items():
        own = [compose_start(p, stats.get(p.uefa_player_id), form_by_id.get(p.uefa_player_id),
                             fit=fitness(p, *ahead.get(p.team_id, (0.0, True))))[0] for p in group]
        out |= zip((p.uefa_player_id for p in group), fit_lineup(own, 1 if keepers else 10), strict=True)
    return out


def _drop_namesakes(players, form_by_id, stats) -> None:
    """Outside form from another club means a player has left, and he's projected
    at nothing. Not if he's played for this club in the Champions League this
    season: then the numbers belong to someone else with his name."""
    for p in players:
        form = form_by_id.get(p.uefa_player_id)
        if form is not None and not form.team_ok and p.club_matches and p.minutes_prior > 0:
            form_by_id.pop(p.uefa_player_id)
            stats.pop(p.uefa_player_id, None)


def _league_now(db, players, teams) -> None:
    """Who starts in the league now, for the English clubs, from the last FPL update."""
    from fantasy.leagues.ucl.sources.premier_league import Row, league_starts

    starts = league_starts(players, teams, (Row(*r) for r in db.fpl_starts()))
    for p in players:
        p.league_start = starts.get(p.uefa_player_id)
    if starts:
        _log(f"league starts now: {len(starts)} players of the English clubs, from FPL")


def _finished_matches(fixtures) -> dict[int, int]:
    """team_id -> matches it has finished."""
    out: dict[int, int] = {}
    for f in fixtures:
        if f.status == "finished":
            for t in (f.home_team_id, f.away_team_id):
                out[t] = out.get(t, 0) + 1
    return out


def _build_projections(players, teams, fixtures, stats, matchday, params, form_by_id=None,
                       confirmed_by_id=None, now: datetime | None = None):
    form_by_id = form_by_id or {}
    confirmed_by_id = confirmed_by_id or {}
    now = now or datetime.now(UTC)
    fx: dict[int, tuple[Fixture, bool]] = {}
    ahead: dict[int, tuple[float, bool]] = {}
    for f in fixtures:
        if f.matchday != matchday:
            continue
        fx[f.home_team_id] = (f, True)
        fx[f.away_team_id] = (f, False)
        days = (f.kickoff - now).total_seconds() / 86400.0 if f.kickoff else 0.0
        for t in (f.home_team_id, f.away_team_id):
            ahead[t] = days, not any(g.matchday < matchday and g.status != "finished" and t in (g.home_team_id, g.away_team_id)
                                     for g in fixtures)

    chances = _start_chances(players, stats, form_by_id, confirmed_by_id, ahead)
    out = []
    for p in players:
        slot = fx.get(p.team_id)
        team = teams.get(p.team_id)
        if not slot or not team:
            out.append(blank_projection(p, matchday))
            continue
        f, is_home = slot
        opp_id = f.away_team_id if is_home else f.home_team_id
        opp = teams.get(opp_id) or Team(uefa_team_id=opp_id, name=f"Team {opp_id}")
        out.append(project_player(
            p, stats.get(p.uefa_player_id), team, opp, is_home, matchday, params,
            form=form_by_id.get(p.uefa_player_id),
            confirmed=confirmed_by_id.get(p.uefa_player_id),
            start_chance=chances.get(p.uefa_player_id),
        ))
    return out


def _form_source(db, env: Env, players, teams, dry):
    """Recent form: each player's last matches in the big-five leagues, from
    Understat, added to what's already stored in `player_form`. A failing source
    just means older data, never a failed run."""
    from fantasy.leagues.ucl.mapping.form_match import build_player_form
    from fantasy.leagues.ucl.sources.understat_form import fetch_form_rows

    team_names = {tid: t.name for tid, t in teams.items()}
    n = env.recent_form_lookback
    leagues = [x.strip() for x in env.source_leagues.split(",") if x.strip()]
    try:
        overrides = json.loads(db.get_settings(["ucl.role_overrides"]).get("ucl.role_overrides") or "{}")
    except (ValueError, TypeError):
        overrides = {}

    rows: list = []
    try:
        _log(f"form: Understat (big-five leagues), last {n}, season {env.fbref_season}")
        rows = fetch_form_rows(leagues, env.fbref_season, last_n=n)
        _log(f"  Understat: {len(rows)} player logs")
    except Exception as e:  # noqa: BLE001
        _log(f"  Understat unavailable ({type(e).__name__}: {e})")
    if not rows:
        _log("  no fresh form rows; projections use stored form + UEFA-minutes prior")
        return db.load_player_form() if not dry else {}

    form, unmatched = build_player_form(players, team_names, rows, overrides)
    xfer = [f for f in form if not f.team_ok]
    _log(f"  fresh form: matched {len(form)}/{len(players)} this run "
         f"({len(unmatched)} unmatched); {len(xfer)} transferred/role-mismatch")
    for f in xfer[:25]:
        p = next((x for x in players if x.uefa_player_id == f.player_id), None)
        _log(f"  MISMATCH  {p.name if p else f.player_id}: {f.role_note}")
    if not dry and form:
        db.replace_player_form(form)
    merged = db.load_player_form() if not dry else {}
    merged.update({f.player_id: f for f in form})
    _log(f"  form coverage after merge with stored: {len(merged)}/{len(players)}")
    return merged


def _form_from_sample(db, samples, players, teams, dry):
    from fantasy.leagues.ucl.mapping.form_match import build_player_form
    from fantasy.leagues.ucl.sources.understat_form import aggregate_match_rows

    rows = aggregate_match_rows(samples["form"])
    team_names = {tid: t.name for tid, t in teams.items()}
    form, _ = build_player_form(players, team_names, rows)
    if not dry and form:
        db.replace_player_form(form)
    return {f.player_id: f for f in form}


def _optimizer(db, players, teams, proj_by_md, matchday, params, form_by_id=None):
    from fantasy.leagues.ucl.model.captains import analyse_captains
    from fantasy.leagues.ucl.model.chips import evaluate_chips
    from fantasy.leagues.ucl.model.in_play import EARLY_START
    from fantasy.leagues.ucl.model.optimizer import best_xi, new_squad, suggest_initial_squad

    picks, bank, free_transfers, sure, played, rebuilt = (
        ((), 0.0, 0, True, {}, False) if isinstance(db, _DryDB) else _plan_team(matchday))
    proj = {pr.player_id: pr for pr in proj_by_md.get(matchday, [])}
    pmap = {p.uefa_player_id: p for p in players}
    form_by_id = form_by_id or {}

    # Planning horizon: the next `params.horizon` matchdays we actually have
    # projections for — NOT every league-phase MD (proj_by_md now spans all 8).
    plan_mds = sorted(md for md in proj_by_md if md >= matchday) or sorted(proj_by_md)
    horizon = max(1, min(int(params.horizon), len(plan_mds)))
    horizon_mds = plan_mds[:horizon]
    # Weight nearer matchdays more heavily — the squad should be built to win the
    # *upcoming* fixture first, not an equal-weighted average of the next 8.
    decay = 0.65
    horizon_xpts: dict[int, float] = {}
    for i, md in enumerate(horizon_mds):
        w = decay ** i
        for pr in proj_by_md.get(md, []):
            horizon_xpts[pr.player_id] = horizon_xpts.get(pr.player_id, 0.0) + w * pr.xpts

    try:
        min_start = float(db.get_settings(["ucl.min_start_prob"]).get("ucl.min_start_prob") or 0.45)
    except ValueError:
        min_start = 0.45

    def mk(pid, owned, md=None):
        p = pmap.get(pid)
        pr = proj.get(pid) if md is None else _by_md.get(md, {}).get(pid)
        if not p or not pr:
            return None
        return OptPlayer(
            player_id=pid, name=p.name,
            team=teams.get(p.team_id).name if teams.get(p.team_id) else "",
            club_id=p.team_id, position=p.position, price=p.price, xpts=pr.xpts,
            owned=owned, horizon_xpts=horizon_xpts.get(pid, pr.xpts),
        )

    _by_md = {md: {pr.player_id: pr for pr in prs} for md, prs in proj_by_md.items()}

    # opponent + fixture-difficulty for this matchday, so every squad row the UI
    # renders can be sanity-checked ("why this defender, who do they play?").
    fx_by_club = _fixture_context(db, teams, matchday)
    early = _early(fx_by_club, {pid: p.team_id for pid, p in pmap.items()})

    def decorate(rows):
        for row in rows or []:
            p = pmap.get(row.get("playerId"))
            ctx = fx_by_club.get(p.team_id) if p else None
            if ctx:
                row["opp"], row["home"], row["fdr"], row["mdDay"] = ctx
            else:
                row["opp"], row["home"], row["fdr"], row["mdDay"] = None, None, None, None
        return rows

    def eligible(pid: int) -> bool:
        fm = form_by_id.get(pid)
        if fm is not None and not fm.team_ok:
            return False  # genuinely at another club now
        # Prefer the COMPOSED start prob (blends form + minutes + price + an
        # official lineup when one is out) over the raw recent-form rate — a
        # nailed or confirmed starter with a thin form sample must not be
        # filtered out of the transfer pool, and a confirmed-benched star must.
        pr = proj.get(pid)
        if pr is not None and pr.p_start is not None:
            return pr.p_start >= min_start
        if fm is None:
            return True  # no signal at all -> let the projection prior decide
        return fm.start_prob >= min_start or fm.recent_matches == 0

    pool = [
        op for p in players
        if eligible(p.uefa_player_id) and (op := mk(p.uefa_player_id, False)) and op.hx > 0
    ]
    squad = [op for pk in picks if (op := mk(pk.player_id, True))]

    # UEFA buys a player back at today's price, so a new squad can cost what
    # yours is worth now plus the bank.
    budget = round(sum(p.price for p in squad) + bank, 1) if len(squad) == 15 else rules.budget(matchday)
    # "Ideal" from-scratch squad — the target for a wildcard or the season start.
    ideal = suggest_initial_squad(pool, matchday=matchday, horizon=horizon, budget=budget)

    # Before matchday 1, the play-offs and the round of 16, every change is free.
    # Other matchdays have an open deadline too, but only `transfers_left` are.
    league = db.get_league("ucl") or {}
    deadline = league.get("deadline")
    locked = league.get("current_round") == matchday and not (deadline and deadline > datetime.now(UTC))
    pre_season = matchday in rules.UNLIMITED and not locked

    club_of = {pid: p.team_id for pid, p in pmap.items()}

    def attach_analyses(target: dict, sq_ids: list[int], free_transfers: int = 2,
                        played: Mapping[str, int] | None = None, before: list[int] | None = None) -> None:
        """`before`: your squad without the suggested transfers, if `sq_ids` has them."""
        # captaincy for this matchday
        cap_rows = []
        for pid in sq_ids:
            p, pr = pmap.get(pid), proj.get(pid)
            if not p or not pr:
                continue
            cap_rows.append({
                "playerId": pid, "name": p.name,
                "team": teams.get(p.team_id).name if teams.get(p.team_id) else "",
                "position": p.position, "xpts": pr.xpts,
                "xptsHigh": pr.xpts_high, "xptsLow": pr.xpts_low,
                "selectedPct": p.selected_pct, "early": pid in early,
            })
        target["captains"] = analyse_captains(cap_rows)

        # chip strategy across all remaining matchdays
        try:
            sbm, pbm = {}, {}
            have = before or sq_ids  # the chips count your free transfers themselves
            for md in sorted(proj_by_md):
                s_md = [op for pid in have if (op := mk(pid, True, md))]
                if len(s_md) < 15:
                    continue
                sbm[md] = s_md
                pbm[md] = [
                    op for p in players
                    if p.uefa_player_id not in have and eligible(p.uefa_player_id)
                    and (op := mk(p.uefa_player_id, False, md)) and op.xpts > 0
                ]
            if sbm:
                target["chips"] = evaluate_chips(
                    sbm, pbm, start_md=matchday, free_transfers=free_transfers, used=played, budget=budget,
                )
        except Exception as e:  # noqa: BLE001
            _log(f"chip eval skipped: {e}")

        # per-matchday rotation + fixture-targeted buys
        plan = []
        owned = set(sq_ids)
        for md in plan_mds[: min(5, len(plan_mds))]:
            fx_md = _fixture_context(db, teams, md)
            s_md = sorted((op for pid in owned if (op := mk(pid, True, md))), key=lambda o: -o.xpts)
            first = _early(fx_md, club_of)
            xi = sorted(best_xi(s_md, lambda o, first=first: o.xpts + EARLY_START * (o.player_id in first))[0],
                        key=lambda o: -o.xpts) if len(s_md) >= 11 else s_md
            targets = sorted(
                (op for p in players
                 if p.uefa_player_id not in owned and eligible(p.uefa_player_id)
                 and (op := mk(p.uefa_player_id, False, md)) and op.xpts > 0),
                key=lambda o: -o.xpts,
            )[:6]
            plan.append({
                "matchday": md,
                "xiXpts": round(sum(o.xpts for o in xi) + (xi[0].xpts if xi else 0.0), 1),
                "startForMd": [_plan_row(o, True, fx_md, club_of) for o in xi],
                "benchForMd": [_plan_row(o, True, fx_md, club_of) for o in s_md if o not in xi],
                "targets": [_plan_row(o, False, fx_md, club_of) for o in targets],
            })
        if plan:
            target["matchdayPlan"] = plan

        # ---- matchday timing: CL lets you sub after the early games ----
        fx0 = _fixture_context(db, teams, matchday)
        timing = []
        for pid in sq_ids:
            op = mk(pid, True)
            ctx = fx0.get(pmap[pid].team_id) if pid in pmap else None
            if not op or not ctx:
                continue
            start = proj[pid].p_start  # the chance the projection uses, as on every other page
            timing.append({
                "playerId": pid, "name": op.name, "position": op.position,
                "opp": ctx[0], "home": ctx[1], "fdr": ctx[2], "mdDay": ctx[3],
                "xpts": round(op.xpts, 2),
                "pStart": round(start, 2) if start is not None else None,
            })
        if timing:
            n_days = max((t["mdDay"] or 1) for t in timing)
            # who can still come on: those of the last day on the recommended bench
            benched = {r["playerId"] for r in target.get("bench") or target.get("squad") or [] if not r.get("isStarter")}
            late = sorted(
                (t for t in timing if t["mdDay"] == n_days and t["xpts"] > 0 and t["playerId"] in benched
                 and t["position"] != "GK"),
                key=lambda t: -t["xpts"],
            )
            target["matchdayTiming"] = {
                "days": n_days,
                "players": sorted(timing, key=lambda t: (t["mdDay"] or 9, -t["xpts"])),
                "liveOptions": [t["name"] for t in late[:4]],
            }

    # Only surface the from-scratch ideal squad AS the whole recommendation when
    # there's no real 15 to analyse. If the user has picked a squad — even
    # before the MD1 deadline — the captain / best XI / live-option advice must
    # be about THEIR players, not a theoretical dream team. The ideal squad is
    # still attached below (as `idealSquad`) for "if you rebuilt from scratch".
    if len(squad) < 15:
        if not ideal:
            return None
        ideal["preSeason"] = True
        if squad:
            owned = {p.player_id for p in squad}
            keep = [p for p in ideal["squad"] if p["playerId"] in owned]
            ideal["changesFromCurrent"] = 15 - len(keep)
            ideal["keepFromCurrent"] = len(keep)
        decorate(ideal.get("squad"))
        attach_analyses(ideal, [p["playerId"] for p in ideal.get("squad", [])])
        return ideal

    # Before these deadlines the squad isn't locked — every change is free, so
    # the planner shouldn't be pricing in −4 hits for the 3rd+ move.
    ft_effective = 15 if pre_season else free_transfers
    starters = {pk.player_id for pk in picks if pk.is_starter}
    captain = next((pk.player_id for pk in picks if pk.is_captain), None)

    def advise(whom: list[OptPlayer], transfers: list[dict] | None) -> dict:
        return optimise(
            whom, pool, matchday=matchday, bank=bank, free_transfers=ft_effective, horizon=horizon,
            current_starter_ids=starters or None, current_captain_id=captain, early=early, transfers=transfers)

    out, about = advise(squad, new_squad(squad, pool, bank, matchday=matchday) if pre_season else None), squad
    moves = out["transfers"]
    # After the league phase the squad of the last round has players whose club is out.
    # So until you've told the app who came in, the eleven, the bench and the captain are
    # those after the suggested transfers. With more than a few it's a whole new squad.
    out["withTransfers"] = bool(moves) and not rebuilt and (matchday > rules.LEAGUE_PHASE or len(moves) > rules.SOME)
    out["rebuild"] = out["withTransfers"] and len(moves) > rules.SOME
    if out["withTransfers"]:
        gone = {t["out"]["playerId"] for t in moves}
        about = [p for p in squad if p.player_id not in gone]
        about += [op for t in moves if (op := mk(t["in"]["playerId"], True))]
        out |= advise(about, moves) | {"baselineXpts": round(xi_plus_captain(squad), 2)}
    if out["rebuild"]:
        ideal = suggest_initial_squad(about, matchday=matchday, horizon=horizon, budget=budget)
        role = {p["playerId"]: p for p in out["bestXI"]}
        for p in ideal["squad"]:
            starts = role.get(p["playerId"], {})
            p |= {"isStarter": bool(starts), "isCaptain": starts.get("isCaptain", False), "isVice": starts.get("isVice", False)}
    out["preSeason"] = False
    out["deadlineOpen"] = pre_season  # squad not locked yet — free to change
    out["freeTransfers"] = free_transfers
    out["freeTransfersSure"] = sure
    out["saveOne"] = _save_one(db, squad, pool, [
        op for p in players if (op := mk(p.uefa_player_id, False, matchday + 1)) and op.xpts > 0
    ], proj_by_md.get(matchday + 1, []), matchday, bank, free_transfers)
    if ideal and ("wildcard" not in played or matchday in rules.UNLIMITED):
        owned = {p.player_id for p in squad}
        ideal["changesFromCurrent"] = 15 - sum(1 for p in ideal["squad"] if p["playerId"] in owned)
        out["idealSquad"] = ideal

    decorate(out.get("bestXI"))
    decorate(out.get("bench"))
    if out.get("idealSquad"):
        decorate(out["idealSquad"].get("squad"))
    for t in out.get("transfers") or []:
        for side in ("in", "out"):
            if isinstance(t.get(side), dict):
                decorate([t[side]])

    attach_analyses(out, [p.player_id for p in about], free_transfers, played,
                    before=None if pre_season else [p.player_id for p in squad])
    return out


def _locked(matchday: int) -> bool:
    from fantasy.core.database import session_factory
    from fantasy.leagues.ucl import team

    with session_factory()() as session:
        return team.locked(session, matchday)


def _plan_team(matchday: int) -> tuple[Sequence[SquadPick], float, int, bool, dict[str, int], bool]:
    """What the advice for a matchday starts from: your squad, bank and free transfers
    (and whether those are certain), the chips you've played, and whether you've
    told the app who came in."""
    from fantasy.core.database import session_factory
    from fantasy.leagues.ucl import team

    with session_factory()() as session:
        mine = team.planned(session, matchday)
        return (mine.picks, mine.bank, *team.free_transfers(session, matchday), team.chips(session),
                team.rebuilt(session, matchday))


def replan() -> None:
    """The advice again, for a squad you just changed: from what the last update
    stored, without asking UEFA anything."""
    db = DB(Env.load().database_url)
    try:
        _replan(db)
    finally:
        db.close()


def _replan(db: DB) -> None:
    matchday = int((db.get_league("ucl") or {}).get("current_round") or 1)
    fixtures, params = db.load_fixtures(), ModelParams.load(db.get_settings([Keys.MODEL_PARAMS]).get(Keys.MODEL_PARAMS))
    mds = [md for md in sorted({f.matchday for f in fixtures if f.matchday >= matchday}) if db.has_projections(md)]
    proj = {md: db.load_projections(md) for md in mds}
    if matchday not in proj:
        return
    plan_md = _plan_matchday(matchday, _locked(matchday), proj, fixtures)
    if plan_md is None:
        return
    players, form = db.load_players(), db.load_player_form()
    _drop_namesakes(players, form, {})
    opt = _optimizer(db, players, db.load_teams(), proj, plan_md, params, form)
    if opt:
        if plan_md != matchday:
            opt["lockedMatchday"] = matchday
        db.put_document(Docs.UCL_OPTIMIZER, opt)


def _save_one(db, squad, pool, everyone, following, matchday: int, bank: float, free: int) -> dict | None:
    """Using every free transfer now against saving one, for a matchday before
    one whose matches all start together. None when there's nothing to compare."""
    from fantasy.leagues.ucl.model import saving

    fixtures, soon = db.load_fixtures(), matchday + 1
    first = min((f.kickoff for f in fixtures if f.matchday == matchday and f.kickoff), default=None)
    kickoffs = [f.kickoff for f in fixtures if f.matchday == soon and f.kickoff]
    saves = rules.free_transfers(soon, unused=1) > rules.free_transfers(soon)
    if not (free and saves and following and first and first > datetime.now(UTC)
            and len(kickoffs) > 1 and len(set(kickoffs)) == 1):
        return None
    plans = saving.compare(
        squad, pool, everyone, {pr.player_id: saving.Next(pr.xpts, pr.p_start) for pr in following},
        matchday=matchday, bank=bank, free=free)
    shown = [p for p in plans if len(p.in_) == free][:1] + [p for p in plans if len(p.in_) < free][:3]

    def rows(ps):
        return [{"playerId": p.player_id, "name": p.name, "team": p.team, "position": p.position, "price": p.price}
                for p in ps]

    return {"matchday": soon, "kickoff": kickoffs[0].isoformat(), "free": free, "plans": [
        {"out": rows(p.out), "in": rows(p.in_), "left": p.left, "now": round(p.now, 2), "later": round(p.later, 2)}
        for p in shown]}


def _plan_row(o, owned: bool, fx_md: dict, club_of: dict) -> dict:
    ctx = fx_md.get(club_of.get(o.player_id))
    return {
        "playerId": o.player_id, "name": o.name, "team": o.team,
        "position": o.position, "price": o.price, "xpts": round(o.xpts, 2),
        "owned": owned,
        "opp": ctx[0] if ctx else None,
        "home": ctx[1] if ctx else None,
        "fdr": ctx[2] if ctx else None,
        "mdDay": ctx[3] if ctx else None,
    }


def _print_top(projections, players, n=20):
    name = {p.uefa_player_id: p.name for p in players}
    _log(f"top {n} projected:")
    for pr in sorted(projections, key=lambda x: -x.xpts)[:n]:
        _log(f"  {pr.xpts:5.2f}  {name.get(pr.player_id, pr.player_id)}")
