"""After each Champions League deadline: did you make the suggested transfers?

Your squad isn't read from UEFA, so the app asks. Before a deadline every update
keeps what it suggested (`remember`). The first one after it asks (`ask`): a phone
message with the buttons Yes, No and Choose, and the same question on Home. Without
an answer nothing changes. The question is open until the next matchday's deadline.

The phone's buttons carry a random code. Only its hash is stored, and it works once.
ntfy's iPhone app shows nothing when a button is pressed, and can't change or remove
a message it has. So every press gets a message back that says what came of it.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fantasy.config import Docs
from fantasy.core import models as M
from fantasy.core import notify
from fantasy.core.store import get_document, put_document
from fantasy.leagues.ucl import team as T
from fantasy.leagues.ucl.rules import SOME

SUGGESTED, QUESTION, TEST = "ucl.suggested", "ucl.question", "ucl.question.test"  # in `documents`
SITE = "site"  # {"url"}: the address you opened the app at, for the phone's buttons
TEST_FOR = timedelta(hours=1)
SHOWN_FOR = timedelta(days=1)  # how long Home and Settings say what came of an answer
STAYS = 100.0  # points no projection reaches
Answer = Literal["yes", "no"]


@dataclass(frozen=True)
class Man:
    player_id: int
    position: str


def step(now: datetime | None = None) -> str:
    """After an update. Never raises: what happened, for a log that may be public."""
    from fantasy.core.database import session_factory

    at = now or datetime.now(UTC)
    try:
        with session_factory()() as session:
            if not T.locked(session, T.current(session)):
                return "question: " + ("suggestion kept" if remember(session, at) else "nothing suggested")
            return f"question: {ask(session, at)}"
    except Exception as e:  # noqa: BLE001 - a question can't fail the sync
        return f"question: failed ({type(e).__name__})"


# ---- before the deadline ---------------------------------------------------------------------


def remember(session: Session, now: datetime) -> bool:
    """Keep the suggested transfers, with today's prices and expected points."""
    doc, md = get_document(session, Docs.UCL_OPTIMIZER) or {}, T.current(session)
    team = T.load(session, md)
    squad = [p.player_id for p in team.picks]
    if doc.get("matchday") != md or doc.get("preSeason") or len(squad) != 15:
        return False
    swaps = doc.get("transfers") or []
    out, in_ = ([int(t[side]["playerId"]) for t in swaps] for side in ("out", "in"))
    if not set(out) <= set(squad) or set(in_) & set(squad):
        return False  # about another squad
    players = {p.uefa_player_id: p for p in session.scalars(
        select(M.Player).where(M.Player.uefa_player_id.in_([*squad, *in_])))}
    old = get_document(session, SUGGESTED) or {}
    put_document(session, SUGGESTED, {
        "matchday": md, "at": now.isoformat(), "out": out, "in": in_, "bank": team.bank,
        # the squad as this matchday began: a different one means you confirmed something yourself
        "began": old["began"] if old.get("matchday") == md else sorted(squad),
        "captain": ((doc.get("captains") or {}).get("safePick") or {}).get("playerId"),
        "names": {str(i): p.display_name or p.name for i, p in players.items()},
        "prices": {str(i): p.price for i, p in players.items()},
        "xpts": {str(i): x for i, x in _xpts(session, md, players).items()},
    })
    session.commit()
    return bool(swaps)


def _xpts(session: Session, md: int, ids: Any) -> dict[int, float]:
    P = M.Projection
    return {i: x or 0.0 for i, x in session.execute(
        select(P.player_id, P.xpts).where(P.matchday == md, P.player_id.in_(list(ids)))).tuples()}


def _early(session: Session, md: int, ids: Sequence[int]) -> set[int]:
    """Those whose match isn't on the matchday's last day, as the advice counts it."""
    F, P = M.Fixture, M.Player
    day = {team: at.date() for home, away, at in session.execute(
        select(F.home_team_id, F.away_team_id, F.kickoff).where(F.matchday == md)).tuples() if at for team in (home, away)}
    last = max(day.values(), default=None)
    return {i for i, team in session.execute(select(P.uefa_player_id, P.team_id).where(P.uefa_player_id.in_(ids))).tuples()
            if team in day and last and day[team] < last}


