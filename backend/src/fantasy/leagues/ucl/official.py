"""A phone message when an official line-up leaves out one of your starters.

The first matches' team sheets come out about 75 minutes before the deadline. Then
this says who isn't starting and who to put in, and says it again only if that
changes. On a matchday whose matches all start together every line-up is known by
the deadline, so there the message has the whole plan: transfers, bench, captain.
Between match days `pipeline._maybe_alert` does it.

Your squad isn't read from UEFA. Until you've told the app a line-up for this
matchday, it goes by the team it suggested before the team sheets came out.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core import notify
from fantasy.core.store import get_document, put_document
from fantasy.leagues.ucl import question as Q
from fantasy.leagues.ucl import team as T
from fantasy.leagues.ucl.model.projections import OFFICIAL
from fantasy.leagues.ucl.rules import SOME

# {"matchday", "plan": the team suggested before the team sheets, "told": the last message, "missing": who it was about}
SHEETS = "ucl.sheets"
ROLE = {number: role for role, number in OFFICIAL.items()}
# With this little time left, a team sheet that isn't out yet isn't waited for.
WAIT_UNTIL = timedelta(minutes=45)


def step(now: datetime | None = None) -> str:
    """After an update. Never raises: what happened, for a log that may be public."""
    from fantasy.core.database import session_factory

    try:
        with session_factory()() as session:
            md = T.current(session)
            if T.locked(session, md):
                return "line-ups: the deadline has passed"
            return f"line-ups: {before_deadline(session, md, now or datetime.now(UTC))}"
    except Exception as e:  # noqa: BLE001 - a message can't fail the sync
        return f"line-ups: failed ({type(e).__name__})"


def before_deadline(session: Session, md: int, now: datetime) -> str:
    kept = get_document(session, SHEETS) or {}
    kept = kept if kept.get("matchday") == md else {}
    roles, plan = _roles(session, md), _plan(session, md)
    if not roles:
        if plan and plan != kept.get("plan"):
            put_document(session, SHEETS, {"matchday": md, "plan": plan})
            session.commit()
        return "none out yet"
    first, clubs, together = _opening(session, md)
    if not clubs <= _clubs(session, roles) and first and now < first - WAIT_UNTIL:
        return "waiting for the rest"
    said = _whole_plan(session, md, plan, roles) if together and plan else _instead(session, md, kept.get("plan"), plan, roles)
    if said is None:
        if not (back := [i for i in kept.get("missing") or () if roles.get(i) == "start"]):
            return "your starters are in them"
        who = Q.listed(_names(session, back).values())  # a line-up can change until the kickoff
        said = f"{who} {'is' if len(back) == 1 else 'are'} starting after all", ["Go back to the line-up you had."], [[], back]
    title, lines, what = said
    mark = hashlib.sha1(json.dumps(what).encode()).hexdigest()[:16]
    if mark == kept.get("told"):
        return "told already"
    if by := _deadline(session):
        lines.append(f"Until {by}.")
    site = Q._site(session)
    session.rollback()  # nothing stays open while the message goes out
    buttons = [notify.open_button("Open the app", f"{site}/ucl/optimizer")] if site else []
    if not notify.notify(f"Matchday {md}: {title}", "\n".join(lines), buttons=buttons):
        return "no message sent"
    put_document(session, SHEETS, {"matchday": md, "plan": kept.get("plan") or plan, "told": mark, "missing": what[0]})
    session.commit()
    return "message sent"


# ---- what to say -----------------------------------------------------------------------------


def _instead(session: Session, md: int, before: Mapping[str, Any] | None, plan: Mapping[str, Any] | None,
             roles: Mapping[int, str]) -> tuple[str, list[str], Any] | None:
    """Your starters who aren't starting, and the best line-up that keeps the others."""
    picks = T.planned(session, md).picks
    squad = [p.player_id for p in picks]
    follows = before is not None and set(before["out"]) <= set(squad) and not set(before["in"]) & set(squad)
    if follows and before and not _told_lineup(session, md):  # as if you had done what the app said
        squad = [i for i in squad if i not in before["out"]] + list(before["in"])
        start, captain, bought = list(before["start"]), before["captain"], list(before["in"])
    else:
        start = [p.player_id for p in picks if p.is_starter]
        captain, bought = next((p.player_id for p in picks if p.is_captain), None), []
    missing = [i for i in start if roles.get(i) in ("bench", "out")]
    if not missing or len(squad) != T.SQUAD_SIZE:
        return None
    xi, _, armband = Q.lineup(session, md, squad, stay=set(start) - set(missing))
    on, off = [i for i in xi if i not in start], [i for i in start if i not in xi]
    armband = captain if captain in xi and captain not in missing else armband
    more = (*plan["out"], *plan["in"], *(i for side in plan["fewer"] or () for i in side)) if plan else ()
    names = _names(session, [*squad, *more])
    lines = [f"{absent({names[i]: roles[i] for i in missing})}."]
    lines.append(f"Start {Q.listed(names[i] for i in on)} instead." if on else
                 f"Nobody on your bench can replace {'him' if len(missing) == 1 else 'them'}.")
    if armband != captain and armband:
        lines.append(f"New captain: {names[armband]}.")
    if plan and plan["in"] and (not before or (plan["out"], plan["in"]) != (before["out"], before["in"])):
        lines.append(f"{'If you still have to make your transfers' if bought else 'With a transfer'}, the best now: "
                     f"{_swaps(names, plan['out'], plan['in'])}.")
        if one := plan["fewer"]:
            lines.append(f"With one saved for the next matchday: {_swaps(names, *one) if one[0] else 'none'}.")
    title = f"{names[missing[0]]} isn't starting" if len(missing) == 1 else f"{len(missing)} of your starters aren't starting"
    return title, lines, [sorted(missing), sorted(on), sorted(off), armband]


