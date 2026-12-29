"""Where each league's season stands. Decided here, for every sync, message and page.

  active   the season is on
  wrapup   the final is over; one update a day for a week, for late corrections
  paused   no updates, messages or warnings; once a week one request asks
           whether the next season is open
  next     it is open, and waits to be started in Settings

A season ends when its own data says so: the last round is stored and every
match in it has a result. Rounds that aren't there yet never count as the end,
so a missing, postponed or undecided last match keeps a league active. The
calendar only holds back an end that comes too early in the year.

Kept in `documents` under `seasons`: {league: {"season": the year it started,
"started": the day it was started in Settings, "over": day, "asked": day,
"next": day, "told": day}}. Once `over` is there, only an undecided last round
takes it back, and only in the first week: in summer the sources empty
themselves for the new season, and that must not wake a league up.

Settings can also pause a league, or resume one that was paused wrongly:
"by_hand": true, and "resumed": the day, after which the end isn't looked for
again for a week.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from fantasy.core import models as M
from fantasy.core.store import get_document, get_setting, set_setting

KEY = "seasons"
ZONE = ZoneInfo("America/Mexico_City")
Phase = Literal["active", "wrapup", "paused", "next"]
LEAGUES = ("ucl", "fpl", "nfl", "nba")
WRAP_UP = timedelta(days=7)
ASK_EVERY = timedelta(days=7)
DAILY = 23.0  # hours between two updates in the wrap-up
# no season ends before this day of the year after it began
EARLIEST = {"nfl": (1, 1), "nba": (4, 1), "fpl": (5, 15), "ucl": (5, 20)}
FPL_ROUNDS = 38
UCL_FINAL = 17  # eight in the league phase, two each in four knockout rounds, the final


def _day(now: datetime | None) -> date:
    return (now or datetime.now(UTC)).astimezone(ZONE).date()


# ---- is it over? -----------------------------------------------------------------------------


def _last_round_decided(session: Session, sport: str) -> bool | None:
    """ESPN's leagues: every matchup of the last playoff round has a result, a tie
    included. A round with fewer matchups than the one before is only partly there."""
    league = session.get(M.League, sport)
    if not league or not league.playoff_rounds:
        return None
    last = max(league.playoff_rounds)

    def finished(round_: int) -> list[bool]:
        return list(session.scalars(select(M.Matchup.finished).where(
            M.Matchup.sport == sport, M.Matchup.round == round_)))

    done, before = finished(last), finished(last - 1)
    return all(done) if done and len(done) >= len(before) else None


def _fpl_over(session: Session) -> bool | None:
    live = get_document(session, "fpl.live") or {}  # "finished" is FPL's own word for the gameweek
    return live.get("state") == "finished" if int(live.get("gw") or 0) == FPL_ROUNDS else None


def _ucl_over(session: Session) -> bool | None:
    status = list(session.scalars(select(M.Fixture.status).where(M.Fixture.matchday == UCL_FINAL)))
    return status == ["finished"] if status else None


# True: decided. False: there, and not decided. None: not (all) there, which says nothing.
OVER: dict[str, Callable[[Session], bool | None]] = {
    "nfl": lambda s: _last_round_decided(s, "nfl"), "nba": lambda s: _last_round_decided(s, "nba"),
    "fpl": _fpl_over, "ucl": _ucl_over,
}


# ---- the phase -------------------------------------------------------------------------------


def _phase(entry: dict[str, Any], today: date) -> Phase:
    if not entry.get("over"):
        return "active"
    if entry.get("next"):
        return "next"
    return "wrapup" if today < date.fromisoformat(entry["over"]) + WRAP_UP else "paused"


def phases(session: Session, now: datetime | None = None) -> dict[str, Phase]:
    doc, today = get_document(session, KEY) or {}, _day(now)
    return {lg: _phase(doc.get(lg, {}), today) for lg in LEAGUES}


def resting(phase: Phase) -> bool:
    return phase in ("paused", "next")


def _change(session: Session, edit: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """Edit the document while nobody else does."""
    session.execute(text("set local idle_in_transaction_session_timeout = '60s'"))  # a run that was cut off
    session.execute(text("select pg_advisory_xact_lock(hashtext('fantasy-seasons'))"))
    doc: dict[str, Any] = get_document(session, KEY) or {}
    before = {lg: dict(e) for lg, e in doc.items()}
    edit(doc)
    if doc != before:
        save = insert(M.Document).values(key=KEY, payload=doc)
        session.execute(save.on_conflict_do_update(
            index_elements=[M.Document.key], set_={"payload": save.excluded.payload, "updated_at": func.now()}))
    session.commit()
    return doc


def refresh(session: Session, now: datetime | None = None) -> dict[str, Phase]:
    """Look at the stored data for a season that has ended, or one whose end was
    taken back during the wrap-up."""
    today = _day(now)

    def edit(doc: dict[str, Any]) -> None:
        for lg in LEAGUES:
            entry = doc.setdefault(lg, {"season": _season_of(now)})
            phase = _phase(entry, today)
            resumed = entry.get("resumed")
            if resumed and today < date.fromisoformat(resumed) + WRAP_UP:
                continue
            if phase == "active" and today >= date(entry["season"] + 1, *EARLIEST[lg]) and OVER[lg](session):
                entry["over"] = today.isoformat()
            elif phase == "wrapup" and OVER[lg](session) is False:
                del entry["over"]

    doc = _change(session, edit)
    return {lg: _phase(doc[lg], today) for lg in LEAGUES}


def pause(session: Session, sport: str, now: datetime | None = None) -> None:
    """By hand, at once and without the week of corrections."""
    def edit(doc: dict[str, Any]) -> None:
        entry = doc.setdefault(sport, {"season": _season_of(now)})
        if not resting(_phase(entry, _day(now))):
            entry |= {"over": (_day(now) - WRAP_UP).isoformat(), "by_hand": True}

    _change(session, edit)


def resume(session: Session, sport: str, now: datetime | None = None) -> None:
    """Go on with the current season."""
    def edit(doc: dict[str, Any]) -> None:
        if (entry := doc.get(sport)) and entry.get("over"):
            doc[sport] = {"season": entry["season"], "resumed": _day(now).isoformat()}

    _change(session, edit)


def by_hand(session: Session) -> set[str]:
    return {lg for lg, entry in (get_document(session, KEY) or {}).items() if entry.get("by_hand")}


def _season_of(now: datetime | None) -> int:
    from fantasy.advice import season_of

    return season_of(now or datetime.now(UTC))


def current(now: datetime | None = None) -> dict[str, Phase]:
    """`refresh` for a sync, on a connection of its own. If it can't tell, everything is on."""
    try:
        from fantasy.core.database import session_factory

        with session_factory()() as session:
            session.execute(text("set local statement_timeout = '20s'"))
            return refresh(session, now)
    except Exception as e:  # noqa: BLE001 - never a reason not to sync
        print(f"[fantasy] seasons: not read ({type(e).__name__})", flush=True)
        return dict.fromkeys(LEAGUES, "active")


