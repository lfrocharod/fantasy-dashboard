"""Your Champions League squad, kept by the app instead of read with a login.

It starts as the squad stored last and is carried over to each new matchday. You
confirm what you did in UEFA's app: transfers, captain, line-up, bank and free
transfers. Every change can be undone while its matchday is the current one, and
a squad UEFA wouldn't allow is refused with the reason.

The picks stay in `my_squad`, where every page and the optimizer read them. The
document `ucl.team` has what doesn't fit there: {"undo": [the state before each
change], "chips": {matchday: chip}, "in_play": {matchday: {"in": ids, "out": ids,
"captain": bool}}}.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from fantasy.config import Keys
from fantasy.core import models as M
from fantasy.core.store import get_document, get_setting, set_setting
from fantasy.leagues.ucl.model.optimizer import (
    LEAGUE_PHASE,
    MAX_PER_CLUB,
    SQUAD_QUOTA,
    SQUAD_SIZE,
    UNLIMITED,
    XI_MAX,
    XI_MIN,
    XI_SIZE,
)
from fantasy.leagues.ucl.types import SquadPick, TeamSheet

KEY = "ucl.team"  # in `documents`
BANK = "ucl.bank"
Chip = Literal["limitless", "wildcard"]
KEEP = 20  # changes that can be undone
MAX_IN_PLAY = 4  # substitutions between match days
FIRST_BENCH = 12  # UEFA numbers the bench 12 to 15
WORD = {"GK": ("goalkeeper", "goalkeepers"), "DEF": ("defender", "defenders"),
        "MID": ("midfielder", "midfielders"), "FWD": ("forward", "forwards")}


class TeamError(ValueError):
    """Why a change can't be right, in words for the page."""


@dataclass(frozen=True, slots=True)
class Member:
    """What the rules need to know of a player."""

    id: int
    name: str
    position: str
    club: str
    price: float


@dataclass(frozen=True, slots=True)
class Team:
    matchday: int
    picks: tuple[SquadPick, ...]
    bank: float


# ---- the rules -------------------------------------------------------------------------------


def squad_problem(squad: Sequence[Member], bank: float, matchday: int, chip: str | None = None) -> str | None:
    """Why UEFA wouldn't allow this squad, or None. The only place that knows the
    squad rules here, so that another set can take its place."""
    if len({m.id for m in squad}) != SQUAD_SIZE:
        return f"A squad has {SQUAD_SIZE} different players, this one has {len({m.id for m in squad})}."
    have = Counter(m.position for m in squad)
    for position, n in SQUAD_QUOTA.items():
        if have[position] != n:
            return f"A squad has {_n(n, position)}, this one has {have[position]}."
    if matchday <= LEAGUE_PHASE:  # the knockout rounds allow more
        club, n = Counter(m.club for m in squad).most_common(1)[0]
        if n > MAX_PER_CLUB:
            return f"That makes {n} players from {club}, and {MAX_PER_CLUB} are allowed."
    if chip != "limitless" and bank < -0.05:
        return f"That costs €{-bank:.1f}m more than you have."
    return None


def lineup_problem(squad: Sequence[Member], starters: Collection[int], captain: int | None) -> str | None:
    if not set(starters) <= {m.id for m in squad}:
        return "Someone in that line-up isn't in your squad."
    have = Counter(m.position for m in squad if m.id in set(starters))
    if have.total() != XI_SIZE:
        return f"A line-up has {XI_SIZE} players, this one has {have.total()}."
    for position in SQUAD_QUOTA:
        low, high = XI_MIN[position], XI_MAX[position]
        if have[position] < low:
            return f"A line-up needs at least {_n(low, position)}, this one has {have[position]}."
        if have[position] > high:
            return f"A line-up has {_n(high, position)} at most, this one has {have[position]}."
    if captain not in set(starters):
        return "The captain has to be in the line-up."
    return None


def _n(n: int, position: str) -> str:
    return f"{n} {WORD[position][n != 1]}"


