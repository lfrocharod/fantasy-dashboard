"""FPL and NBA synced on Vercel, about once an hour (docs/vercel-sync.md).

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

import httpx
from fastapi import FastAPI

# Not the NFL: its sync reads FantasyPros' web pages, and Vercel rules out scrapers
LEAGUES = ("fpl", "nba")
SYNC_AFTER = 0.5  # hours: younger data is left alone. Two runs can start 45 minutes apart
FRESH = 2.0  # hours: what the check-in vouches for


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

    from fantasy import cli, daily

    failed = [lg for lg in LEAGUES if not cli.sync_league(lg, argparse.Namespace(min_age=SYNC_AFTER))]
    print(f"[fantasy] {daily.send(LEAGUES)}", flush=True)
    print(f"[fantasy] {check_in()}", flush=True)
    if failed:
        raise SyncFailed(", ".join(failed))
    return "synced"


def check_in() -> str:
    """Tell healthchecks.io that its leagues' data is fresh, whoever synced it.
    Never raises, and never says where it reports to."""
    url = os.environ.get("HEALTHCHECK_URL")
    if not url:
        return "check-in: off"
    try:
        from fantasy.config import Env
        from fantasy.core.db import DB

        db = DB(Env.load().database_url)
        try:
            ages = {lg: h for lg, h in db.board_ages().items() if lg in LEAGUES}
        finally:
            db.close()
        old = [lg for lg, hours in ages.items() if hours > FRESH]
        if old or not ages:
            return f"check-in: not sent, old data: {', '.join(old) or 'none at all'}"
        httpx.get(url, timeout=10).raise_for_status()
        return "check-in: sent"
    except Exception as e:  # noqa: BLE001 - the sync itself is done
        return f"check-in: not delivered ({type(e).__name__})"


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.api_route("/{path:path}", methods=["POST"])
def scheduled_run(path: str) -> dict[str, str]:
    result = run()
    print(f"[fantasy] scheduled sync: {result}", flush=True)
    return {"result": result}
