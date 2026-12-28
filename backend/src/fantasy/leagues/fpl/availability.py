"""When an injured, suspended or doubtful player is back, read from FPL's news.

FPL gives a chance of playing for the next gameweek only. What happens after
that is in the news text: "Hamstring injury - Expected back 2 Jan",
"Suspended until 2 Jan" (the date is the match he's back for), or "Unknown
return date". This turns it into a chance of being available for each of his
club's remaining matches.

The numbers for coming back are measured on 2019-20 to 2025-26: regulars (at
least four starts in five gameweeks) who then missed some, against regulars
who didn't.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

OUT = ("i", "s", "n", "u")  # injured, suspended, ineligible, not in the squad

# No date given: assume six more weeks. Three in four regulars who had already
# missed several gameweeks were back within five to eight more.
ASSUMED_WEEKS = 6
# A regular back from injury starts less often than one who never left: about
# two thirds as often in the first match, then three quarters or a little more.
# After missing only a match or two, about 80-85%. He never quite caught up in
# the six matches measured, so the last figure holds.
RETURN_EASE = (0.65, 0.75, 0.75, 0.80)
SHORT_EASE = (0.80, 0.85)
SHORT_ABSENCE = 2  # matches
# A doubt for the next gameweek halves with every match after it.
DOUBT_FADE = 0.5

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_DATED = re.compile(r"(?:expected back|suspended until)\s+(\d{1,2})\s+([a-z]{3})", re.I)
_SEASON_OVER = re.compile(r"out for the (?:rest of the )?season|\bacl\b|cruciate|achilles", re.I)


def parse_return(news: str, today: date) -> date | None:
    """The date in "Expected back 2 Jan" / "Suspended until 2 Jan". FPL leaves
    the year out: it's the first such date that isn't more than two months
    gone, so "2 Jan" read in December is next year's."""
    m = _DATED.search(news or "")
    month = _MONTHS.get(m.group(2).lower()) if m else None
    if m is None or month is None:
        return None
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            d = date(year, month, int(m.group(1)))
        except ValueError:
            continue
        if d >= today - timedelta(days=60):
            return d
    return None


@dataclass(slots=True, frozen=True)
class Absence:
    back: date | None  # None: not again this season
    assumed: bool  # our estimate, FPL gave no date
    note: str  # for the page


def absence(el: Mapping[str, Any], today: date) -> Absence | None:
    """Why and for how long a player is out; None if he isn't."""
    status, news = el.get("status", "a"), str(el.get("news") or "")
    if status not in OUT:
        return None
    if status == "u":
        return Absence(None, False, "not in the squad")
    back = parse_return(news, today)
    if back is not None:
        return Absence(back, False, f"back around {back.day} {back:%b}")
    if _SEASON_OVER.search(news):
        return Absence(None, True, "no return date: we assume he's out for the season")
    back = today + timedelta(weeks=ASSUMED_WEEKS)
    return Absence(back, True, f"no return date: we assume he's out until about {back.day} {back:%b}")


def _eased(matches_back: int, missed: int) -> float:
    ease = SHORT_EASE if missed <= SHORT_ABSENCE else RETURN_EASE
    return ease[min(matches_back, len(ease) - 1)]


def play_chances(
    el: Mapping[str, Any], next_chance: float, matches: Sequence[tuple[bool, date]],
    today: date, missed: int = 0,
) -> list[float]:
    """Chance (0-1) he's available, relative to being fully fit, for each of
    his club's `matches`: (is it in the next gameweek, its date), in order.
    `next_chance` is FPL's own figure and decides the next gameweek.
    `missed`: gameweeks he has already sat out (`missed_gws`); if he's fit
    again, he's on his way back from those."""
    gone = absence(el, today)
    out: list[float] = []
    since_back = later = 0
    for is_next, day in matches:
        if gone is not None:
            if is_next or gone.back is None or day < gone.back:
                out.append(next_chance if is_next else 0.0)
                missed += 1
                continue
            out.append(_eased(since_back, missed) if el.get("status") == "i" else 1.0)
            since_back += 1
        elif missed and el.get("status", "a") == "a":
            out.append(next_chance * _eased(since_back, missed))
            since_back += 1
        elif is_next:
            out.append(next_chance)
        else:
            later += 1
            out.append(1.0 - (1.0 - next_chance) * DOUBT_FADE**later)
    return out


def missed_gws(
    el: Mapping[str, Any], deadlines: Mapping[int, date], minutes: Mapping[int, int]
) -> set[int]:
    """Gameweeks he sat out because he was out, not because he was benched:
    those since FPL posted the news about him. `deadlines` holds the completed
    gameweeks, `minutes` his minutes in the last few. Empty if he has played
    since. A player who is fit again only counts when his whole absence is
    inside those few gameweeks; before that there's no telling the two apart."""
    added = str(el.get("news_added") or "")[:10]
    try:
        since = datetime.strptime(added, "%Y-%m-%d").date()
    except ValueError:
        return set()
    gone = {gw for gw, d in deadlines.items() if d >= since}
    if any(minutes.get(gw, 0) > 0 for gw in gone):
        return set()
    if el.get("status", "a") not in OUT and not gone <= set(minutes):
        return set()
    return gone