# ---- reading ---------------------------------------------------------------------------------


def current(session: Session) -> int:
    from fantasy.leagues.ucl.views import current_matchday

    return current_matchday(session)


def load(session: Session, matchday: int) -> Team:
    rows = session.scalars(select(M.MySquad).where(M.MySquad.matchday == matchday)
                           .order_by(M.MySquad.is_starter.desc(), M.MySquad.bench_order, M.MySquad.player_id))
    played = (_doc(session)["in_play"]).get(str(matchday), {})
    came, went = set(played.get("in", ())), set(played.get("out", ()))
    picks = tuple(SquadPick(
        player_id=r.player_id, is_starter=r.is_starter, is_captain=r.is_captain, is_vice=r.is_vice,
        bench_order=r.bench_order, purchase_price=r.purchase_price,
        sub_flag=1 if r.player_id in came else 2 if r.player_id in went else 0) for r in rows)
    return Team(matchday, picks, _number(get_setting(session, BANK)))


def sheet(session: Session, matchday: int) -> TeamSheet:
    """What you changed between match days: after that UEFA makes no automatic
    substitutions. The official score isn't public."""
    played = _doc(session)["in_play"].get(str(matchday), {})
    return TeamSheet(in_play_subs=len(played.get("in", ())), captain_moved=bool(played.get("captain")))


def undoable(session: Session, matchday: int) -> str | None:
    """What an undo would take back, or None."""
    undo = _doc(session)["undo"]
    return undo[-1]["what"] if undo and undo[-1]["matchday"] == matchday else None


def _members(session: Session, ids: Collection[int]) -> dict[int, Member]:
    rows = session.execute(
        select(M.Player.uefa_player_id, M.Player.name, M.Player.position, M.Team.name, M.Player.price)
        .join(M.Team, M.Team.uefa_team_id == M.Player.team_id).where(M.Player.uefa_player_id.in_(ids))).tuples()
    found = {r[0]: Member(*r) for r in rows}
    if missing := set(ids) - found.keys():
        raise TeamError(f"{len(missing)} of those players aren't in this season's game.")
    return found


def _doc(session: Session) -> dict[str, Any]:
    return {"undo": [], "chips": {}, "in_play": {}, **(get_document(session, KEY) or {})}


def _number(value: str | None) -> float:
    try:
        return float(value or 0)
    except ValueError:
        return 0.0


# ---- changing --------------------------------------------------------------------------------


def transfer(session: Session, out: Sequence[int], in_: Sequence[int], *, captain: int | None = None,
             chip: Chip | None = None, bank: float | None = None) -> Team:
    """Players you swapped in UEFA's app, at today's prices unless you give the bank."""
    team = _open(session)
    mine = {p.player_id: p for p in team.picks}
    if not out or len(out) != len(in_) or len({*out, *in_}) != 2 * len(out):
        raise TeamError("A transfer takes one player out for each one in.")
    known = _members(session, {*mine, *out, *in_})
    if gone := [known[i].name for i in out if i not in mine]:
        raise TeamError(f"{', '.join(gone)} isn't in your squad. Did you confirm this already?")
    if here := [known[i].name for i in in_ if i in mine]:
        raise TeamError(f"{', '.join(here)} is in your squad already.")
    if Counter(known[i].position for i in out) != Counter(known[i].position for i in in_):
        raise TeamError("A player can only be replaced by one in the same position.")

    doc = _doc(session)
    used = chip or doc["chips"].get(str(team.matchday))
    if chip:
        if team.matchday in UNLIMITED:
            raise TeamError("Transfers are unlimited for this matchday anyway, so UEFA allows no chip.")
        if earlier := [md for md, c in doc["chips"].items() if c == chip and md != str(team.matchday)]:
            raise TeamError(f"You played {chip.title()} on matchday {earlier[0]} already.")
    left = round(team.bank + sum(known[i].price for i in out) - sum(known[i].price for i in in_), 1)
    left = left if bank is None else bank

    waiting: dict[str, list[int]] = {str(pos): [i for i in in_ if known[i].position == pos] for pos in SQUAD_QUOTA}
    picks = []
    for p in team.picks:
        if p.player_id in out:  # the new one takes the old one's place
            new = waiting[known[p.player_id].position].pop(0)
            p = replace(p, player_id=new, is_captain=False, is_vice=False, purchase_price=known[new].price, sub_flag=0)
        picks.append(p)
    armband = captain or next((p.player_id for p in picks if p.is_captain), None)
    if armband is None:
        raise TeamError("Your captain leaves with this transfer. Choose the new one.")
    picks = [replace(p, is_captain=p.player_id == armband) for p in picks]

    squad = [known[p.player_id] for p in picks]
    _refuse(squad_problem(squad, left, team.matchday, used))
    _refuse(lineup_problem(squad, _starters(picks), armband))
    what = ", ".join(known[i].name for i in in_) + " for " + ", ".join(known[i].name for i in out)
    return _save(session, team, Team(team.matchday, tuple(picks), left), what, chip=chip)


