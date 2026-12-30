"""One phone message a day, and only when there is something to do.

Every sync of all leagues ends here. From 8:00 Mexico City time, the first one
that finds something to do today or tomorrow morning sends it, and then the
phone stays quiet, whichever machine syncs next. One thing a morning message
can't know is a starter ruled out in the afternoon, so that is told when it
happens (leagues/nba/late.py looks more often on game evenings).

A message is read long after it was sent, so it gives clock times. Without a
phone channel (core/notify.py), or with DAILY_MESSAGE=0, nothing happens.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from fantasy import season
from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core import notify
from fantasy.core.store import get_document
from fantasy.football.jsmath import js_round, round1

ZONE = ZoneInfo("America/Mexico_City")
FROM_HOUR = 8
AHEAD = timedelta(hours=30)  # to early tomorrow afternoon: what closes at noon is told the day before too


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    late: tuple[str, ...] = ()  # who was ruled out: can't wait for tomorrow, and is told once


def clock(at: datetime, now: datetime) -> str:
    """"12:00", or "5:00 tomorrow"."""
    local = at.astimezone(ZONE)
    time = f"{local.hour}:{local:%M}"
    return time if local.date() == now.astimezone(ZONE).date() else f"{time} tomorrow"


def _names(players: Iterable[object]) -> str:
    return ", ".join(p.name for p in players)  # type: ignore[attr-defined]


def _ucl(session: Session, now: datetime) -> list[Line]:
    from fantasy import home
    from fantasy.leagues.ucl.views import optimizer_output

    league = session.get(M.League, "ucl")
    if not league or not league.deadline or not now < league.deadline < now + AHEAD:
        return []
    card, opt = home._ucl(session, []), optimizer_output(session)
    if not card.active:
        return []
    todo = []
    if opt and opt.rebuild and opt.matchday == card.matchday:
        todo.append(f"pick a new squad, every transfer is free ({len(opt.transfers)} changes, on the Optimizer)")
    elif opt and opt.transfers and opt.matchday == card.matchday:
        todo.append(f"bring in {_names(t.in_ for t in opt.transfers)} for {_names(t.out for t in opt.transfers)}")
    if card.captain:
        todo.append(f"captain {card.captain}")
    return [Line(f"Champions League locks at {clock(league.deadline, now)}" + ": " * bool(todo) + "; ".join(todo))]


def _fpl(session: Session, now: datetime) -> list[Line]:
    from fantasy.leagues.fpl import analysis as A
    from fantasy.leagues.fpl import views
    from fantasy.leagues.fpl.lineup import best_lineup

    b = views.load_board(session)
    squad, times = b.my_squad, get_document(session, Docs.FPL_WAIVERS)
    if len(squad) < 11 or not times or times["gw"] != b.gws[0]:
        return []
    closes, locks = (datetime.fromisoformat(times[k]) for k in ("waivers_at", "deadline"))
    lines = []
    claiming = now < closes  # after that, whoever is free can be added until the lineup locks
    if now < (until := closes if claiming else locks) < now + AHEAD:
        mine = {p.ext_id for p in squad}
        swaps = A.waiver_plan(squad, [p for p in b.players if p.available and p.ext_id not in mine])
        if swaps := [c for c in swaps if claiming or not c.backup][:3]:
            first, *more = [f"{c.in_.name} for {c.out.name}" for c in swaps]
            lines.append(Line(
                (f"FPL waivers close at {clock(until, now)}: claim" if claiming else
                 f"FPL free agents until {clock(until, now)}: add")
                + f" {first} (+{round1(swaps[0].gain):g} next gameweek)" + "".join(f", then {c}" for c in more)))
    if now < locks < now + AHEAD:
        lines.append(Line(f"FPL lineup locks at {clock(locks, now)}: bench {_names(best_lineup(squad).bench)}, "
                          "in that order"))
    return lines


def _nfl(session: Session, now: datetime) -> list[Line]:
    from fantasy.leagues.nfl import views
    from fantasy.leagues.nfl.players import OUT_STATUS

    lg = views.load(session)
    roster = lg.my_roster
    if not roster or lg.season_over:
        return []
    raw = {i: r for i, r in session.execute(
        select(M.DraftPlayer.ext_id, M.DraftPlayer.raw["game"]["kickoff"].astext).where(M.DraftPlayer.sport == "nfl"))}
    kickoff = {p.ext_id: datetime.fromisoformat(raw[p.ext_id]) for p in roster if raw.get(p.ext_id)}
    open_ = {p.ext_id for p in roster if kickoff.get(p.ext_id, now) > now}  # not locked by their game yet

    page = [s.player for s in views.recommended(lg).starters if s.player]
    best = {p.ext_id for p in page}
    start = [p for p in page if p.slot in ("BE", "IR", "") and p.ext_id in open_]
    bench = [p for p in roster if p.slot not in ("BE", "IR", "") and p.ext_id not in best
             and (p.ext_id in open_ or p.ext_id not in kickoff)]  # a bye has no game to lock it
    if not start:
        return []
    # the first game that takes one of the moves away
    first = min(kickoff[p.ext_id] for p in (*start, *bench) if p.ext_id in kickoff)
    if not now < first < now + AHEAD:
        return []
    return [Line(f"NFL: start {_names(start)}" + (f" over {_names(bench)}" if bench else "")
                 + f", before {clock(first, now)}",
                 late=tuple(p.name for p in bench if p.injury in OUT_STATUS))]


def _nba(session: Session, now: datetime) -> list[Line]:
    from fantasy.leagues.nba import analysis as A
    from fantasy.leagues.nba import views
    from fantasy.leagues.nba.players import OUT_STATUS

    lg = views.load(session, now)
    roster, today = lg.my_roster, lg.today
    if not roster or today not in lg.days_left:
        return []
    lines = []
    if healthy := [p for p in roster if p.slot == "IR" and p.injury not in OUT_STATUS]:
        lines.append(Line(f"NBA: take {_names(healthy)} off IR, or ESPN blocks your other moves"))
    tonight = lg.date(today) == now.astimezone(views.ET).date()
    playing = lg.roster_today()
    locked = lg.locked(playing, now)
    ruled_out = tuple(p.name for p in playing if tonight and p.slot not in ("BE", "IR", "") and p.ext_id not in locked
                      and p.injury in OUT_STATUS and A.plays(p, today, lg.games))
    if picks := [p for p in views._pickups(lg, views._moves(lg))[0] if p.day == today]:
        lines.append(Line(
            "NBA pickup today" + (f", with {', '.join(ruled_out)} out" if ruled_out else "") + ": " + ", then ".join(
                f"{p.add.name} for {p.drop.name} (+{js_round(p.gain)} this matchup)" for p in picks), late=ruled_out))
    start, bench = views._today_moves(lg, roster, now)
    if start and tonight and lg.lineup_day(now) == today:
        tips = [t for p in (*start, *bench) if (t := lg.tips.get(p.pro_team_id, {}).get(today))]
        lines.append(Line(
            f"NBA tonight: start {_names(start)}" + (f" over {_names(bench)}" if bench else "")
            + (f", before {clock(datetime.fromtimestamp(min(tips) / 1000, UTC), now)}" if tips else ""),
            late=ruled_out))
    return lines


LEAGUES: dict[str, Callable[[Session, datetime], list[Line]]] = {"ucl": _ucl, "fpl": _fpl, "nfl": _nfl, "nba": _nba}
KEY = "daily"  # in `documents`: the day of the last message, and who it said was out


def send(now: datetime | None = None) -> str:
    """Send the message if one is due, for every league whose season is on. Never raises. Returns what happened, for
    a log that may be public: no names."""
    if os.environ.get("DAILY_MESSAGE") == "0" or not notify.configured():
        return "daily message: off"
    at = now or datetime.now(UTC)
    local = at.astimezone(ZONE)
    if local.hour < FROM_HOUR:
        return f"daily message: not before {FROM_HOUR}:00"
    try:
        from fantasy.core.database import session_factory

        with session_factory()() as session, session.begin():
            session.execute(text("set local statement_timeout = '20s'"))
            session.execute(text("set local idle_in_transaction_session_timeout = '60s'"))  # a run that was cut off
            key, day = KEY, local.date().isoformat()
            # two machines at the same moment: the second waits, then sees it was sent
            session.execute(text("select pg_advisory_xact_lock(hashtext('fantasy-daily'), hashtext(:key))"), {"key": key})
            last = get_document(session, key) or {}
            again = last.get("day") == day
            told = set(last.get("late", [])) if again else set()
            lines, broken = [], ""
            phases = season.phases(session, at)
            for lg in (lg for lg in LEAGUES if phases[lg] == "active"):
                try:
                    with session.begin_nested():
                        lines += LEAGUES[lg](session, at)
                except Exception as e:  # noqa: BLE001 - the other leagues still have their say
                    broken += f" ({lg} failed: {type(e).__name__})"
            if again:
                lines = [ln for ln in lines if set(ln.late) - told]
            if not lines:
                return f"daily message: nothing {'new ' if again else ''}to do{broken}"
            title = ("Fantasy: a starter is out" if again else
                     f"Fantasy: {len(lines)} thing{'s' if len(lines) > 1 else ''} to do")
            if not notify.notify(title, "\n".join(ln.text for ln in lines), tags="clipboard"):
                return f"daily message: not delivered{broken}"
            save = insert(M.Document).values(
                key=key, payload={"day": day, "late": sorted(told.union(*(ln.late for ln in lines)))})
            session.execute(save.on_conflict_do_update(
                index_elements=[M.Document.key], set_={"payload": save.excluded.payload, "updated_at": func.now()}))
            return f"daily message: sent, {len(lines)} thing{'s' if len(lines) > 1 else ''} to do{broken}"
    except Exception as e:  # noqa: BLE001 - a message can't fail the sync
        return f"daily message: failed ({type(e).__name__})"
