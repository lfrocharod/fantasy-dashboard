"""Who owns whom in your mini-league, read from FPL when you open a page.

The hourly sync reads it too. But a player you add a minute later would be
missing until the next one, and a free agent someone else has just taken would
still be on offer. FPL shows every league's owners to anyone, so there's no
login in this.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core.store import get_document, get_setting, put_document
from fantasy.leagues.fpl import league as L

EVERY = timedelta(minutes=1)  # however many pages you open
PATIENCE = 6.0  # seconds: you're looking at the page meanwhile

# `updated_at` stays: it says how old the projections are, and they don't change here
_MOVE = text("""
    update draft_players
       set raw = (coalesce(raw, '{}'::jsonb) - 'owner' - 'owner_name') || cast(:new as jsonb)
     where sport = 'fpl' and ext_id = :id
""")


def last_read(session: Session) -> datetime | None:
    """When the owners last came from FPL, by a page or by a sync."""
    synced = session.scalar(select(func.max(M.DraftPlayer.updated_at)).where(M.DraftPlayer.sport == "fpl"))
    doc = get_document(session, Docs.FPL_SQUADS_READ) or {}
    return max((t for t in (synced, _time(doc.get("at"))) if t), default=None)


def _time(iso: Any) -> datetime | None:
    return datetime.fromisoformat(iso) if isinstance(iso, str) else None


def refresh(session: Session, now: datetime) -> tuple[datetime | None, bool, bool]:
    """-> (when the owners were last read, whether FPL answered, whether anyone
    has moved). What's stored stays when FPL doesn't answer."""
    read = last_read(session)
    league_id = get_setting(session, "draft.fpl.league_id")
    if not league_id or (read and now - read < EVERY):
        return read, True, False
    try:
        with L._client(PATIENCE) as c:
            owned, names, locked = L.fetch_ownership(c, league_id)
    except (httpx.HTTPError, ValueError, KeyError):
        return read, False, False
    if not owned:  # while FPL updates its game, it can answer with nothing
        return read, False, False
    P = M.DraftPlayer
    moved = []
    for ext_id, raw in session.execute(select(P.ext_id, P.raw).where(P.sport == "fpl")).tuples():
        new = L.whose(int(ext_id), owned, names, locked)
        if _who(raw or {}) != _who(new):
            moved.append({"id": ext_id, "new": json.dumps({k: v for k, v in new.items() if v != ""})})
    if moved:
        session.execute(_MOVE, moved)
    put_document(session, Docs.FPL_SQUADS_READ, {"at": now.isoformat()})
    session.commit()
    return now, True, bool(moved)


def _who(raw: Mapping[str, Any]) -> tuple[str, bool]:
    return str(raw.get("owner") or ""), raw.get("available") is not False