def set_lineup(session: Session, starters: Sequence[int], bench: Sequence[int], captain: int, *,
               in_play: bool = False) -> Team:
    """`bench` in the order UEFA would bring them on. `in_play`: changed between
    match days, not before the deadline."""
    team = _open(session)
    known = _members(session, {p.player_id for p in team.picks})
    if Counter([*starters, *bench]) != Counter(known.keys()):
        raise TeamError("The line-up and the bench together have to be your squad.")
    _refuse(lineup_problem(list(known.values()), starters, captain))
    picks = tuple(replace(p, is_starter=p.player_id in starters, is_captain=p.player_id == captain,
                          is_vice=p.is_vice and p.player_id in starters and p.player_id != captain,
                          bench_order=0 if p.player_id in starters else FIRST_BENCH + bench.index(p.player_id))
                  for p in team.picks)
    played = None
    if in_play:
        old = _doc(session)["in_play"].get(str(team.matchday), {})
        before = (_starters(team.picks) - set(old.get("in", ()))) | set(old.get("out", ()))  # at the deadline
        now = set(starters)
        moved = captain != next((p.player_id for p in team.picks if p.is_captain), None)
        came = sorted(now - before)
        played = {"in": came, "out": sorted(before - now),
                  "captain": bool(old.get("captain")) or moved}
        if len(came) > MAX_IN_PLAY:
            raise TeamError(f"UEFA allows {MAX_IN_PLAY} substitutions between match days.")
    return _save(session, team, replace(team, picks=picks), "line-up", played=played)


def correct(session: Session, *, bank: float | None = None, free_transfers: int | None = None) -> Team:
    """The two numbers UEFA's app shows, when the app counted wrongly."""
    team = _open(session)
    if bank is not None and not 0 <= bank <= 105:
        raise TeamError("The bank is between €0m and €105m.")
    if free_transfers is not None and not 0 <= free_transfers <= SQUAD_SIZE:
        raise TeamError(f"Free transfers are between 0 and {SQUAD_SIZE}.")
    what = " and ".join(w for w, v in (("bank", bank), ("free transfers", free_transfers)) if v is not None)
    if not what:
        raise TeamError("Nothing to correct.")
    return _save(session, team, replace(team, bank=team.bank if bank is None else bank), what, free=free_transfers)


def undo(session: Session) -> Team:
    """Take back the last change to this matchday's squad."""
    _lock(session)
    matchday, doc = current(session), _doc(session)
    if not doc["undo"] or doc["undo"][-1]["matchday"] != matchday:
        raise TeamError("There is no change to this matchday's squad to undo.")
    last = doc["undo"].pop()
    _write(session, Team(matchday, tuple(SquadPick(**p) for p in last["picks"]), last["bank"]))
    set_setting(session, Keys.FREE_TRANSFERS, last["free"])
    doc |= {"chips": last["chips"], "in_play": last["in_play"]}
    _put(session, doc)
    session.commit()
    return load(session, matchday)


