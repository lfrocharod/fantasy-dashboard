"""Every league synced on Vercel, about once an hour (docs/vercel-sync.md).

Vercel's scheduler starts `run` through a service of its own (`sync` in
vercel.json) that has no web address, so nobody else can. It does nothing unless VERCEL_SYNC is "1" on the
production deployment.

A league the home machine or GitHub has just synced is left alone, which also
settles overlapping and repeated runs: each league has a lock in the database,
and its age is read again after waiting for it. The free plan's processor time is
limited, so a league that fails waits for the next run instead of a second try. For the
same reason the Champions League is updated once a day while no matchday is near.
"""

from __future__ import annotations

import argparse
import logging
import os
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

import httpx
from fastapi import FastAPI, Header

if TYPE_CHECKING:
    from fantasy.core.db import DB

LEAGUES = ("fpl", "nfl", "nba", "ucl")
SYNC_AFTER = 0.5  # hours: younger data is left alone. Two runs can start 45 minutes apart
FRESH = 2.0  # hours: what the check-in vouches for, and how long a failing league stays quiet
CLOSE_AFTER = 10 / 60  # hours: around a Champions League deadline, and during its matches
NOW_AFTER = 2 / 60  # hours: the button on Home does nothing for data younger than this
DAILY_FRESH = 26.0  # hours: the same for a league on a quiet day of its own
MODEL_OLD = 50.0  # hours: two daily predictions in a row didn't come
KEEP_DAYS = 60  # of timings
NBA_CHECK, UCL_CHECK = "nba-check", "ucl-check"  # how the names of their schedules in vercel.json begin
TIMES, TOLD = "sync.times", "sync.told"  # keys in `documents`


class SyncFailed(RuntimeError):
    """Makes Vercel show the run as failed. Names leagues by sport only."""


def switched_on() -> bool:
    return os.environ.get("VERCEL_SYNC") == "1" and os.environ.get("VERCEL_ENV") == "production"


def run() -> str:
    if not switched_on():
        return "off"
    # httpx logs every address it asks for, and those hold league ids
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)

    from fantasy import cli, daily, season
    from fantasy.leagues.fpl import news

    began = time.monotonic()
    failed: list[str] = []
    spent: dict[str, tuple[float, float]] = {}  # league: seconds, and seconds of processor time
    phases = season.current()
    for lg in LEAGUES:
        if season.resting(phases[lg]):
            continue
        after = season.DAILY if phases[lg] == "wrapup" else _ucl_after() if lg == "ucl" else SYNC_AFTER
        args = argparse.Namespace(min_age=after)
        wall, cpu = time.monotonic(), time.process_time()
        if not cli.sync_league(lg, args):
            failed.append(lg)
        if not getattr(args, "skipped", False):
            spent[lg] = (time.monotonic() - wall, time.process_time() - cpu)
    print(f"[fantasy] {daily.send()}", flush=True)
    if phases["fpl"] == "active":
        wall, cpu = time.monotonic(), time.process_time()
        found = news.run()
        print(f"[fantasy] {found}", flush=True)
        if found != news.OFF:
            spent["news"] = (time.monotonic() - wall, time.process_time() - cpu)
    said = report(failed, spent, time.monotonic() - began, datetime.now(daily.ZONE), phases)
    print(f"[fantasy] {said}", flush=True)
    print(f"[fantasy] {check_in(failed, phases, told='not saved' not in said)}", flush=True)
    print(f"[fantasy] {season.next_seasons()}", flush=True)
    if failed:
        raise SyncFailed(", ".join(failed))
    return "synced"


def _ucl_gap() -> timedelta:
    """How far apart Champions League updates may be right now."""
    from sqlalchemy import select

    from fantasy.core import models as M
    from fantasy.core.database import session_factory
    from fantasy.leagues.ucl import timing

    with session_factory()() as session:
        league = session.get(M.League, "ucl")
        if league is None or league.current_round is None:
            return timing.QUIET
        kickoffs = session.scalars(select(M.Fixture.kickoff).where(
            M.Fixture.matchday == league.current_round, M.Fixture.kickoff.is_not(None)))
        return timing.every(datetime.now(UTC), league.deadline, [k for k in kickoffs if k])


