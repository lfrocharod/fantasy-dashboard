"""Whose turn it is to sync the Champions League.

The home machine and GitHub (cloud.py) can both sync it, never at the same
time. A sync first takes the turn: one row in `settings`, taken in a single
statement, so of two that ask at once exactly one gets it. The row's
`updated_at` is when the turn runs out, by the database's clock, so a machine
that dies mid-sync doesn't hold it for long.

A laptop can also fall asleep mid-sync and wake after its turn ran out. The
database connection a sync writes through therefore stops working at
`stop_at`, a little before that (core/db.py).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta

from fantasy.core.db import DB

TURN = "ucl.sync_turn"
DONE = {"full": "ucl.synced_full", "live": "ucl.synced_live"}  # who last finished one, and when
MINUTES = {"full": 45, "fast": 15, "live": 10}  # home's full pass scrapes for a while
MARGIN = 30.0  # seconds


@contextmanager
def turn(db: DB, who: str, minutes: float) -> Iterator[float | None]:
    """The time (epoch) to stop writing at, or None when the other one has it."""
    me = f"{who} {uuid.uuid4().hex[:8]}"
    stop_at = time.time() + minutes * 60 - MARGIN  # read before asking: errs early
    with db.conn() as c:
        got = c.execute(
            """insert into settings (key, value, updated_at) values (%s, %s, now() + %s)
               on conflict (key) do update set value = excluded.value, updated_at = excluded.updated_at
               where settings.updated_at <= now()
               returning 1""",
            (TURN, me, timedelta(minutes=minutes)),
        ).fetchone()
    if not got:
        yield None
        return
    try:
        yield stop_at
    finally:
        with db.conn() as c:  # only if it's still ours
            c.execute("update settings set updated_at = now() where key = %s and value = %s", (TURN, me))


def run(db: DB, who: str, mode: str, sync: Callable[[float], int], *,
        wait: float = 0, sleep: Callable[[float], None] = time.sleep) -> int | None:
    """`sync(stop_at)` in a turn of its own. None: the other one was at it for
    all of `wait` seconds."""
    while True:
        with turn(db, who, MINUTES[mode]) as stop_at:
            if stop_at is not None:
                rc = sync(stop_at)
                if rc == 0:
                    db.set_setting(DONE["live" if mode == "live" else "full"], who)
                return rc
        if wait <= 0:
            return None
        sleep(15)
        wait -= 15


def minutes_since(db: DB, who: str | None = None, *, live_counts: bool = False) -> float:
    """Since the last full pass finished (or, if `live_counts`, either kind),
    by `who` or by anyone."""
    keys = list(DONE.values()) if live_counts else [DONE["full"]]
    with db.conn() as c:
        row = c.execute(
            """select extract(epoch from now() - max(updated_at)) / 60 from settings
               where key = any(%s) and (%s::text is null or value = %s)""",
            (keys, who, who),
        ).fetchone()
    return float(row[0]) if row and row[0] is not None else float("inf")
