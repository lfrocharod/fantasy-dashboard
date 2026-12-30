"""Your Champions League squad, kept by the app instead of read with a login.

It starts as the squad stored last, which you confirm once, and is carried over to
each new matchday. You confirm what you did in UEFA's app: transfers, captain,
line-up, bank and free transfers. Every change can be undone until its matchday is
over, and a squad UEFA wouldn't allow is refused with the reason.

Once a matchday's deadline has passed its squad is locked, and a transfer
counts for the next one, whose squad is then written ahead of time.

The picks stay in `my_squad`, where every page and the optimizer read them. The
document `ucl.team` has what doesn't fit there: {"confirmed": bool, "undo": [the
state before each change], "chips": {matchday: chip}, "in_play": {matchday: {"in":
ids, "out": ids, "captain": bool}}}.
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
from fantasy.leagues.ucl import rules
from fantasy.leagues.ucl.rules import SQUAD_QUOTA, SQUAD_SIZE, UNLIMITED, XI_MAX, XI_MIN, XI_SIZE
from fantasy.leagues.ucl.types import SquadPick, TeamSheet

KEY = "ucl.team"  # in `documents`
BANK = "ucl.bank"
BANK_FOR = "ucl.bank.matchday"  # the matchday that bank belongs to
Chip = Literal["limitless", "wildcard"]
BEFORE_LIMITLESS = "ucl.bank.before_limitless"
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
    """Why UEFA wouldn't allow this squad, or None."""
    if len({m.id for m in squad}) != SQUAD_SIZE:
        return f"A squad has {SQUAD_SIZE} different players, this one has {len({m.id for m in squad})}."
    have = Counter(m.position for m in squad)
    for position, n in SQUAD_QUOTA.items():
        if have[position] != n:
            return f"A squad has {_n(n, position)}, this one has {have[position]}."
    club, n = Counter(m.club for m in squad).most_common(1)[0]
    if n > (allowed := rules.max_per_club(matchday)):
        return f"That makes {n} players from {club}, and {allowed} are allowed."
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


def locked(session: Session, matchday: int) -> bool:
    """Its deadline has passed, so a transfer made now is for the next one."""
    league = session.get(M.League, "ucl")
    if league and league.current_round == matchday and league.deadline and league.deadline <= datetime.now(UTC):
        return True
    return bool(session.scalar(select(func.count()).where(
        M.Fixture.matchday == matchday, M.Fixture.status.in_(("live", "finished")))))


def open_matchday(session: Session) -> int:
    """The matchday a transfer made now counts for."""
    matchday = current(session)
    return matchday + 1 if matchday < rules.FINAL and locked(session, matchday) else matchday


def load(session: Session, matchday: int) -> Team:
    rows = session.scalars(select(M.MySquad).where(M.MySquad.matchday == matchday)
                           .order_by(M.MySquad.is_starter.desc(), M.MySquad.bench_order, M.MySquad.player_id))
    picks = tuple(SquadPick(
        player_id=r.player_id, is_starter=r.is_starter, is_captain=r.is_captain, is_vice=r.is_vice,
        bench_order=r.bench_order, purchase_price=r.purchase_price) for r in rows)
    written = int(_number(get_setting(session, BANK_FOR))) or rules.LEAGUE_PHASE
    return Team(matchday, picks, _raised(_number(get_setting(session, BANK)), written, matchday))


def _raised(bank: float, before: int, after: int) -> float:
    """The bank of one matchday on another: UEFA gives everyone more after the league phase."""
    return round(bank + rules.budget(after) - rules.budget(before), 1)


def planned(session: Session, matchday: int) -> Team:
    """The squad for a matchday: its own, or what the ones before leave for it.
    After Limitless that is the squad from before it, with its bank."""
    team = load(session, matchday)
    if team.picks:
        return team
    stored = _stored(session, matchday)
    if not stored:
        return team
    source = stored[-1]
    if _doc(session)["chips"].get(str(source)) == "limitless" and len(stored) > 1:
        before = get_setting(session, BEFORE_LIMITLESS)
        return Team(matchday, load(session, stored[-2]).picks,
                    _raised(_number(before), source, matchday) if before else team.bank)
    return replace(team, picks=load(session, source).picks)


def rebuilt(session: Session, matchday: int) -> bool:
    """You told the app who came in for this matchday."""
    now = {p.player_id for p in planned(session, matchday).picks}
    return any(u["matchday"] == matchday and {p["player_id"] for p in u["picks"]} != now for u in _doc(session)["undo"])


def _stored(session: Session, before: int) -> list[int]:
    return sorted(session.scalars(select(M.MySquad.matchday).distinct().where(M.MySquad.matchday < before)))