def _ucl_after() -> float:
    """How old, in hours, the Champions League data has to be for the hourly run to
    update it. On a quiet day the day's first run does, and the ones after a failure.
    Never raises: then it's updated like the others, and says itself what's wrong."""
    from fantasy import daily
    from fantasy.config import Env
    from fantasy.core.db import DB
    from fantasy.leagues.ucl import timing

    try:
        gap = _ucl_gap()
        if gap == timing.CLOSE:
            return CLOSE_AFTER
        if gap == timing.NEAR:
            return SYNC_AFTER
        db = DB(Env.load().database_url)
        try:
            today = (db.get_document(TIMES) or {}).get(datetime.now(daily.ZONE).date().isoformat()) or {}
            failing = ((db.get_document(TOLD) or {}).get("ucl") or [0])[0]
        finally:
            db.close()
        return DAILY_FRESH if "ucl" in today and not failing else SYNC_AFTER
    except Exception as e:  # noqa: BLE001
        print(f"[fantasy] Champions League calendar: not read ({type(e).__name__})", flush=True)
        return SYNC_AFTER


def _fresh() -> dict[str, float]:
    """{league: how old its data may get, in hours}, where that isn't FRESH."""
    from fantasy.leagues.ucl import timing

    return {"ucl": DAILY_FRESH} if _ucl_gap() == timing.QUIET else {}


def sync_now(sport: str) -> Literal["synced", "fresh", "failed"]:
    """One league, for the button on Home. Two minutes after an update, or while
    another one runs, it leaves the league alone."""
    from fantasy import cli

    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    args = argparse.Namespace(min_age=NOW_AFTER, wait=1)
    if not cli.sync_league(sport, args):
        return "failed"
    return "fresh" if getattr(args, "skipped", False) else "synced"


def check_in(failed: Sequence[str] = (), phases: Mapping[str, str] | None = None,
             told: bool = False) -> str:
    """Tell healthchecks.io that the hourly run is alive. `told`: `report` looks after
    leagues that fail, so that the phone hears of one failure once, not from both.
    Without a phone channel, this only checks in when every league synced and its
    data is fresh, whoever synced it. A finished season has nothing to be late with.
    Never raises, and never says where it reports to."""
    url = os.environ.get("HEALTHCHECK_URL")
    if not url:
        return "check-in: off"
    from fantasy.core import notify

    told = told and notify.configured()
    if failed and not told:
        return f"check-in: not sent, failed: {', '.join(failed)}"
    try:
        from fantasy.config import Env
        from fantasy.core.db import DB

        db = DB(Env.load().database_url)
        try:
            on = [lg for lg in LEAGUES if (phases or {}).get(lg, "active") == "active"]
            ages = {lg: h for lg, h in db.data_ages().items() if lg in on}
            fresh = _fresh() if "ucl" in on else {}
        finally:
            db.close()
        old = [lg for lg, hours in ages.items() if hours > fresh.get(lg, FRESH)]
        if not told and (old or (on and not ages)):
            return f"check-in: not sent, old data: {', '.join(old) or 'none at all'}"
        httpx.get(url, timeout=10).raise_for_status()
        return "check-in: sent"
    except Exception as e:  # noqa: BLE001 - the sync itself is done
        return f"check-in: not delivered ({type(e).__name__})"