# ---- after it --------------------------------------------------------------------------------


def ask(session: Session, now: datetime) -> str:
    T._lock(session)
    md, said = T.current(session), get_document(session, SUGGESTED) or {}
    if (get_document(session, QUESTION) or {}).get("matchday") == md:
        return "asked already"
    if said.get("matchday") != md or not said["out"]:
        return "nothing to ask"
    if sorted(p.player_id for p in T.load(session, md).picks) != said["began"] or T._doc(session)["chips"].get(str(md)):
        return "you told the app yourself"
    code = secrets.token_urlsafe(24)
    q = {**said, "state": "open", "code": _hash(code), "asked": now.isoformat()}
    captain = captain_of(session, q) or "?"
    put_document(session, QUESTION, q)
    session.commit()  # before the message: the answer could be quick
    names = said["names"]
    lines = [f"{names[str(i)]} for {names[str(o)]}" for o, i in zip(said["out"], said["in"], strict=True)]
    what = "make this transfer" if len(lines) == 1 else "make these transfers"
    if len(lines) > SOME:
        what = "pick the new squad"
        lines = [f"{way}: {listed(names[str(i)] for i in said[side])}." for way, side in (("In", "in"), ("Out", "out"))]
    sent = _send(
        session, f"Matchday {md}: did you {what}?",
        "\n".join([*lines, f"Yes saves that and the suggested line-up, with {captain} as captain. "
                   "Press and hold this message to answer."]),
        code, "/ucl/optimizer#question")
    return "asked" if sent else "asked on Home only"


def open_question(session: Session) -> dict[str, Any] | None:
    q = get_document(session, QUESTION) or {}
    if q.get("state") != "open":
        return None
    if sorted(p.player_id for p in T.load(session, q["matchday"]).picks) != q["began"]:
        return None  # you've entered your transfers yourself since
    now = T.current(session)
    still = now == q["matchday"] or (now == q["matchday"] + 1 and not T.locked(session, now))
    return q if still else None


def captain_of(session: Session, q: Mapping[str, Any]) -> str:
    return str(q["names"].get(str(_lineup(session, q, q["out"], q["in"])[2]), ""))


def answer(session: Session, out: Sequence[int], in_: Sequence[int], lineup: bool) -> None:
    """Save what you did, in the squad that played. Raises TeamError, with nothing
    saved, if UEFA wouldn't allow it."""
    T._lock(session)
    q = open_question(session)
    if q is None:
        raise T.TeamError("That question is answered already, or the next deadline has passed.")
    md = q["matchday"]
    if out or in_ or lineup:
        if len(out) != len(in_):
            raise T.TeamError("A transfer takes one player out for each one in.")
        chosen = _lineup(session, q, out, in_) if lineup else None
        bank = T.load(session, md).bank
        T.settle(session, md, out, in_, prices={int(i): p for i, p in q["prices"].items()}, lineup=chosen,
                 bank=bank if bank != q["bank"] else None)  # corrected since: it has the transfers in it
    # saved together with the squad, or not at all
    put_document(session, QUESTION, {**q, "state": "answered", "result": _saved(session, q, out, in_, lineup)})
    session.commit()
    _log_choice(session, md, lineup)


def _saved(session: Session, q: Mapping[str, Any], out: Sequence[int], in_: Sequence[int], lineup: bool,
           ) -> dict[str, str]:
    session.flush()
    known, md = T._members(session, [*out, *in_]), q["matchday"]
    ins, outs = (listed(q["names"].get(str(i)) or known[i].name for i in side) for side in (in_, out))
    captain = next((p.player_id for p in T.load(session, md).picks if p.is_captain), None) if lineup else None
    text = f"Matchday {md}" + (f", with the suggested line-up and {T._members(session, [captain])[captain].name} as captain."
                               if captain else ".")
    what = f"{ins} in, {outs} out" if len(in_) <= SOME else f"the new squad, with {len(in_)} changes"
    return _result(f"Saved: {what}" if in_ else "Saved: no transfer",
                   f"{text} Not right? Undo it on the Optimizer." if in_ or lineup else f"{text} Your squad stays as it was.")