def _squads(session: Session, matchday: int) -> dict[int, set[int]]:
    """{matchday: who was in your squad}, up to the one planned for `matchday`."""
    out: dict[int, set[int]] = {}
    for md, player in session.execute(
            select(M.MySquad.matchday, M.MySquad.player_id).where(M.MySquad.matchday < matchday)).tuples():
        out.setdefault(md, set()).add(player)
    out[matchday] = {p.player_id for p in planned(session, matchday).picks}
    return out


def confirmed(session: Session) -> bool:
    """You said once that the squad and its numbers are right."""
    return bool(_doc(session)["confirmed"])


def chips(session: Session) -> dict[str, int]:
    """{chip: the matchday you played it}. Until you've confirmed them, also what the
    squads of past matchdays look like."""
    from fantasy.leagues.ucl.model.chips import chips_played

    doc = _doc(session)
    said = {chip: int(md) for md, chip in doc["chips"].items()}
    return said if doc["confirmed"] else {**chips_played(_squads(session, open_matchday(session))), **said}


def free_transfers(session: Session, matchday: int) -> tuple[int, bool]:
    """(left for `matchday`, whether that's certain)."""
    from fantasy.leagues.ucl.model.optimizer import transfers_left

    left, sure = transfers_left(_squads(session, matchday), matchday, told=_told(session))
    return left, sure and confirmed(session)


def _told(session: Session) -> tuple[int, int, list[int]] | None:
    """The free transfers you read off UEFA's app, and the squad that was true for."""
    try:
        d = json.loads(get_setting(session, Keys.FREE_TRANSFERS) or "null")
        return (int(d["matchday"]), int(d["left"]), [int(p) for p in d["squad"]]) if d else None
    except (ValueError, KeyError, TypeError):
        return None


def sheet(session: Session, matchday: int) -> TeamSheet:
    """What you changed between match days: after that UEFA makes no automatic
    substitutions. The official score isn't public."""
    played = _doc(session)["in_play"].get(str(matchday), {})
    return TeamSheet(in_play_subs=len(played.get("in", ())), captain_moved=bool(played.get("captain")))


def undoable(session: Session) -> str | None:
    """What an undo would take back, or None."""
    undo = _doc(session)["undo"]
    return undo[-1]["what"] if undo and _until(undo[-1]) >= current(session) else None


def _until(change: Mapping[str, Any]) -> int:
    """The last matchday whose squad this change is in."""
    return int(change["matchday"]) + ("next" in change)


def _members(session: Session, ids: Collection[int]) -> dict[int, Member]:
    rows = session.execute(
        select(M.Player.uefa_player_id, M.Player.name, M.Player.position, M.Team.name, M.Player.price)
        .join(M.Team, M.Team.uefa_team_id == M.Player.team_id).where(M.Player.uefa_player_id.in_(ids))).tuples()
    found = {r[0]: Member(*r) for r in rows}
    if missing := set(ids) - found.keys():
        raise TeamError(f"{len(missing)} of those players aren't in this season's game.")
    return found


def _doc(session: Session) -> dict[str, Any]:
    return {"confirmed": False, "undo": [], "chips": {}, "in_play": {}, **(get_document(session, KEY) or {})}


def _number(value: str | None) -> float:
    try:
        return float(value or 0)
    except ValueError:
        return 0.0


# ---- changing --------------------------------------------------------------------------------


def enter(session: Session, players: Sequence[int], captain: int, *, bank: float | None = None) -> Team:
    """The whole squad at once: a new season's first one, or after a rebuild. The
    line-up the Optimizer would choose is filled in, for you to change."""
    from fantasy.leagues.ucl.question import lineup

    _lock(session)
    before = planned(session, open_matchday(session))
    known = _members(session, players)
    cost = sum(m.price for m in known.values())
    if bank is None:
        old = _members(session, [p.player_id for p in before.picks]).values()
        bank = round((before.bank + sum(m.price for m in old) if old else rules.budget(before.matchday)) - cost, 1)
    _refuse(squad_problem(list(known.values()), bank, before.matchday, _doc(session)["chips"].get(str(before.matchday))))
    starters, bench, _ = lineup(session, before.matchday, list(known), stay={captain})
    _refuse(lineup_problem(list(known.values()), starters, captain))
    order = {i: FIRST_BENCH + n for n, i in enumerate(bench)}
    picks = tuple(SquadPick(player_id=m.id, is_starter=m.id in starters, is_captain=m.id == captain,
                            bench_order=order.get(m.id, 0), purchase_price=m.price) for m in known.values())
    return _save(session, before, Team(before.matchday, picks, bank), "new squad")


