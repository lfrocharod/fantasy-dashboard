"""`fantasy` — one entry point for every job: locally, on the home runner, in the
Vercel build (migrations) and in the compose stack.

    fantasy sync ucl [--mode fast|full|live] [--if-live]   # Champions League
    fantasy sync fpl | nfl | nba                           # board + league sync
    fantasy sync all [--mode fast|full]                    # every league
    fantasy draft-board --sport nfl --sync --loop 15       # draft-night pick tracker
    fantasy calibrate [--matchday N] [--played-only]       # grade the UCL model
    fantasy cloud-secrets                                  # set up the cloud sync
    fantasy db upgrade | current | stamp REV               # Alembic migrations
    fantasy ml backtest | train                            # the learned FPL points model
    fantasy nba snapshot --league-id ID --season Y --out F # raw ESPN basketball JSON (dev)
    fantasy serve [--port 8000] [--reload]                 # the API (+ built SPA)

Configuration comes from the environment, falling back to $FANTASY_ENV_FILE or
./.env (see .env.example). A league that fails is logged and the others still
run, then gets one more try; the exit code is non-zero if that fails too.
"""

from __future__ import annotations

import argparse
import functools
import os
import sys
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from fantasy.config import load_env_file
from fantasy.core import joblog

if TYPE_CHECKING:
    from fantasy.core.db import DB

LEAGUES = ("ucl", "fpl", "nfl", "nba")
RETRY_AFTER = 60  # seconds before a failed league's second try
BACKUP_AFTER = 2.0  # hours: older than this, a league synced elsewhere is synced here


def _log(msg: str) -> None:
    print(f"[fantasy] {msg}", flush=True)


# ---- sync ---------------------------------------------------------------------


def _sync_ucl(args: argparse.Namespace) -> int:
    from fantasy.config import Env
    from fantasy.core.db import DB
    from fantasy.leagues.ucl import live_window, pipeline

    mode = getattr(args, "mode", "fast")
    if getattr(args, "if_live", False) and not live_window.should_run_live():
        # Nothing in play: exit before touching the network or the database.
        return 0
    ns = argparse.Namespace(
        matchday=getattr(args, "matchday", None),
        skip_sources=mode != "full",
        live=mode == "live",
        samples=getattr(args, "samples", None),
        dry_run=getattr(args, "dry_run", False),
    )
    if ns.dry_run:
        return pipeline.run(ns)
    db = DB(Env.load().database_url)
    try:
        with db.sync_lock("ucl", getattr(args, "wait", 120)) as held:
            return 0 if _filled_in(db, "ucl", args, held) else pipeline.run(ns)
    finally:
        db.close()


def _filled_in(db: DB, sport: str, args: argparse.Namespace, held: bool) -> bool:
    """For a sync that only runs when the data is older than `min_age` hours: is
    another one still at it, or did it just finish?"""
    min_age = getattr(args, "min_age", None)
    if min_age is None:
        return False
    age = (db.data_ages() if sport == "ucl" else db.board_ages()).get(sport)
    if held and (_just_started(db, sport) if age is None else age > min_age):
        return False
    args.skipped = True
    _log(f"   {sport.upper()} is being synced elsewhere — nothing to do")
    return True


def _just_started(db: DB, sport: str) -> bool:
    """No data, as a league nobody uses has none, but because its new season was started in Settings."""
    from fantasy import season

    return bool(((db.get_document(season.KEY) or {}).get(sport) or {}).get("started"))


def _overdue(leagues: list[str], late: list[str]) -> int:
    """Add to `late` those of `leagues` whose data is more than BACKUP_AFTER hours old. One
    without data isn't in use, so it isn't overdue."""
    from fantasy.config import Env
    from fantasy.core.db import DB

    db = DB(Env.load().database_url)
    try:
        ages = db.board_ages()
    finally:
        db.close()
    late += [lg for lg in leagues if ages.get(lg, 0.0) > BACKUP_AFTER]
    for lg in late:
        _log(f"{lg.upper()} data is {ages[lg]:.0f}h old — syncing it here")
    return 0