def _result(title: str, text: str) -> dict[str, str]:
    return {"title": title, "text": text, "at": datetime.now(UTC).isoformat()}


def listed(names: Iterable[str]) -> str:
    *most, last = [*names] or [""]
    return f"{', '.join(most)} and {last}" if most else last


def _lineup(session: Session, q: Mapping[str, Any], out: Sequence[int], in_: Sequence[int],
            ) -> tuple[list[int], list[int], int]:
    """(starters, bench, captain) for the squad after these transfers."""
    ids = [p.player_id for p in T.planned(session, q["matchday"]).picks if p.player_id not in out] + list(in_)
    starters, bench, best = lineup(session, q["matchday"], ids, xpts={int(i): x for i, x in q["xpts"].items()})
    return starters, bench, q["captain"] if q["captain"] in starters and not set(in_) & {best} else best


def lineup(session: Session, md: int, ids: Sequence[int], *, xpts: Mapping[int, float] | None = None,
           stay: Collection[int] = ()) -> tuple[list[int], list[int], int]:
    """(starters, bench, captain) of a squad, chosen as the Optimizer does, by the
    points expected before the deadline. `stay`: those who start whatever happens."""
    from fantasy.leagues.ucl.model.in_play import EARLY_CAPTAIN, EARLY_START
    from fantasy.leagues.ucl.model.xi import best_xi

    points = {**_xpts(session, md, ids), **(xpts or {})}
    known, early = T._members(session, ids), _early(session, md, ids)
    xi, bench, _, _ = best_xi([Man(i, known[i].position) for i in ids],  # type: ignore[misc]
                              lambda p: points.get(p.player_id, 0.0) + EARLY_START * (p.player_id in early)
                              + STAYS * (p.player_id in stay))
    if not xi:
        raise T.TeamError("No line-up is possible with those players.")
    starters = [p.player_id for p in xi]
    order = sorted(bench, key=lambda p: (p.position != "GK", -points.get(p.player_id, 0.0)))
    return (starters, [p.player_id for p in order],
            max(starters, key=lambda i: points.get(i, 0.0) + EARLY_CAPTAIN * (i in early)))


def _log_choice(session: Session, md: int, lineup: bool) -> None:
    """The page about past advice learns what you did."""
    from fantasy import advice

    try:
        picks = T.load(session, md).picks
        names = {str(i): m.name for i, m in T._members(session, [p.player_id for p in picks]).items()}
        season = advice.season_of(datetime.now(UTC))
        advice.save(session, "ucl", season, advice.Moves(md, sorted(names), names=names))
        if lineup:
            advice.save(session, "ucl", season, advice.Decision(round=md, advice=None, names=names, choice=advice.Lineup(
                [str(p.player_id) for p in picks if p.is_starter],
                next((str(p.player_id) for p in picks if p.is_captain), None))))
        session.commit()
    except Exception as e:  # noqa: BLE001 - your squad is saved, and that's what counts
        session.rollback()
        print(f"[fantasy] past advice after an answer: {type(e).__name__}", flush=True)


# ---- the phone -------------------------------------------------------------------------------