def transfer(session: Session, out: Sequence[int], in_: Sequence[int], *, captain: int | None = None,
             chip: Chip | None = None, bank: float | None = None, late: bool = False) -> Team:
    """Players you swapped in UEFA's app, at today's prices unless you give the bank.
    `late`: made before the deadline, and confirmed after it."""
    team = _open(session, late=late)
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

    picks = _swapped(team.picks, out, in_, known)
    armband = captain or next((p.player_id for p in picks if p.is_captain), None)
    if armband is None:
        raise TeamError("Your captain leaves with this transfer. Choose the new one.")
    picks = [replace(p, is_captain=p.player_id == armband) for p in picks]

    squad = [known[p.player_id] for p in picks]
    _refuse(squad_problem(squad, left, team.matchday, used))
    _refuse(lineup_problem(squad, _starters(picks), armband))
    what = ", ".join(known[i].name for i in in_) + " for " + ", ".join(known[i].name for i in out)
    return _save(session, team, Team(team.matchday, tuple(picks), left), what, chip=chip)


def _swapped(picks: Sequence[SquadPick], out: Sequence[int], in_: Sequence[int],
             known: Mapping[int, Member]) -> list[SquadPick]:
    waiting: dict[str, list[int]] = {pos: [i for i in in_ if known[i].position == pos] for pos in WORD}
    done = []
    for p in picks:
        if p.player_id in out:  # the new one takes the old one's place
            new = waiting[known[p.player_id].position].pop(0)
            p = replace(p, player_id=new, is_captain=False, is_vice=False, purchase_price=known[new].price)
        done.append(p)
    return done


def settle(session: Session, matchday: int, out: Sequence[int], in_: Sequence[int], *, prices: Mapping[int, float],
           lineup: tuple[Sequence[int], Sequence[int], int] | None = None, bank: float | None = None) -> Team:
    """What you did before a matchday's deadline, told after it: transfers at the
    `prices` of then, and the (starters, bench, captain). The next matchday's squad
    follows if it's there already. The caller has the lock and commits."""
    team, coming = load(session, matchday), load(session, matchday + 1)
    mine = {p.player_id for p in team.picks}
    if len(mine) != SQUAD_SIZE:
        raise TeamError(f"There is no squad for matchday {matchday}.")
    if coming.picks and {p.player_id for p in coming.picks} != mine:
        raise TeamError(f"You confirmed transfers for matchday {matchday + 1} already. Undo them first.")
    known = _members(session, {*mine, *out, *in_})
    known = {i: replace(m, price=prices.get(i, m.price)) for i, m in known.items()}
    if len({*out, *in_}) != 2 * len(out) or not set(out) <= mine or set(in_) & mine:
        raise TeamError("Those transfers don't fit your squad.")
    if Counter(known[i].position for i in out) != Counter(known[i].position for i in in_):
        raise TeamError("A player can only be replaced by one in the same position.")
    left = round(team.bank + sum(known[i].price for i in out) - sum(known[i].price for i in in_), 1)
    left = left if bank is None else bank
    picks = _swapped(team.picks, out, in_, known)
    if lineup:
        starters, bench, captain = lineup
        picks = [replace(p, is_starter=p.player_id in starters, is_captain=p.player_id == captain, is_vice=False,
                         bench_order=0 if p.player_id in starters else FIRST_BENCH + bench.index(p.player_id))
                 for p in picks]
    armband = next((p.player_id for p in picks if p.is_captain), None)
    if armband is None:
        raise TeamError("Your captain leaves with that. Save the line-up and captain too.")
    squad = [known[p.player_id] for p in picks]
    _refuse(squad_problem(squad, left, matchday, _doc(session)["chips"].get(str(matchday))))
    _refuse(lineup_problem(squad, _starters(picks), armband))
    what = ", ".join(known[i].name for i in in_) + " for " + ", ".join(known[i].name for i in out) if out else "line-up"
    return _save(session, team, Team(matchday, tuple(picks), left), what, follows=coming if coming.picks else None)


def set_lineup(session: Session, starters: Sequence[int], bench: Sequence[int], captain: int, *,
               in_play: bool = False) -> Team:
    """`bench` in the order UEFA would bring them on. `in_play`: changed between
    match days, not before the deadline."""
    team = _open(session, late=True)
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


def correct(session: Session, *, bank: float | None = None, free_transfers: int | None = None,
            chips: Mapping[Chip, int | None] | None = None, confirm: bool = False) -> Team:
    """The numbers UEFA's app shows, when the app counted wrongly. `chips`: the
    matchday each was played, None for one you still have. `confirm`: the squad is
    right too, which the app asks once."""
    team = _open(session)
    if bank is not None and not 0 <= bank <= 105:
        raise TeamError("The bank is between €0m and €105m.")
    if free_transfers is not None and not 0 <= free_transfers <= SQUAD_SIZE:
        raise TeamError(f"Free transfers are between 0 and {SQUAD_SIZE}.")
    played = {str(md): chip for chip, md in (chips or {}).items() if md}
    if any(not 1 <= int(md) <= team.matchday or int(md) in UNLIMITED for md in played):
        raise TeamError("A chip can't have been played on that matchday.")
    if len(played) != sum(1 for md in (chips or {}).values() if md):
        raise TeamError("UEFA allows one chip a matchday.")
    what = " and ".join(w for w, v in (("bank", bank), ("free transfers", free_transfers), ("chips", chips))
                        if v is not None)
    if not what and not confirm:
        raise TeamError("Nothing to correct.")
    return _save(session, team, replace(team, bank=team.bank if bank is None else bank), what or "confirmation",
                 free=free_transfers, chips=played if chips is not None else None, confirm=confirm)


