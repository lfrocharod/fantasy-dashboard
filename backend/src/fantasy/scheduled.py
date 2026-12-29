"""FPL, NFL and NBA synced on Vercel, about once an hour (docs/vercel-sync.md).

Vercel's scheduler starts `run` through a service of its own (`sync` in
vercel.json) that has no web address, so nobody else can. It does nothing unless VERCEL_SYNC is "1" on the
production deployment.

A league the home machine or GitHub has just synced is left alone, which also
settles overlapping and repeated runs: each league has a lock in the database,
and its age is read again after waiting for it. The free plan's processor time is
limited, so a league that fails waits for the next run instead of a second try.
"""

from __future__ import annotations

import argparse
import logging
import os
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING

import httpx
from fastapi import FastAPI

if TYPE_CHECKING:
    from fantasy.core.db import DB

LEAGUES = ("fpl", "nfl", "nba")
SYNC_AFTER = 0.5  # hours: younger data is left alone. Two runs can start 45 minutes apart
FRESH = 2.0  # hours: what the check-in vouches for, and how long a failing league stays quiet
KEEP_DAYS = 60  # of timings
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

    began = time.monotonic()
    failed: list[str] = []
    spent: dict[str, tuple[float, float]] = {}  # league: seconds, and seconds of processor time
    phases = season.current()
    for lg in LEAGUES:
        if season.resting(phases[lg]):
            continue
        args = argparse.Namespace(min_age=season.DAILY if phases[lg] == "wrapup" else SYNC_AFTER)
        wall, cpu = time.monotonic(), time.process_time()
        if not cli.sync_league(lg, args):
            failed.append(lg)
        if not getattr(args, "skipped", False):
            spent[lg] = (time.monotonic() - wall, time.process_time() - cpu)
    print(f"[fantasy] {daily.send(LEAGUES)}", flush=True)
    print(f"[fantasy] {check_in(failed, phases)}", flush=True)
    print(f"[fantasy] {report(failed, spent, time.monotonic() - began, datetime.now(daily.ZONE))}", flush=True)
    from fantasy.leagues.ucl import reach

    print(f"[fantasy] {reach.once()}", flush=True)
    print(f"[fantasy] {season.next_seasons()}", flush=True)
    if failed:
        raise SyncFailed(", ".join(failed))
    return "synced"


def check_in(failed: Sequence[str] = (), phases: Mapping[str, str] | None = None) -> str:
    """Tell healthchecks.io that every league synced and its data is fresh, whoever
    synced it. A finished season has nothing to be late with. Never raises, and never says where it reports to."""
    url = os.environ.get("HEALTHCHECK_URL")
    if not url:
        return "check-in: off"
    if failed:
        return f"check-in: not sent, failed: {', '.join(failed)}"
    try:
        from fantasy.config import Env
        from fantasy.core.db import DB

        db = DB(Env.load().database_url)
        try:
            on = [lg for lg in LEAGUES if (phases or {}).get(lg, "active") == "active"]
            ages = {lg: h for lg, h in db.board_ages().items() if lg in on}
        finally:
            db.close()
        old = [lg for lg, hours in ages.items() if hours > FRESH]
        if old or (on and not ages):
            return f"check-in: not sent, old data: {', '.join(old) or 'none at all'}"
        httpx.get(url, timeout=10).raise_for_status()
        return "check-in: sent"
    except Exception as e:  # noqa: BLE001 - the sync itself is done
        return f"check-in: not delivered ({type(e).__name__})"


def report(
    failed: Sequence[str], spent: Mapping[str, tuple[float, float]], took: float, now: datetime,
) -> str:
    """Save what each league's sync took, and tell the phone which league keeps
    failing. Never raises.

    `sync.times` is {day: {league: [syncs, seconds, processor seconds]}} ("model" is
    the daily FPL model), with the
    whole run under "run": that one also has starting up and the runs that found
    nothing to do. A league that failed is told once a day, from 8:00, and only
    once its data is old: the next run often puts it right."""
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

            told = {lg: d for lg, d in (db.get_document(TOLD) or {}).items() if lg in failed}
            ages = db.board_ages() if failed else {}
            tell = [lg for lg in failed if ages.get(lg, FRESH + 1) > FRESH and told.get(lg) != day]
            if tell and now.hour >= daily.FROM_HOUR and notify.notify(
                f"Fantasy: {_names(tell)} not updating",
                f"The last update of {_names(tell)} failed, and the data is over {FRESH:.0f} hours old. "
                "It's tried again every hour.", tags="warning",
            ):
                told |= dict.fromkeys(tell, day)
            db.put_document(TOLD, told)
        finally:
            db.close()
        return "times: " + (", ".join(f"{lg} {w:.0f}s ({c:.1f}s cpu)" for lg, (w, c) in spent.items()) or "all skipped")
    except Exception as e:  # noqa: BLE001 - the sync itself is done
        return f"times: not saved ({type(e).__name__})"


def _count(db: DB, day: str, spent: Mapping[str, tuple[float, float]]) -> None:
    times = db.get_document(TIMES) or {}
    today = times.setdefault(day, {})
    for name, (wall, cpu) in spent.items():
        n, w, c = today.get(name, (0, 0, 0))
        today[name] = [n + 1, round(w + wall, 1), round(c + cpu, 2)]
    db.put_document(TIMES, {d: times[d] for d in sorted(times)[-KEEP_DAYS:]})


_counted = 0.0  # processor time of this process already in `sync.times`


def _names(leagues: Sequence[str]) -> str:
    return " and ".join(lg.upper() for lg in leagues)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.api_route("/{path:path}", methods=["POST"])
def scheduled_run(path: str) -> dict[str, str]:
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