def age(sport: str) -> float | None:
    """Hours since the league's data last landed."""
    from fantasy.core.database import session_factory

    at = (select(func.max(M.Player.updated_at)) if sport == "ucl" else
          select(func.max(M.DraftPlayer.updated_at)).where(M.DraftPlayer.sport == sport))
    try:
        with session_factory()() as session:
            landed = session.scalar(at)
    except Exception:  # noqa: BLE001 - then the sync itself says what's wrong
        return None
    return (datetime.now(UTC) - landed).total_seconds() / 3600 if landed else None


# ---- the next one ----------------------------------------------------------------------------


def year_setting(sport: str, season: int) -> int:
    """ESPN names a basketball season after the year it ends."""
    return season + 1 if sport == "nba" else season


def _espn_open(session: Session, sport: str, season: int, _over: date) -> bool:  # pragma: no cover - network
    from fantasy.core.secretbox import decrypt
    from fantasy.leagues.nba import espn
    from fantasy.leagues.nfl.season import fetch_league

    cookies = [get_setting(session, f"draft.{sport}.{k}") or get_setting(session, f"draft.nfl.{k}")
               for k in ("espn_s2", "swid")]
    s2, swid = (decrypt(c) if c else "" for c in cookies)
    league, year = get_setting(session, f"draft.{sport}.league_id") or "", year_setting(sport, season)
    try:
        if sport == "nfl":
            return bool(fetch_league(year, league, s2, swid).get("teams"))
        with espn.client(s2, swid) as c:
            return bool(espn.fetch_league(c, year, league).get("teams"))
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:  # not renewed
            return False
        raise