def report(
    failed: Sequence[str], spent: Mapping[str, tuple[float, float]], took: float, now: datetime,
    phases: Mapping[str, str] | None = None,
) -> str:
    """Save what each league's sync took, and tell the phone which league keeps
    failing. Never raises.

    `sync.times` is {day: {league: [syncs, seconds, processor seconds]}} ("model" is
    the daily FPL model, "nba check" and "ucl check" those between the hourly runs), with the
    whole run under "run": that one also has starting up and the runs that found
    nothing to do. Collecting FPL team news counts under "news".

    A league misses an update when its sync failed or its data is over FRESH hours
    old (a day, for the Champions League between matchdays). After two in a row the phone is told once, from 8:00 (a miss is often put
    right by the next run), and once more when the league works again. The same goes
    for the FPL model's predictions once they are over two days old."""
    global _counted
    try:
        from fantasy import daily
        from fantasy.config import Env
        from fantasy.core import notify
        from fantasy.core.db import DB

        db = DB(Env.load().database_url)
        try:
            day = now.date().isoformat()
            total = time.process_time()
            _count(db, day, {**spent, "run": (took, total - _counted)})
            _counted = total

            on = [lg for lg in LEAGUES if (phases or {}).get(lg, "active") == "active"]
            before, ages = db.get_document(TOLD) or {}, db.data_ages()
            fresh = _fresh() if "ucl" in on else {}
            missed = {lg: (before.get(lg) or [0, False])[0] + 1 for lg in on
                      if lg in failed or ages.get(lg, 0.0) > fresh.get(lg, FRESH)}
            told = {lg for lg, (_, was_told) in before.items() if was_told and lg in on}  # a season's end is no recovery
            if now.hour >= daily.FROM_HOUR:
                tell = [lg for lg, n in missed.items() if n >= 2 and lg not in told]
                if tell and notify.notify(
                    f"Fantasy: {_names(tell)} not updating",
                    f"{_names(tell)} missed two updates in a row. It's tried again every hour, and you'll "
                    "hear when it works.", tags="warning",
                ):
                    told |= set(tell)
                back = sorted(told - missed.keys())
                if back and notify.notify(
                    f"Fantasy: {_names(back)} updating again", "Nothing for you to do.", tags="white_check_mark",
                ):
                    told -= set(back)
            counts = {lg: [missed.get(lg, 0), lg in told] for lg in sorted({*missed, *told})}
            if "fpl" in on and _model_told(db, was_told="model" in before, now=now):
                counts["model"] = [0, True]
            db.put_document(TOLD, counts)
        finally:
            db.close()
        return "times: " + (", ".join(f"{lg} {w:.0f}s ({c:.1f}s cpu)" for lg, (w, c) in spent.items()) or "all skipped")
    except Exception as e:  # noqa: BLE001 - the sync itself is done
        return f"times: not saved ({type(e).__name__})"


def _model_told(db: DB, was_told: bool, now: datetime) -> bool:
    """Whether the phone knows that the FPL predictions are old. Tells it, once."""
    from fantasy import daily
    from fantasy.core import notify

    old = (db.predictions_age("fpl", "ml") or 0.0) > MODEL_OLD
    if old == was_told or now.hour < daily.FROM_HOUR:
        return was_told
    if old:
        return notify.notify(
            "Fantasy: FPL predictions are two days old",
            "The daily job that makes them keeps failing. FPL goes on with the last ones, and you'll hear "
            "when it works.", tags="warning")
    return not notify.notify("Fantasy: FPL predictions updating again", "Nothing for you to do.",
                             tags="white_check_mark")


def _count(db: DB, day: str, spent: Mapping[str, tuple[float, float]]) -> None:
    times = db.get_document(TIMES) or {}
    today = times.setdefault(day, {})
    for name, (wall, cpu) in spent.items():
        n, w, c = today.get(name, (0, 0, 0))
        today[name] = [n + 1, round(w + wall, 1), round(c + cpu, 2)]
    db.put_document(TIMES, {d: times[d] for d in sorted(times)[-KEEP_DAYS:]})


_counted = 0.0  # processor time of this process already in `sync.times`


def _names(leagues: Sequence[str]) -> str:
    return " and ".join("Champions League" if lg == "ucl" else lg.upper() for lg in leagues)


def nba_check() -> str:
    """Between the hourly syncs of a game evening: a starter ruled out brings a sync
    at once, and the phone message with who to play instead. If that sync fails, the
    next check finds the same news again."""
    global _counted
    if not switched_on():
        return "off"
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)

    from fantasy import cli, daily, season
    from fantasy.config import Env
    from fantasy.core.database import session_factory
    from fantasy.core.db import DB
    from fantasy.leagues.nba import late

    began = time.monotonic()
    env = Env.load()
    db = DB(env.database_url)
    try:
        with session_factory()() as session:
            if season.phases(session)["nba"] != "active":
                return "season over"
            out = late.check(session, db, env)
        if out is None:
            result = "nobody left to play today"
        elif not out:
            result = "no news"
        elif cli.sync_league("nba", argparse.Namespace(min_age=0)):
            result = daily.send()
        else:
            raise SyncFailed("nba")
        total = time.process_time()
        _count(db, datetime.now(daily.ZONE).date().isoformat(),
               {"nba check": (time.monotonic() - began, total - _counted)})
        _counted = total
        return result
    except SyncFailed:
        raise
    except Exception as e:
        # the message could hold an address; the kind of error is enough to go by
        raise SyncFailed(f"NBA check ({type(e).__name__})") from None
    finally:
        db.close()


