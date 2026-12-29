"""What the team news does to a start chance.

`news_read` turns a club's articles into three numbers per player: how the predicted
lineups lean, and whether he's said to be rested or to start. This moves the
chance from his record and FPL's flags (`start_model`, `board._avail`) by them. The
weights are learned from this season's articles by `fantasy ml news`, which also
tests them: docs/ml/fpl-news.md.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from fantasy.leagues.fpl.news_read import Man, Said, read

# Fitted on gameweeks 5-18 of 2026-27, the last one only for the clubs that had played.
WEIGHTS = {"lineups": 0.569, "rest": -0.998, "start": 0.871}
INTERCEPT = 0.109
STRETCH = -0.162  # of the chance without news, as log odds
LEAST, MOST = 0.01, 0.99


def log_odds(p: float) -> float:
    p = min(MOST, max(LEAST, p))
    return math.log(p / (1 - p))


def chance(p: float, said: Said | None) -> float:
    """His start chance `p`, after the news. No news, or no chance: as it was."""
    if not said or p <= 0:
        return p
    x = (1 + STRETCH) * log_odds(p) + INTERCEPT + sum(w * said.features[k] for k, w in WEIGHTS.items())
    return min(MOST, 1 / (1 + math.exp(-x)))


def listen(doc: Mapping[str, Any] | None, gw: int, deadline: datetime, teams: Sequence[Mapping[str, Any]],
           elements: Sequence[Mapping[str, Any]], fixtures: Sequence[Mapping[str, Any]]) -> dict[int, Said]:
    """{FPL's player id: what was written about him} for the coming gameweek."""
    clubs = (doc or {}).get("clubs") or {}
    name = {t["id"]: str(t["name"]) for t in teams}
    against: defaultdict[int, list[str]] = defaultdict(list)
    for f in fixtures:
        against[f["h"]].append(name[f["a"]])
        against[f["a"]].append(name[f["h"]])
    squads: defaultdict[int, list[Man]] = defaultdict(list)
    for el in sorted(elements, key=lambda e: -int(e.get("minutes") or 0)):
        squads[el["team"]].append(Man(str(el["id"]), str(el.get("first_name") or ""), str(el.get("second_name") or ""),
                                      str(el.get("web_name") or "")))
    out: dict[int, Said] = {}
    for t in teams:
        if articles := clubs.get(t["short_name"]):
            said = read(articles, squads[t["id"]], deadline, gw, against[t["id"]])
            out |= {int(who): s for who, s in said.items() if s}
    return out