def _fpl_open(_session: Session, _sport: str, _season: int, over: date) -> bool:  # pragma: no cover - network
    from fantasy.leagues.fpl.board import bootstrap

    first = (bootstrap()["events"]["data"] or [{}])[0].get("deadline_time")
    return bool(first) and datetime.fromisoformat(first).date() > over


def _ucl_open(_session: Session, _sport: str, _season: int, over: date) -> bool:  # pragma: no cover - network
    from fantasy.leagues.ucl import client, fetch

    url = f"{client.FEEDS_BASE}/fixtures/fixtures_{client.COMP_ID}_en.json"
    r = httpx.get(url, headers={"User-Agent": "fantasy-dashboard/1.0"}, timeout=20)  # without the login
    if r.status_code == 404:
        return False
    r.raise_for_status()
    kickoffs = [f.kickoff for f in fetch.parse_fixtures(r.json())[0] if f.kickoff]
    return bool(kickoffs) and min(kickoffs).date() > over


OPEN: dict[str, Callable[[Session, str, int, date], bool]] = {
    "nfl": _espn_open, "nba": _espn_open, "fpl": _fpl_open, "ucl": _ucl_open,
}


def look_ahead(session: Session, now: datetime | None = None) -> str:
    """Once a week, one request per paused league: is the next season open? The
    phone hears of it once. Never raises, and says nothing private."""
    from fantasy.core import notify

    today, said = _day(now), []
    try:
        for lg, phase in phases(session, now).items():
            if not resting(phase):
                continue
            due: list[dict[str, Any]] = []

            def ask(doc: dict[str, Any], lg: str = lg, phase: Phase = phase,
                    due: list[dict[str, Any]] = due) -> None:
                entry = doc[lg]
                if phase == "paused" and today >= date.fromisoformat(entry.get("asked", "2000-01-01")) + ASK_EVERY:
                    due.append(dict(entry))
                    entry["asked"] = today.isoformat()  # first, so that a failure waits a week too

            entry = _change(session, ask)[lg]
            if due:
                try:
                    is_open = OPEN[lg](session, lg, entry["season"] + 1, date.fromisoformat(entry["over"]))
                except Exception as e:  # noqa: BLE001 - asked again next week
                    said.append(f"{lg} no answer ({type(e).__name__})")
                    continue
                said.append(f"{lg} {'open' if is_open else 'not yet'}")
                if is_open:
                    entry = _change(session, lambda doc, lg=lg: doc[lg].update(next=today.isoformat()))[lg]  # type: ignore[misc]
            if entry.get("next") and not entry.get("told") and (not notify.configured() or notify.notify(
                f"Fantasy: the new {NAME[lg]} season is open",
                "Start it under Settings when you're ready. Nothing updates until then.", tags="tada",
            )):
                _change(session, lambda doc, lg=lg: doc[lg].update(told=today.isoformat()))  # type: ignore[misc]
    except Exception as e:  # noqa: BLE001
        said.append(f"failed ({type(e).__name__})")
    return "next seasons: " + (", ".join(said) or "nothing to ask")


def next_seasons() -> str:
    """`look_ahead` for a sync, on a connection of its own."""
    from fantasy.core.database import session_factory

    try:
        with session_factory()() as session:
            return look_ahead(session)
    except Exception as e:  # noqa: BLE001
        return f"next seasons: failed ({type(e).__name__})"


NAME = {"ucl": "Champions League", "fpl": "FPL", "nfl": "NFL", "nba": "NBA"}

# What belongs to one season, children first. Anything keyed by round would mix with the next one's.
_BY_SPORT = ("draft_players", "draft_picks", "matchups", "league_entries", "my_lineup",
             "model_predictions", "advice_log", "leagues")
_UCL_ONLY = ("my_squad", "projections", "player_scores", "live_snapshots", "league_standings", "fixtures",
             "player_form", "player_stats", "set_piece_roles", "player_id_overrides", "players", "teams")
_SETTINGS = {
    "ucl": ("ucl.bank", "ucl.free_transfers", "ucl.subs_allowed", "ucl.subs_carry",
            "ucl.matchday_override", "ucl.last_alert_hash"),
    "fpl": ("draft.fpl.role_overrides",), "nfl": ("draft.nfl.my_slot",), "nba": (),
}


