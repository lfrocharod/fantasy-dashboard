"""The Champions League from GitHub's runners, for when the home machine is off
(.github/workflows/cloud-sync-ucl.yml, docs/cloud-sync-ucl.md).

* **Home comes first.** While its syncs are recent this does nothing, and the
  two never sync at once (turns.py).
* **Public feeds only.** It has no UEFA login and can't read the stored one. It
  works with the squad and mini-league the home machine last saved.
* **It says what it is, and takes no for an answer.** Requests carry this app's
  own name. The first one UEFA refuses or lets time out is the last: nothing
  more is asked, in this run or any later one, until someone resumes it.
"""

from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx

from fantasy.config import Env
from fantasy.core.db import DB
from fantasy.leagues.ucl import live_window, turns

WHO = "github"
PAUSED = "ucl.cloud_paused"
USER_AGENT = "fantasy-dashboard/1.0"
REFUSED = frozenset({401, 403, 407, 429, 451})

HOME_IS_ON = 50.0  # minutes: home syncs every 30, so it has missed at least one
HOME_IS_LIVE = 8.0  # home's match refresh runs every 5
FULL_EVERY = 60.0
TOO_SOON = 30.0  # never more often than home
TICK = 300.0  # seconds
LEAD = timedelta(minutes=135)  # an hourly run this long before kickoff stays for the match
BUDGET = 330 * 60.0  # GitHub ends a job at 6 hours; the next hourly run carries on


def _log(m: str) -> None:
    print(f"[cloud] {m}", flush=True)


class Polite(httpx.BaseTransport):
    """Sends nothing more once a request has been refused or has timed out."""

    def __init__(self, inner: httpx.BaseTransport | None = None):
        self.inner = inner or httpx.HTTPTransport()
        self.refused: str | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if self.refused:
            raise httpx.ConnectError(f"not asked: {self.refused} earlier")
        try:
            r = self.inner.handle_request(request)
        except httpx.TransportError as e:
            self.refused = type(e).__name__
            raise
        if r.status_code in REFUSED:
            self.refused = f"HTTP {r.status_code}"
        return r


@dataclass
class Cloud:
    """What the pipeline needs to know to run here."""

    transport: Polite = field(default_factory=Polite)

    def match_centre(self) -> httpx.Client:
        return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20, follow_redirects=True,
                            transport=self.transport)


def _sync(db: DB, mode: str) -> int:
    from fantasy.leagues.ucl import pipeline

    cloud = Cloud()

    def go(stop_at: float) -> int:
        return pipeline.run(argparse.Namespace(
            matchday=None, skip_sources=True, live=mode == "live", samples=None, dry_run=False,
            cloud=cloud, stop_at=stop_at))

    rc = turns.run(db, WHO, mode, go)
    if cloud.transport.refused:
        db.set_setting(PAUSED, f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC, {cloud.transport.refused}")
        _log(f"UEFA didn't answer ({cloud.transport.refused}): stopped until it's resumed by hand")
        return 1
    if rc is None:
        _log("the home machine is syncing right now: leaving it to it")
        return 0
    if rc == 0:
        from fantasy import advice

        _log(advice.record("ucl"))
    return rc


def _paused(db: DB) -> bool:
    why = db.get_settings([PAUSED]).get(PAUSED)
    if why:
        _log(f"stopped since {why}: the home machine has this league (docs/cloud-sync-ucl.md)")
    return bool(why)


def _kickoffs(db: DB) -> list[datetime]:
    return [f.kickoff if f.kickoff.tzinfo else f.kickoff.replace(tzinfo=UTC)
            for f in db.load_fixtures() if f.kickoff]


def match_near(kickoffs: Iterable[datetime], now: datetime) -> bool:
    return any(k - LEAD <= now <= k + live_window.AFTER_KICKOFF for k in kickoffs)


def hourly(db: DB, now: datetime | None = None) -> int:
    rc, near = 0, False
    if not _paused(db):
        if turns.minutes_since(db, "home") < HOME_IS_ON:
            _log("the home machine is keeping this league up to date: nothing to do")
        elif turns.minutes_since(db) < TOO_SOON:
            _log("synced a moment ago: nothing to do")
        else:
            rc = _sync(db, "fast")
        near = rc == 0 and match_near(_kickoffs(db), now or datetime.now(UTC))
    if near:
        _log("a match is near: the match-night job takes over")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"match_near={'true' if near else 'false'}\n")
    return rc


def match_night(db: DB, *, now: Callable[[], datetime] = lambda: datetime.now(UTC),
                sleep: Callable[[float], None] = time.sleep) -> int:
    """Every five minutes while a match is on, as at home, and a full pass each
    hour. Ends with the last match."""
    if _paused(db):
        return 0
    kickoffs = _kickoffs(db)
    end = now() + timedelta(seconds=BUDGET)
    full_at = now()  # the hourly job has just done one, or home has
    failed = 0
    while match_near(kickoffs, now()):
        started = now()
        if started >= end:
            _log("out of time: the next hourly run carries on")
            return 0
        live = live_window.in_live_window(kickoffs, started)
        full = started - full_at >= timedelta(minutes=FULL_EVERY)
        # Neither is due while waiting for kickoff: the database can sleep too.
        if live or full:
            full_at = started if full else full_at
            if turns.minutes_since(db, "home", live_counts=live) < (HOME_IS_LIVE if live else HOME_IS_ON):
                _log("the home machine is on it")
            elif _sync(db, "fast" if full else "live") == 0:
                failed, kickoffs = 0, _kickoffs(db)
            elif _paused(db):
                return 1
            else:
                failed += 1
                if failed == 3:
                    _log("three failures in a row: giving up")
                    return 1
        sleep(max(0.0, TICK - (now() - started).total_seconds()))
    _log("no match is on or near")
    return 0


def resume(db: DB) -> int:
    db.set_setting(PAUSED, "")
    _log("resumed")
    return 0


def main(action: str) -> int:
    db = DB(Env.load().database_url)
    try:
        if action == "resume":
            return resume(db)
        return match_night(db) if action == "match-night" else hourly(db)
    finally:
        db.close()