def _sync_draft(sport: str, args: argparse.Namespace) -> int:
    from fantasy.config import Env
    from fantasy.core.db import DB
    from fantasy.leagues.draft import sync

    env = Env.load()
    db = DB(env.database_url)
    try:
        with db.sync_lock(sport, getattr(args, "wait", 120)) as held:
            if _filled_in(db, sport, args, held):
                return 0
            sync.build_board(db, sport, sync.config_for(db, sport), env)
            if not getattr(args, "board_only", False):
                sync.sync_picks(db, env, sport, sync.config_for(db, sport))
    finally:
        db.close()
    return 0


def _sync_nba(args: argparse.Namespace) -> int:
    from fantasy.config import Env
    from fantasy.core.db import DB
    from fantasy.leagues.nba import sync

    env = Env.load()
    db = DB(env.database_url)
    try:
        with db.sync_lock("nba", getattr(args, "wait", 120)) as held:
            return 0 if _filled_in(db, "nba", args, held) else sync.run(db, env)
    finally:
        db.close()


def _predict_fpl() -> int:
    from fantasy.config import Env
    from fantasy.core.db import DB
    from fantasy.leagues.draft import sync

    db = DB(Env.load().database_url)
    try:
        sync.predict_fpl(db)
    finally:
        db.close()
    return 0


def _season_wants(sport: str, phase: str) -> bool:
    """A finished season is left alone, but for one update a day in its last week."""
    from fantasy import season

    if phase == "active":
        return True
    if phase == "wrapup" and (hours := season.age(sport)) is not None and hours < season.DAILY:
        _log(f"── {sport.upper()}: the season is over, and today's update is done")
        return False
    if phase != "wrapup":
        _log(f"── {sport.upper()}: the season is over")
    return phase == "wrapup"


def _run_isolated(label: str, fn: Callable[[], int]) -> bool:
    _log(f"── {label} " + "─" * max(4, 60 - len(label)))
    started = time.monotonic()
    try:
        rc = fn()
    except Exception as e:  # noqa: BLE001 - one league failing must not stop the rest
        joblog.print_exception(e)
        rc = 1
    took = time.monotonic() - started
    _log(f"   {'✓' if rc == 0 else '✗'} {label} ({took:.0f}s)")
    return rc == 0


def sync_league(lg: str, args: argparse.Namespace) -> bool:
    ok = _sync_one(lg, args)
    if ok:
        from fantasy import advice

        _log(f"   {advice.record(lg)}")
        if lg == "ucl":
            from fantasy.leagues.ucl import official, question

            _log(f"   {official.step()}")
            _log(f"   {question.step()}")
    return ok


def _sync_one(lg: str, args: argparse.Namespace) -> bool:
    if lg == "ucl":
        return _run_isolated("Champions League", functools.partial(_sync_ucl, args))
    if lg == "nba":
        return _run_isolated("NBA", functools.partial(_sync_nba, args))
    return _run_isolated(lg.upper(), functools.partial(_sync_draft, lg, args))


def cmd_sync(args: argparse.Namespace) -> int:
    if args.league == "all":
        wanted = [x.strip() for x in os.environ.get("FANTASY_LEAGUES", ",".join(LEAGUES)).split(",")]
        from fantasy import season

        phases = season.current()
        jobs = {lg: args for lg in LEAGUES if lg in wanted and _season_wants(lg, phases[lg])}
        failed = [lg for lg in jobs if not sync_league(lg, args)]
        # Leagues synced elsewhere (GitHub), when that hasn't happened for a while.
        # Only the home machine, which has the Champions League, fills in.
        others = [lg for lg in LEAGUES if lg not in wanted and "ucl" in wanted and phases[lg] == "active"]
        late: list[str] = []
        checked = not others or _run_isolated("Other leagues' age", lambda: _overdue(others, late))
        jobs |= dict.fromkeys(late, argparse.Namespace(**{**vars(args), "min_age": BACKUP_AFTER}))
        failed += [lg for lg in late if not sync_league(lg, jobs[lg])]
        if failed:
            _log(f"retrying in {RETRY_AFTER}s: {', '.join(failed)}")
            time.sleep(RETRY_AFTER)
            failed = [lg for lg in failed if not sync_league(lg, jobs[lg])]
        if not checked:
            failed.append("the other leagues' age")
        if "fpl" not in wanted and phases["fpl"] == "active":  # its board is synced elsewhere; the trained model is here
            _run_isolated("FPL model", _predict_fpl)
        from fantasy import daily

        _log(daily.send())
        if failed:
            _log(f"done, with failures: {', '.join(failed)}")
            return 1
        _log("done — all leagues refreshed")
        return 0
    if args.league == "ucl":
        return _sync_ucl(args)
    if args.league == "nba":
        return _sync_nba(args)
    return _sync_draft(args.league, args)