def from_phone(session: Session, code: str, said: Answer) -> bool:
    """An answer from the message's buttons, and a message back that says what came of
    it. False: nothing was saved. A wrong code gets no message: anyone could send one."""
    T._lock(session)
    test = get_document(session, TEST) or {}
    if _matches(code, test.get("code")):
        fresh = datetime.now(UTC) - datetime.fromisoformat(test["sent"]) < TEST_FOR
        done = test["answer"]
        if fresh and not done:
            put_document(session, TEST, {**test, "answer": said, "answered": datetime.now(UTC).isoformat()})
        session.commit()
        _tell(session, *(("Already answered", f"{test_result(done)}. Only the first answer counts.") if done
                         else (test_result(said), "Nothing was changed. A real answer gets a message like this too.") if fresh
                         else ("Not saved, because this test is too old", "Send a new one in Settings.")),
              "/settings?question=test")
        return fresh and not done
    q = get_document(session, QUESTION) or {}
    if not _matches(code, q.get("code")):
        session.rollback()
        return False
    if (had := q.get("result")) and (q["state"] == "answered" or q.get("used")):
        session.rollback()
        saved = q["state"] == "answered"
        _tell(session, "Already answered" if saved else had["title"], f"{had['title']}. {had['text']}" if saved else had["text"],
              "/ucl/optimizer" if saved else "/")
        return False
    if open_question(session) is None:
        moved = sorted(p.player_id for p in T.load(session, q["matchday"]).picks) != q["began"]
        session.rollback()
        _tell(session, "Not saved, because " + ("you've changed your team in the app since" if moved
                                                else "the next deadline has passed"),
              "Your team stays as the app has it. You can correct it on the Optimizer.")
        return False
    try:
        answer(session, *((q["out"], q["in"], True) if said == "yes" else ((), (), False)))
    except Exception as e:  # noqa: BLE001 - whatever went wrong, the phone has to hear it
        session.rollback()
        known = isinstance(e, T.TeamError)
        if not known:
            print(f"[fantasy] an answer from the phone: {type(e).__name__}", flush=True)
        result = _result("Not saved, because " + ("that team isn't possible" if known else "something went wrong"),
                         f"{e} Answer on Home instead." if known else "Answer on Home instead.")
        # used from here on: Home still has the question
        T._lock(session)
        put_document(session, QUESTION, {**(get_document(session, QUESTION) or {}), "used": True, "result": result})
        session.commit()
        _tell(session, result["title"], result["text"], "/")
        return False
    done = (get_document(session, QUESTION) or {})["result"]
    _tell(session, done["title"], done["text"])
    return True


def test_result(said: Answer) -> str:
    return f"Test worked: you answered {said.capitalize()}"


def last_result(session: Session) -> dict[str, str] | None:
    """What came of the last answer, for a day."""
    result = (get_document(session, QUESTION) or {}).get("result")
    recent = result and datetime.now(UTC) - datetime.fromisoformat(result["at"]) < SHOWN_FOR
    return result if recent else None


def _tell(session: Session, title: str, text: str, page: str = "/ucl/optimizer") -> None:
    site = _site(session)
    session.rollback()  # nothing stays open while the message goes out
    notify.notify(title, text, click=f"{site}{page}" if site else None)


def send_test(session: Session) -> bool:
    code = secrets.token_urlsafe(24)
    put_document(session, TEST, {"code": _hash(code), "sent": datetime.now(UTC).isoformat(), "answer": None})
    session.commit()
    return _send(session, "Test: did you make this transfer?",
                 "Only a test, nothing changes. Press and hold this message, then choose an answer.",
                 code, "/settings?question=choose")


def remember_site(session: Session, url: str) -> None:
    put_document(session, SITE, {"url": url.rstrip("/")})
    session.commit()


def _site(session: Session) -> str | None:
    vercel = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL")
    return f"https://{vercel}" if vercel else (get_document(session, SITE) or {}).get("url")


def _send(session: Session, title: str, text: str, code: str, choose: str) -> bool:
    site = _site(session)
    session.rollback()  # nothing stays open while the message goes out
    buttons = [
        *(notify.post_button(label, f"{site}/api/answer", {"code": code, "answer": said})
          for label, said in (("Yes, all", "yes"), ("No", "no"))),
        notify.open_button("Choose", f"{site}{choose}"),
    ] if site else []
    return notify.notify(title, text, buttons=buttons)


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _matches(code: str, kept: str | None) -> bool:
    return kept is not None and hmac.compare_digest(_hash(code), kept)