def _whole_plan(session: Session, md: int, plan: Mapping[str, Any], roles: Mapping[int, str],
                ) -> tuple[str, list[str], Any]:
    """Everything to do before a deadline by which every line-up is known."""
    squad = [p.player_id for p in T.planned(session, md).picks]
    after = [i for i in squad if i not in plan["out"]] + list(plan["in"])
    names = _names(session, [*squad, *after])
    bench = [i for i in after if i not in plan["start"]]
    lines = [f"Transfers: {_swaps(names, plan['out'], plan['in'])}, together +{plan['gain']} points." if plan["in"]
             else "No transfer is worth it.",
             f"Bench: {Q.listed(names[i] for i in bench)}.", f"Captain: {names[plan['captain']]}."]
    if missing := {names[i]: roles[i] for i in squad if roles.get(i) in ("bench", "out")}:
        lines.append(f"In your squad now: {absent(missing)}.")
    # not the transfers: once you've made them and told the app, there's nothing new to say
    return "every line-up is out", lines, [[], plan["start"], plan["captain"]]


def absent(who: Mapping[str, str]) -> str:
    """{name: "bench" or "out"} in words, without the full stop."""
    bench, out = ([n for n, role in who.items() if role == r] for r in ("bench", "out"))
    parts = [f"{Q.listed(bench)} {'is' if len(bench) == 1 else 'are'} on the bench"] if bench else []
    parts += [f"{Q.listed(out)} {'is' if len(out) == 1 else 'are'} not in the squad"] if out else []
    return ", and ".join(parts)


def _swaps(names: Mapping[int, str], out: Sequence[int], in_: Sequence[int]) -> str:
    if len(in_) > SOME:
        return f"the new squad on the Optimizer, {len(in_)} changes"
    return Q.listed(f"{names[i]} for {names[o]}" for o, i in zip(out, in_, strict=True))


# ---- what the update stored ------------------------------------------------------------------


def _plan(session: Session, md: int) -> dict[str, Any] | None:
    """The suggested transfers, and the line-up after them. `fewer`: the best ones
    that save a free transfer, where the Optimizer compares that."""
    doc = get_document(session, Docs.UCL_OPTIMIZER) or {}
    picks = T.planned(session, md).picks
    squad = [p.player_id for p in picks]
    if doc.get("matchday") != md or doc.get("preSeason") or len(squad) != T.SQUAD_SIZE:
        return None
    out, in_ = ([int(t[side]["playerId"]) for t in doc.get("transfers") or []] for side in ("out", "in"))
    if not set(out) <= set(squad) or set(in_) & set(squad):
        return None  # about another squad
    yours = next((p.player_id for p in picks if p.is_captain), None)
    start, _, captain = Q._lineup(session, {"matchday": md, "xpts": {}, "captain": yours}, out, in_)
    fewer = next((p for p in (doc.get("saveOne") or {}).get("plans") or [] if len(p["in"]) < len(in_)), None)
    return {"out": out, "in": in_, "start": sorted(start), "captain": captain,
            "gain": round(sum(t.get("netGain") or 0.0 for t in doc.get("transfers") or []), 1),
            "fewer": [[int(p["playerId"]) for p in fewer[side]] for side in ("out", "in")] if fewer else None}


def _told_lineup(session: Session, md: int) -> bool:
    return any(u["matchday"] == md and u["what"] == "line-up" for u in T._doc(session)["undo"])


def _roles(session: Session, md: int) -> dict[int, str]:
    """{player: "start", "bench" or "out"}, for the clubs whose team sheet is out."""
    P = M.Projection
    return {i: ROLE[c["confirmed"]] for i, c in session.execute(
        select(P.player_id, P.components).where(P.matchday == md)).tuples() if (c or {}).get("confirmed") in ROLE}


def _clubs(session: Session, ids: Collection[int]) -> set[int]:
    return set(session.scalars(select(M.Player.team_id).where(M.Player.uefa_player_id.in_(ids)).distinct()))


def _opening(session: Session, md: int) -> tuple[datetime | None, set[int], bool]:
    """(the first kickoff, the clubs that play then, whether that's everybody)."""
    F = M.Fixture
    rows = [(at, {home, away}) for at, home, away in session.execute(
        select(F.kickoff, F.home_team_id, F.away_team_id).where(F.matchday == md)).tuples() if at]
    first = min((at for at, _ in rows), default=None)
    return first, {c for at, clubs in rows if at == first for c in clubs}, all(at == first for at, _ in rows)


def _names(session: Session, ids: Sequence[int]) -> dict[int, str]:
    P = M.Player
    return {i: shown or name for i, shown, name in session.execute(
        select(P.uefa_player_id, P.display_name, P.name).where(P.uefa_player_id.in_(ids))).tuples()}


def _deadline(session: Session) -> str | None:
    from fantasy.daily import ZONE

    league = session.get(M.League, "ucl")
    return f"{league.deadline.astimezone(ZONE):%H:%M}" if league and league.deadline else None