# ---- other commands -------------------------------------------------------------


def cmd_draft_board(args: argparse.Namespace) -> int:
    from fantasy.config import Env
    from fantasy.core.db import DB
    from fantasy.leagues.draft import sync

    env = Env.load()
    db = DB(env.database_url)
    sync.build_board(db, args.sport, sync.config_for(db, args.sport), env)
    if args.sync:
        sync.sync_picks(db, env, args.sport, sync.config_for(db, args.sport))
    if args.loop:
        _log(f"looping every {args.loop}s — Ctrl-C to stop")
        try:
            while True:
                time.sleep(args.loop)
                if args.sync:
                    sync.sync_picks(db, env, args.sport, sync.config_for(db, args.sport))
        except KeyboardInterrupt:
            _log("stopped")
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    from fantasy.config import Env
    from fantasy.core.db import DB
    from fantasy.leagues.ucl import calibrate

    db = DB(Env.load().database_url)
    print(calibrate.report(calibrate.fetch_rows(db, args.matchday, args.played_only)))
    return 0


def cmd_db(args: argparse.Namespace) -> int:
    from fantasy.core import migrations

    if args.action == "upgrade":
        migrations.upgrade(args.revision or "head")
    elif args.action == "current":
        migrations.current()
    elif args.action == "stamp":
        if not args.revision:
            raise SystemExit("stamp needs a revision")
        migrations.stamp(args.revision)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    if args.action == "record":
        from fantasy.demo.record import record

        print(record())
    else:
        from fantasy.demo.seed import seed

        seed()
        _log("demo data seeded")
    return 0


def cmd_ml(args: argparse.Namespace) -> int:
    from fantasy.ml import cli as ml_cli  # pandas / scikit-learn only when asked for

    return ml_cli.run(args)


def cmd_nba_snapshot(args: argparse.Namespace) -> int:
    """League + player pool + NBA schedule as raw ESPN JSON, using the ESPN
    login stored in the database (NBA's own, else the NFL one). The cookies are
    never printed or written out; the file holds league data only (mode 600)."""
    import json
    from datetime import UTC, datetime
    from pathlib import Path

    from fantasy.config import Env
    from fantasy.core.db import DB
    from fantasy.leagues.nba import espn, sync

    env = Env.load()
    db = DB(env.database_url)
    try:
        s2, swid = sync.cookies(db, env)
    finally:
        db.close()
    if not (s2 and swid):
        _log("no ESPN cookies stored (NBA or NFL setup) — a private league will refuse this")
    with espn.client(s2, swid) as c:
        league = espn.fetch_league(c, args.season, args.league_id)
        players = espn.fetch_players(c, args.season, args.league_id)
        schedule = espn.fetch_pro_schedule(c, args.season)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.touch(mode=0o600, exist_ok=True)
    out.write_text(json.dumps({"fetched_at": datetime.now(UTC).isoformat(), "league": league,
                               "players": players, "pro_schedule": schedule}))
    sett = league.get("settings", {})
    _log(f"saved {out}: '{sett.get('name')}' · "
         f"{sett.get('scoringSettings', {}).get('scoringType')} · {len(league.get('teams', []))} teams · "
         f"{len(players)} players")
    return 0


def cmd_cloud_secrets(args: argparse.Namespace) -> int:
    from fantasy import cloud_secrets

    return cloud_secrets.main(args.env_file)


def cmd_openapi(args: argparse.Namespace) -> int:
    """Print the API's OpenAPI schema (the frontend generates its client from it)."""
    import json

    from fantasy.api.main import create_app

    print(json.dumps(create_app().openapi(), indent=2, sort_keys=True))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "fantasy.api.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
    return 0


