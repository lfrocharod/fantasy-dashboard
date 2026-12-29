"""What a club's articles say about each of its players, as a few numbers.

Two things are read: the lineups an article predicts, and whether it says next to
a player's name that he may be rested or is set to start. Written for the extracts
`news.py` keeps, which are short, often automatic, and don't always agree.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

# Pages that are rewritten under their old date, so they can know the result, and
# sites that put new dates on old articles
UNSOUND = ("dongqiudi", "whoscored", "flashscore", "sofascore", "fotmob", "livescore", "aiscore", "365scores",
           "onefootball", "besoccer", "soccerway", "espn.", "onsidearena", "custommapposter")
TOLD = re.compile(r"\bFT\b|full[- ]time|half[- ]time|final whistle|confirmed (?:line-?ups?|teams?|xi|starting)"
                  r"|(?:line-?ups?|teams?|xi) (?:is|are|have been|has been )?(?:confirmed|announced)|highlights|player ratings"
                  r"|match report|as it happened", re.I)
VERSUS = re.compile(r"\bvs?\b\.?", re.I)
GAMEWEEK = re.compile(r"\b(?:gameweek|game week|matchweek|gw|mw)\s*(\d{1,2})\b", re.I)

# What is said after a name, or after a list of names, and right in front of one.
# "Out" and "doubtful" were tried too: they say nothing FPL's own flag doesn't, and
# often mean a cup match or an injury that is over.
AFTER = {
    "rest": r"\brest(?:ed)?\b|rotated|(?:on|to|from) the bench|benched|dropped|replaced|left out|make way|makes way",
    "start": r"(?:to|will|should|could|likely to|expected to) (?:\w+ )?(?:start|lead the line|keep his place|partner|play|feature)|"
             r"\bstarts\b|undroppable|keeps his place|in goal|gets the nod",
}
BEFORE = {"rest": r"in place of|instead of|ahead of|replac(?:es?|ing)|\brest(?:s|ing)?\b"}
_AFTER = {k: re.compile(v, re.I) for k, v in AFTER.items()}
_BEFORE = {k: re.compile(rf"(?:{v})\W*$", re.I) for k, v in BEFORE.items()}
NOT = re.compile(r"\b(?:not|no|never|without)\b|n't\b", re.I)
SENTENCE = re.compile(r"(?<=[a-z0-9)\"'][.!?;])\s+|\s*[\n\r|•●#]+\s*")
_XI = re.compile(r"\bXI\b|line-?ups?|\bprediction\s*:|\bstarting (?:eleven|11)\b|\b[3-5]-\d-\d(?:-\d)?\b", re.I)
_SUBS = re.compile(r"\b(?:subs?|substitutes|bench|injur\w*|out|unavailable|doubtful|absentees|suspended)\s*[:(]", re.I)
_BEFORE_THIS = re.compile(r"\b(?:last|previous) (?:match|game|time|season|week|weekend|line-?up|xi)|that (?:beat|started|faced|lost|drew|won)|"
                          r"\bstarted (?:in|against|the)\b", re.I)
_WORD = re.compile(r"[A-Za-z]{2,}")
COMMON = ("Junior", "Neto", "Santos", "Silva")  # not enough of a name by themselves
# How the papers write some players FPL writes another way
ALSO = {"A.Becker": "Alisson", "Yeremy": "Pino", "Jair Cunha": "Cunha", "Yarmoliuk": "Yarmolyuk", "Fatawu": "Issahaku",
        "João Pedro": "J. Pedro", "Kroupi.Jr": "Kroupi"}
FAR = 60  # characters from a name to what is said about him
BETWEEN = 3  # words between two names of a lineup: a name we don't know, a position
NAMED = 9  # of a club's players in one list: a lineup
HALF_LIFE = 36.0  # hours


@dataclass(frozen=True, slots=True)
class Man:
    id: str
    first: str
    second: str
    web: str


CUES = tuple(AFTER)
FEATURES = ("lineups", *CUES)


_LETTERS = str.maketrans("øØıłŁđð’‘–—", "oOilLdd''--") | {ord("ß"): "ss", ord("æ"): "ae"}


def plain(s: str) -> str:
    s = s.translate(_LETTERS)
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def names(squad: Sequence[Man]) -> dict[str, re.Pattern[str]]:
    """How each player is written, the most used player first in `squad`. A name that
    two of them share is the first one's, unless the other's first name is there."""
    forms: dict[str, set[str]] = {}
    for m in squad:
        first, second, web = plain(m.first).strip(), plain(m.second).strip(), plain(m.web).strip()
        web = re.sub(r"^(?:[A-Z][a-z]?\.\s*)+", "", web)
        last = second.split()[-1] if second else web
        own = {web, f"{first} {second}".strip(), ALSO.get(m.web, "")}
        if len(last) > 3 and last not in COMMON:
            own.add(last)
        forms[m.id] = {f for f in own if len(f) > 2}
    pats: dict[str, re.Pattern[str]] = {}
    taken: set[str] = set()
    for m in squad:
        given = (plain(m.first).split() or [""])[0]
        mine = {f if f not in taken else f"{given} {f}" for f in forms[m.id]}
        others = {(plain(o.first).split() or [""])[0] for o in squad if o.id != m.id and forms[o.id] & forms[m.id]} - {given, ""}
        taken |= forms[m.id]
        if mine:
            alt = "|".join(sorted((re.escape(f).replace(r"\ ", r"[\s-]+") for f in mine), key=len, reverse=True))
            not_his = "".join(rf"(?<!{re.escape(o)} )" for o in sorted(others))
            # a surname that starts a team-mate's name isn't his: "James Trafford"
            mates = "|".join(re.escape(f) for o in squad if o.id != m.id and plain(o.first).split()[:1] and
                             plain(o.first).split()[0] in mine for f in sorted(forms[o.id]))
            nor_his = rf"(?!\s(?:{mates})\b)" if mates else ""
            pats[m.id] = re.compile(rf"(?<![\w-]){not_his}(?:{alt})(?![\w-]){nor_his}")
    return pats


def club_words(names: Sequence[str]) -> re.Pattern[str]:
    """How clubs are written, from FPL's names for them."""
    also = {"Man City": "Manchester City", "Man Utd": "Manchester United|Man United", "Spurs": "Tottenham",
            "Nott'm Forest": "Nottingham Forest|Forest", "Wolves": "Wolverhampton", "Crystal Palace": "Palace",
            "Aston Villa": "Villa", "Coventry City": "Coventry", "Hull City": "Hull", "Ipswich Town": "Ipswich"}
    return re.compile(rf"\b(?:{'|'.join(re.escape(n) + (f'|{also[n]}' if n in also else '') for n in names)})\b", re.I)