def undo(session: Session) -> Team:
    """Take back the last change to this matchday's squad, or the next one's."""
    _lock(session)
    doc = _doc(session)
    if not doc["undo"] or _until(doc["undo"][-1]) < current(session):
        raise TeamError("There is no change to this matchday's squad to undo.")
    last = doc["undo"].pop()
    _write(session, Team(last["matchday"], tuple(SquadPick(**p) for p in last["picks"]), last["bank"]))
    if "next" in last:
        _write(session, Team(last["matchday"] + 1, tuple(SquadPick(**p) for p in last["next"]),
                             _raised(last["bank"], last["matchday"], last["matchday"] + 1)))
    set_setting(session, Keys.FREE_TRANSFERS, last["free"])
    doc |= {"chips": last["chips"], "in_play": last["in_play"], "confirmed": last["confirmed"]}
    _put(session, doc)
    session.commit()
    return load(session, last["matchday"])


def carry_over(session: Session) -> int | None:
    """Give a new matchday the squad of the one before (see `planned`). Returns the
    matchday it came from, or None if there was nothing to do."""
    _lock(session)
    matchday = current(session)
    stored = _stored(session, matchday)
    if not stored or load(session, matchday).picks:
        session.rollback()
        return None
    for md in range(stored[-1] + 1, matchday + 1):  # also one that went by without an update
        _write(session, planned(session, md))
    session.commit()
    return stored[-1]


def _open(session: Session, late: bool = False) -> Team:
    """The squad a change is for: nobody else changes it until the commit. `late`:
    this matchday's, even though it is locked."""
    _lock(session)
    matchday, coming = current(session), open_matchday(session)
    if late and coming != matchday and load(session, coming).picks:
        raise TeamError(f"You confirmed transfers for matchday {coming} already. Undo them first.")
    team = planned(session, matchday if late else coming)
    if len(team.picks) != SQUAD_SIZE:
        raise TeamError("There is no squad for this matchday yet. It's carried over with the next update.")
    return team


def _save(session: Session, before: Team, after: Team, what: str, *, chip: str | None = None,
          played: Mapping[str, Any] | None = None, free: int | None = None,
          chips: Mapping[str, str] | None = None, confirm: bool = False, follows: Team | None = None) -> Team:
    """`follows`: the next matchday's squad, which gets the same picks."""
    doc, md = _doc(session), str(before.matchday)
    doc["undo"] = [*doc["undo"], {
        "matchday": before.matchday, "what": what, "at": datetime.now(UTC).isoformat(), "bank": before.bank,
        "picks": [_plain(p) for p in before.picks], "free": get_setting(session, Keys.FREE_TRANSFERS) or "",
        "chips": dict(doc["chips"]), "in_play": dict(doc["in_play"]), "confirmed": doc["confirmed"],
        **({"next": [_plain(p) for p in follows.picks]} if follows else {}),
    }][-KEEP:]
    if chips is not None:
        doc["chips"] = dict(chips)
    if chip:
        if chip == "limitless" and doc["chips"].get(md) != chip:
            set_setting(session, BEFORE_LIMITLESS, str(before.bank))
        doc["chips"] = {**doc["chips"], md: chip}
    if played is not None:
        doc["in_play"] = {md: dict(played)}
    doc["confirmed"] = doc["confirmed"] or confirm
    _write(session, after)
    if follows:
        _write(session, replace(after, matchday=follows.matchday,
                                bank=_raised(after.bank, after.matchday, follows.matchday)))
    if free is not None:  # true for this squad: later transfers are counted from here
        set_setting(session, Keys.FREE_TRANSFERS, json.dumps(
            {"matchday": after.matchday, "left": free, "squad": sorted(p.player_id for p in after.picks)}))
    _put(session, doc)
    session.commit()
    return load(session, after.matchday)


def _write(session: Session, team: Team) -> None:
    session.execute(delete(M.MySquad).where(M.MySquad.matchday == team.matchday))
    if team.picks:  # undoing the season's first squad leaves none
        session.execute(insert(M.MySquad), [{**_plain(p), "matchday": team.matchday} for p in team.picks])
    set_setting(session, BANK, str(team.bank))
    set_setting(session, BANK_FOR, str(team.matchday))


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