def carry_over(session: Session) -> int | None:
    """Give a new matchday the squad of the one before. After Limitless that is the
    squad from before it, with its bank. Returns the matchday it came from, or None
    if there was nothing to do."""
    _lock(session)
    matchday = current(session)
    stored = sorted(session.scalars(select(M.MySquad.matchday).distinct().where(M.MySquad.matchday <= matchday)))
    if not stored or stored[-1] == matchday:
        session.rollback()
        return None
    source, chips = stored[-1], _doc(session)["chips"]
    team = load(session, source)
    if chips.get(str(source)) == "limitless" and len(stored) > 1:
        source = stored[-2]
        team = replace(load(session, source), bank=_number(get_setting(session, f"{BANK}.before_limitless")))
    for md in range(stored[-1] + 1, matchday + 1):  # also one that went by without an update
        _write(session, replace(team, matchday=md))
    session.commit()
    return source


def _open(session: Session) -> Team:
    """The current squad, for a change: nobody else changes it until the commit."""
    _lock(session)
    team = load(session, current(session))
    if len(team.picks) != SQUAD_SIZE:
        raise TeamError("There is no squad for this matchday yet. It's carried over with the next update.")
    return team


def _save(session: Session, before: Team, after: Team, what: str, *, chip: str | None = None,
          played: Mapping[str, Any] | None = None, free: int | None = None) -> Team:
    doc, md = _doc(session), str(before.matchday)
    doc["undo"] = [*doc["undo"], {
        "matchday": before.matchday, "what": what, "at": datetime.now(UTC).isoformat(), "bank": before.bank,
        "picks": [_plain(p) for p in before.picks], "free": get_setting(session, Keys.FREE_TRANSFERS) or "",
        "chips": dict(doc["chips"]), "in_play": dict(doc["in_play"]),
    }][-KEEP:]
    if chip:
        if chip == "limitless" and doc["chips"].get(md) != chip:
            set_setting(session, f"{BANK}.before_limitless", str(before.bank))
        doc["chips"] = {**doc["chips"], md: chip}
    if played is not None:
        doc["in_play"] = {md: dict(played)}
    _write(session, after)
    if free is not None:  # true for this squad: later transfers are counted from here
        set_setting(session, Keys.FREE_TRANSFERS, json.dumps(
            {"matchday": after.matchday, "left": free, "squad": sorted(p.player_id for p in after.picks)}))
    _put(session, doc)
    session.commit()
    return load(session, after.matchday)


def _write(session: Session, team: Team) -> None:
    session.execute(delete(M.MySquad).where(M.MySquad.matchday == team.matchday))
    session.execute(insert(M.MySquad), [{**_plain(p), "matchday": team.matchday} for p in team.picks])
    set_setting(session, BANK, str(team.bank))


def _plain(p: SquadPick) -> dict[str, Any]:
    return {"player_id": p.player_id, "is_starter": p.is_starter, "is_captain": p.is_captain, "is_vice": p.is_vice,
            "bench_order": p.bench_order, "purchase_price": p.purchase_price}


def _put(session: Session, doc: dict[str, Any]) -> None:
    save = insert(M.Document).values(key=KEY, payload=doc)
    session.execute(save.on_conflict_do_update(
        index_elements=[M.Document.key], set_={"payload": save.excluded.payload, "updated_at": func.now()}))


def _lock(session: Session) -> None:
    session.execute(text("set local idle_in_transaction_session_timeout = '60s'"))
    session.execute(text("select pg_advisory_xact_lock(hashtext('fantasy-ucl-team'))"))


def _starters(picks: Sequence[SquadPick]) -> set[int]:
    return {p.player_id for p in picks if p.is_starter}


def _refuse(problem: str | None) -> None:
    if problem:
        raise TeamError(problem)
