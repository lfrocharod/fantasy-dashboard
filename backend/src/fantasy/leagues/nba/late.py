"""Between the hourly syncs of a game evening: has a starter of yours been ruled out?

Many questionable players are only decided in the last hour before their game. One
request for the rosters answers that, which is much less work than a sync. Only a
starter newly out is worth a full one: it also says who is free to pick up.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from fantasy.config import Docs, Env
from fantasy.core.db import DB
from fantasy.core.store import get_document
from fantasy.leagues.draft.sync import config_for
from fantasy.leagues.nba import analysis as A
from fantasy.leagues.nba import espn, views
from fantasy.leagues.nba.league import ET, RESERVE, SLOT, today_day
from fantasy.leagues.nba.players import OUT_STATUS


def to_play(session: Session, now: datetime | None = None) -> dict[str, bool] | None:
    """Your players whose game today hasn't begun, and whether each was already an
    out starter at the last sync. None: nobody is left to play today."""
    at = now or datetime.now(UTC)
    lg = views.load(session, at, mine_only=True)
    if lg.pinned or lg.season_over or lg.date(lg.today) != at.astimezone(ET).date():
        return None
    roster = lg.roster_today()
    locked = lg.locked(roster, at)
    return {p.ext_id: p.slot not in (*RESERVE, "") and p.injury in OUT_STATUS for p in roster
            if p.ext_id not in locked and A.plays(p, lg.today, lg.games)} or None


def newly_out(league: dict[str, Any], team_id: int, known: dict[str, bool]) -> list[str]:
    """Ids of the starters in ESPN's rosters who are out now and weren't at the last
    sync. A player picked up since then isn't in `known`: the next sync brings him."""
    out = []
    for t in league.get("teams", []) or []:
        if t.get("id") != team_id:
            continue
        for e in (t.get("roster", {}) or {}).get("entries", []) or []:
            pid = str(e.get("playerId") or "")
            status = ((e.get("playerPoolEntry", {}) or {}).get("player", {}) or {}).get("injuryStatus")
            slot = SLOT.get(int(e.get("lineupSlotId", 12)), "BE")
            if slot not in RESERVE and status in OUT_STATUS and known.get(pid) is False:
                out.append(pid)
    return out


def check(session: Session, db: DB, env: Env, now: datetime | None = None) -> int | None:
    """How many starters were ruled out since the last sync. None: nobody left to
    play today, so ESPN wasn't asked."""
    known = to_play(session, now)
    doc = get_document(session, Docs.NBA_LEAGUE) or {}
    league_id = config_for(db, "nba").get("league_id")
    if not known or not league_id or doc.get("myTeamId") is None:
        return None
    from fantasy.leagues.nba.sync import cookies

    with espn.client(*cookies(db, env)) as c:
        rosters = espn.fetch_rosters(c, int(doc["season"]), league_id, today_day(views.day_dates(doc), now))
    return len(newly_out(rosters, int(doc["myTeamId"]), known))