def start(session: Session, sport: str, league_id: str = "", entry_id: str = "",
          now: datetime | None = None) -> int:
    """Begin the next season: put last season's rows away under
    `archive.<league>.<year>`, empty the league and point it at the new year.
    All of it or nothing. Returns the year the new season starts."""
    session.execute(text("set local idle_in_transaction_session_timeout = '60s'"))
    session.execute(text("select pg_advisory_xact_lock(hashtext('fantasy-sync'), hashtext(:s))"), {"s": sport})
    session.execute(text("select pg_advisory_xact_lock(hashtext('fantasy-seasons'))"))
    doc = dict(get_document(session, KEY) or {})
    entry = doc.get(sport, {})
    phase = _phase(entry, _day(now))
    if not resting(phase):
        raise ValueError("this season isn't over yet")
    if phase == "paused" and entry.get("by_hand"):  # perhaps in the middle of it
        raise ValueError("this league was paused by hand: resume it, or wait until the new season is open")
    if phase == "paused" and sport in ("nfl", "nba"):  # the other two have no league to be renewed
        raise ValueError("ESPN hasn't opened this league's new season yet")
    if sport == "fpl" and not (league_id.strip().isdigit() and entry_id.strip().isdigit()):
        raise ValueError("FPL needs the new league's id and your new team's id, both numbers")
    season = int(entry["season"])
    for table in (*_BY_SPORT, *(_UCL_ONLY if sport == "ucl" else ())):
        if session.scalar(text("select to_regclass(:t)"), {"t": table}) is None:
            continue  # dropped since
        mine = "" if table in _UCL_ONLY else " where sport = :s"
        session.execute(text(
            "insert into documents (key, payload, updated_at) "
            f"select :k, coalesce(jsonb_agg(to_jsonb(t)), '[]'), now() from (select * from {table}{mine}) t"),  # noqa: S608 - fixed names
            {"k": f"archive.{sport}.{season}.{table}", "s": sport})
        session.execute(text(f"delete from {table}{mine}"), {"s": sport})  # noqa: S608
    session.execute(text(
        "update documents set key = 'archive.' || :s || '.' || :y || '.' || key "
        "where key like :s || '.%'"), {"s": sport, "y": str(season)})
    session.execute(delete(M.Setting).where(M.Setting.key.in_(_SETTINGS[sport])))
    if sport in ("nfl", "nba"):
        set_setting(session, f"draft.{sport}.year", str(year_setting(sport, season + 1)))
    if sport == "fpl":
        set_setting(session, "draft.fpl.league_id", league_id.strip())
        set_setting(session, "draft.fpl.entry_id", entry_id.strip())
    doc[sport] = {"season": season + 1, "started": _day(now).isoformat()}
    session.execute(update(M.Document).where(M.Document.key == KEY).values(payload=doc, updated_at=func.now()))
    session.commit()
    return season + 1


# ---- for the pages ---------------------------------------------------------------------------


def result(session: Session, sport: str) -> str | None:
    """How it ended for you, in a sentence."""
    if sport == "ucl":
        row = session.scalars(
            select(M.LeagueStanding).where(M.LeagueStanding.entry_id == (get_setting(session, "ucl.entry_id") or ""))
            .order_by(M.LeagueStanding.matchday.desc()).limit(1)).first()
        return f"You finished with {row.total_points} points, {ordinal(row.rank)} in your league." if row else None
    entries: Iterable[M.LeagueEntry] = session.scalars(
        select(M.LeagueEntry).where(M.LeagueEntry.sport == sport)).all()
    me = next((e for e in entries if e.is_mine), None)
    if me is None:
        return None
    if sport == "fpl":
        return f"You finished {ordinal(me.rank)} with {me.total or 0:g} points." if me.rank else None
    last = session.scalars(
        select(M.Matchup).where(M.Matchup.sport == sport, M.Matchup.finished,
                                (M.Matchup.home_entry == me.entry_id) | (M.Matchup.away_entry == me.entry_id))
        .order_by(M.Matchup.round.desc()).limit(1)).first()
    if last is None:
        return None
    home = last.home_entry == me.entry_id
    mine, other = (last.home_points, last.away_points) if home else (last.away_points, last.home_points)
    how = "tied" if last.winner == "TIE" else "won" if (last.winner == "HOME") == home else "lost"
    return f"You {how} your last matchup {mine or 0:.1f}–{other or 0:.1f}."


def ordinal(n: int) -> str:
    end = "th" if n % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{end}"