def usable(article: Mapping[str, str], gw: int = 0, opponent: re.Pattern[str] | None = None) -> bool:
    """Not one that may know the result, and not one about another match."""
    host, title = urlsplit(article["url"]).netloc.lower(), plain(article.get("title", ""))
    if any(site in host for site in UNSOUND) or TOLD.search(f"{title} {article.get('text', '')}"):
        return False
    # a prediction that was turned into the real lineup kept its address
    if "predict" in article["url"].lower() and "starting line" in title.lower() and "predict" not in title.lower():
        return False
    if gw and any(int(n) != gw for n in GAMEWEEK.findall(title)):
        return False
    return not (opponent and VERSUS.search(title) and not opponent.search(title))


def lineup(text: str, pats: Mapping[str, re.Pattern[str]]) -> tuple[str, ...]:
    """The lineup an article names, if it names one: names one after the other."""
    hits = sorted((m.start(), m.end(), who) for who, p in pats.items() for m in p.finditer(text))
    best: list[str] = []
    run: list[str] = []
    end = 0
    for at, to, who in hits:
        gap = text[end:at]
        if run and (len(_WORD.findall(gap)) > BETWEEN or _SUBS.search(gap)):
            run = []
        heading = text[max(0, at - 160):at]
        if not run and (not _XI.search(heading) or _BEFORE_THIS.search(heading)):
            end = to
            continue
        if who not in run and len(run) < 11:
            run.append(who)
        end = to
        if len(run) > len(best):
            best = list(run)
    return tuple(best) if len(best) >= NAMED else ()


@dataclass(slots=True)
class Said:
    """What was written about one player. `named` and `left_out`: predicted lineups."""
    named: int = 0
    left_out: int = 0
    features: dict[str, float] = field(default_factory=lambda: dict.fromkeys(FEATURES, 0.0))

    def __bool__(self) -> bool:
        return self.named + self.left_out > 0 or any(self.features.values())


def read(articles: Iterable[Mapping[str, str]], squad: Sequence[Man], deadline: datetime,
         gw: int = 0, opponents: Sequence[str] = ()) -> dict[str, Said]:
    """{player id: what was written}. Newer articles count more, and a copy of one doesn't."""
    pats, against = names(squad), club_words(opponents) if opponents else None
    total = {m.id: Said() for m in squad}
    named, left_out = dict.fromkeys(total, 0.0), dict.fromkeys(total, 0.0)
    seen: set[object] = set()
    for a in sorted(articles, key=lambda a: a["at"], reverse=True):
        if not usable(a, gw, against):
            continue
        text = plain(f"{a.get('title', '')}\n{a.get('text', '')}")
        start = re.sub(r"\W+", "", a.get("text", ""))[:150]
        if start in seen:
            continue
        seen.add(start)
        hours = max(0.0, (deadline - datetime.fromisoformat(a["at"])).total_seconds() / 3600)
        weight = 0.5 ** (hours / HALF_LIFE)
        xi = lineup(text, pats) if against is None or against.search(text) else ()
        if xi and xi not in seen:
            seen.add(xi)
            for who, t in total.items():
                if who in xi:
                    t.named += 1
                    named[who] += weight
                else:
                    t.left_out += 1
                    left_out[who] += weight
        for who, cues in _said(text, pats).items():
            for c in cues:
                total[who].features[c] += weight
    for who, t in total.items():
        t.features = {k: math.log1p(v) for k, v in t.features.items()}
        t.features["lineups"] = math.log((named[who] + 0.5) / (left_out[who] + 0.5))
    return total


def _said(text: str, pats: Mapping[str, re.Pattern[str]]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for sentence in SENTENCE.split(text):
        hits = sorted((m.start(), m.end(), who) for who, p in pats.items() for m in p.finditer(sentence))
        i = 0
        while i < len(hits):
            j = i  # names in a row, as in "Saka, Rice and White", share what is said
            while j + 1 < len(hits) and re.fullmatch(r"[\s,/&()'-]*(?:and|plus|or)?[\s,(]*", sentence[hits[j][1]:hits[j + 1][0]]):
                j += 1
            after = sentence[hits[j][1]:min(hits[j][1] + FAR, hits[j + 1][0] if j + 1 < len(hits) else len(sentence))]
            before = sentence[max(0, hits[i][0] - 30, hits[i - 1][1] if i else 0):hits[i][0]]
            cues = {k for k, c in _BEFORE.items() if c.search(before)}
            for k, c in _AFTER.items():
                if (m := c.search(after)) and not NOT.search(after[max(0, m.start() - 12):m.start()]):
                    cues.add(k)
            for _, _, who in hits[i:j + 1]:
                if cues:
                    out.setdefault(who, set()).update(cues)
            i = j + 1
    return out