def ucl_check() -> str:
    """Between the hourly syncs: from 90 minutes before a deadline and 80 before a
    match day's first kickoff, for the team sheets, and during matches, for the live
    points. Otherwise nothing."""
    global _counted
    if not switched_on():
        return "off"
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)

    from sqlalchemy import select

    from fantasy import cli, daily, season
    from fantasy.config import Env
    from fantasy.core import models as M
    from fantasy.core.database import session_factory
    from fantasy.core.db import DB
    from fantasy.leagues.ucl import timing
    from fantasy.leagues.ucl.live_window import in_live_window

    began = time.monotonic()
    try:
        with session_factory()() as session:
            if season.phases(session)["ucl"] != "active":
                return "season over"
            kickoffs = [k for k in session.scalars(select(M.Fixture.kickoff)) if k]
            league = session.get(M.League, "ucl")
            still = bool(league and league.deadline and league.deadline > datetime.now(daily.ZONE))
        if _ucl_gap() != timing.CLOSE:
            return "nothing on"
        # the short update makes no new line-up or transfers, and until the deadline those still count
        args = argparse.Namespace(min_age=CLOSE_AFTER, mode="live" if in_live_window(kickoffs) and not still else "fast")
        done = cli.sync_league("ucl", args)
        db = DB(Env.load().database_url)
        try:
            total = time.process_time()
            _count(db, datetime.now(daily.ZONE).date().isoformat(),
                   {"ucl check": (time.monotonic() - began, total - _counted)})
            _counted = total
        finally:
            db.close()
    except Exception as e:
        # the message could hold an address; the kind of error is enough to go by
        raise SyncFailed(f"Champions League check ({type(e).__name__})") from None
    if not done:
        raise SyncFailed("ucl")
    return "updated already" if getattr(args, "skipped", False) else "synced"


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.api_route("/{path:path}", methods=["POST"])
def scheduled_run(path: str, schedule: str = Header("", alias="ce-vssschedulename")) -> dict[str, str]:
    """One private function for all of them. Vercel names the schedule in a header."""
    if schedule.startswith(NBA_CHECK):
        result = nba_check()
        print(f"[fantasy] NBA check: {result}", flush=True)
        return {"result": result}
    if schedule.startswith(UCL_CHECK):
        result = ucl_check()
        print(f"[fantasy] Champions League check: {result}", flush=True)
        return {"result": result}
    result = run()
    print(f"[fantasy] scheduled sync: {result}", flush=True)
    return {"result": result}


# ---- the FPL model, once a day in a service of its own (model/ at the top of the repository) ------


def model_run() -> str:
    """Predict the FPL gameweeks ahead; the next sync mixes them into the board. It
    trains first if the database has no model for this season (fantasy/ml/stored.py)."""
    if not switched_on():
        return "off"
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    os.environ.setdefault("FANTASY_CACHE_DIR", "/tmp/fantasy")  # the only place it can write

    from fantasy import daily, season
    from fantasy.config import Env
    from fantasy.core.db import DB
    from fantasy.leagues.draft import sync

    if season.current()["fpl"] != "active":
        return "season over"
    began = time.monotonic()
    db = DB(Env.load().database_url)
    try:
        sync.predict_fpl(db, stored=True)
        _count(db, datetime.now(daily.ZONE).date().isoformat(),
               {"model": (time.monotonic() - began, time.process_time())})
    except Exception as e:
        # the message could hold an address; the kind of error is enough to go by
        raise SyncFailed(f"FPL model ({type(e).__name__})") from None
    finally:
        db.close()
    return "predicted"


model_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@model_app.api_route("/{path:path}", methods=["POST"])
def scheduled_model(path: str) -> dict[str, str]:
    result = model_run()
    print(f"[fantasy] FPL model: {result}", flush=True)
    return {"result": result}