# ---- parser ---------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="fantasy", description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--env-file", help="KEY=VALUE file to load (default: $FANTASY_ENV_FILE or ./.env)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sync", help="pull a league's data, rebuild projections, write the database")
    s.add_argument("league", choices=(*LEAGUES, "all"))
    s.add_argument(
        "--mode",
        choices=("fast", "full", "live"),
        default="fast",
        help="UCL only — fast: feeds + projections (~1 min); full: + the recent-form "
        "scrape; live: matchday refresh (~15 s)",
    )
    s.add_argument(
        "--if-live",
        action="store_true",
        help="UCL only — exit immediately unless a match is in play (for a frequent timer)",
    )
    s.add_argument("--matchday", type=int, default=None, help="UCL only — force a matchday")
    s.add_argument("--samples", default=None, help="UCL only — read feeds from a samples dir")
    s.add_argument("--dry-run", action="store_true", help="UCL only — no database writes")
    s.add_argument("--board-only", action="store_true", help="FPL/NFL only — skip the league sync")
    s.set_defaults(func=cmd_sync)

    cs = sub.add_parser("cloud-secrets", help="give the cloud sync its secrets (docs/cloud-sync.md)")
    cs.set_defaults(func=cmd_cloud_secrets)

    d = sub.add_parser("draft-board", help="draft-night board + live pick sync")
    d.add_argument("--sport", choices=("nfl", "fpl"), default="nfl")
    d.add_argument("--sync", action="store_true")
    d.add_argument("--loop", type=int, default=0, help="repeat the pick sync every N seconds")
    d.set_defaults(func=cmd_draft_board)

    c = sub.add_parser("calibrate", help="grade UCL projections against real matchday points")
    c.add_argument("--matchday", type=int, default=None)
    c.add_argument("--played-only", action="store_true")
    c.set_defaults(func=cmd_calibrate)

    m = sub.add_parser("db", help="database migrations (Alembic)")
    m.add_argument("action", choices=("upgrade", "current", "stamp"))
    m.add_argument("revision", nargs="?", default=None)
    m.set_defaults(func=cmd_db)

    dm = sub.add_parser("demo", help="the public demo dataset")
    dm.add_argument("action", choices=("record", "seed"),
                    help="record: refresh the public snapshots; seed: build the demo database "
                    "(WIPES league data in $DATABASE_URL)")
    dm.set_defaults(func=cmd_demo)

    ml = sub.add_parser("ml", help="the learned FPL points model (needs the ml extra)")
    msub = ml.add_subparsers(dest="ml_cmd", required=True)
    mb = msub.add_parser("backtest", help="walk-forward backtest → docs/ml/fpl-backtest.md")
    mb.add_argument("--block", type=int, default=4, help="retrain every N gameweeks")
    mb.add_argument("--out", default=None, help="report path (default: docs/ml/fpl-backtest.md)")
    mb.add_argument("--report-only", action="store_true",
                    help="rewrite the report from the last run's cached predictions")
    mb.set_defaults(func=cmd_ml)
    ms = msub.add_parser("starts", help="fit and test the FPL start chances (docs/ml/fpl-starts.md)")
    ms.add_argument("data", help="a copy of github.com/olbauday/FPL-Core-Insights")
    ms.set_defaults(func=cmd_ml)
    mn = msub.add_parser("news", help="fit and test what team news adds to them (docs/ml/fpl-news.md)")
    mn.add_argument("data", help="a copy of github.com/olbauday/FPL-Core-Insights")
    mn.add_argument("news", nargs="?", help="a JSON file of the kept articles; without it, the database's")
    mn.set_defaults(func=cmd_ml)
    mt = msub.add_parser("train", help="fit on all history and save the model")
    mt.set_defaults(func=cmd_ml)

    nb = sub.add_parser("nba", help="ESPN fantasy basketball tools")
    nsub = nb.add_subparsers(dest="nba_cmd", required=True)
    ns = nsub.add_parser("snapshot", help="save the league's raw ESPN data to a file (for development)")
    ns.add_argument("--league-id", required=True)
    ns.add_argument("--season", type=int, required=True)
    ns.add_argument("--out", required=True)
    ns.set_defaults(func=cmd_nba_snapshot)

    o = sub.add_parser("openapi", help="print the OpenAPI schema (no server needed)")
    o.set_defaults(func=cmd_openapi)

    v = sub.add_parser("serve", help="run the API")
    v.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    v.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    v.add_argument("--reload", action="store_true")
    v.set_defaults(func=cmd_serve)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_env_file(args.env_file)
    joblog.install()
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
