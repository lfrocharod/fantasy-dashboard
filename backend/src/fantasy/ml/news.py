"""Does the team news improve the start chances? (`fantasy ml news DATA [NEWS]`)

DATA is FPL-Core-Insights, as for `fantasy ml starts`. The articles are the ones the
app has kept: from the database, which is only read, or from NEWS, a JSON file
{gameweek: {"clubs": {short name: [articles]}}}. The start chance without news is
learned from 2025-26. What the news adds to it is learned from the other
gameweeks and tried on the one left out.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from fantasy.leagues.fpl import news as N
from fantasy.leagues.fpl import news_model as NM
from fantasy.leagues.fpl import news_read as R
from fantasy.ml import starts as ST

F = NDArray[np.float64]
FEATURES = list(NM.WEIGHTS)
RIDGE = 3.0


def learn(base: F, x: F, y: F, strength: float) -> F:
    """Ridge logistic regression on top of the chance without news. The last two
    weights are the intercept and how far that chance itself is stretched."""
    z = np.column_stack([x, np.ones(len(x)), base])
    w, keep = np.zeros(z.shape[1]), np.full(z.shape[1], strength)
    for _ in range(50):
        p = 1 / (1 + np.exp(-(base + z @ w)))
        step = np.linalg.solve((z * (p * (1 - p))[:, None]).T @ z + np.diag(keep), z.T @ (y - p) - keep * w)
        w += step
        if np.abs(step).max() < 1e-7:
            break
    return w


def told(base: F, x: F, w: F) -> F:
    return np.asarray(1 / (1 + np.exp(-(base + np.column_stack([x, np.ones(len(x)), base]) @ w))))


def kept() -> dict[int, dict[str, Any]]:  # pragma: no cover - database
    from fantasy.config import Env
    from fantasy.core.db import DB

    db = DB(Env.load().database_url)
    try:
        return {gw: doc for gw in range(1, 39) if (doc := db.get_document(N.key(gw)))}
    finally:
        db.close()


def table(data: Path, news: dict[int, dict[str, Any]], before: float = 0) -> pd.DataFrame:
    """Each start chance without news, what was written at least `before` hours ahead
    of the deadline, and whether he started."""
    d = ST.load(data, ST.TEST)
    t = ST.rows(d)
    t["p"] = ST.said(ST.fit(ST.rows(ST.load(data, ST.TRAIN))), t)
    t = t.merge(d[["gw", "id", "team_code", "position"]], on=["gw", "id"])
    # a match that hasn't been played, or two in one gameweek, can't be scored
    eleven = d[d.starts == 1].groupby(["gw", "team_code"]).size()
    t = t[[eleven.get((g, c), 0) == 11 for g, c in zip(t.gw, t.team_code, strict=True)]]

    folder = data / "data" / ST.TEST
    teams = pd.read_csv(folder / "teams.csv").set_index("code")
    clubs, full = teams.short_name.to_dict(), teams["name"].to_dict()
    when = pd.read_csv(folder / "gameweek_summaries.csv").drop_duplicates("id", keep="last").set_index("id").deadline_time
    out = []
    for gw, doc in sorted(news.items()):
        people = pd.read_csv(folder / "By Gameweek" / f"GW{gw}" / "players.csv").fillna("")
        m = pd.read_csv(folder / "By Gameweek" / f"GW{gw}" / "matches.csv")
        m = m[m.match_id.str.contains("-prem-")]
        against = dict(zip(m.home_team, m.away_team, strict=True)) | dict(zip(m.away_team, m.home_team, strict=True))
        used = d[d.gw < gw].groupby("id").minutes.sum()
        people = people.assign(used=people.player_id.map(used).fillna(0)).sort_values("used", ascending=False)
        for code, squad in people.groupby("team_code"):
            men = [R.Man(str(r.player_id), r.first_name, r.second_name, r.web_name) for r in squad.itertuples()]
            at = datetime.fromisoformat(when[gw])
            found = [a for a in doc["clubs"].get(clubs[code], [])
                     if at - datetime.fromisoformat(a["at"]) >= timedelta(hours=before)]
            other = full.get(against.get(code), "")
            out += [{"gw": gw, "id": int(who), "heard": bool(f), **f.features}
                    for who, f in R.read(found, men, at, gw, [other] if other else []).items()]
    t = t.merge(pd.DataFrame(out), on=["gw", "id"]).reset_index(drop=True)
    t["base"] = t.p.map(NM.log_odds)
    return t


def fit(t: pd.DataFrame) -> F:
    t = t[t.heard]
    return learn(t.base.to_numpy(), t[FEATURES].to_numpy(), t.y.to_numpy(float), RIDGE)


def said(t: pd.DataFrame, w: F) -> F:
    return np.where(t.heard, told(t.base.to_numpy(), t[FEATURES].to_numpy(), w), t.p)


def tried(t: pd.DataFrame, use: pd.DataFrame | None = None, ahead: bool = False) -> F:
    """The chances of each gameweek, learned from all the others, or with `ahead` only
    from the ones before it (at least five). `use`: the news it's then given."""
    use = t if use is None else use
    out = np.full(len(t), np.nan)
    for gw in t.gw.unique():
        learn_from = t[t.gw < gw] if ahead else t[t.gw != gw]
        if learn_from.gw.nunique() >= 5:
            out[t.gw == gw] = said(use[t.gw == gw], fit(learn_from))
    return out


def _line(name: str, t: pd.DataFrame, p: F) -> str:
    m = ~np.isnan(p)
    t, q = t[m], p[m]
    gain = pd.Series((t.p - t.y) ** 2 - (q - t.y) ** 2).groupby(t.gw).mean()
    return (f"  {name:36}{((t.p - t.y) ** 2).mean():.4f} -> {((q - t.y) ** 2).mean():.4f}"
            f"   better in {(gain > 0).sum()} of {len(gain)} gameweeks")


def run(data: Path, file: Path | None) -> None:
    news = {int(k): v for k, v in json.loads(file.read_text()).items()} if file else kept()
    t = table(data, news)
    print(f"gameweeks {t.gw.min()}-{t.gw.max()}: {len(t):,} chances, news about {t.heard.mean():.0%} of them")
    print("mean squared error without and with news:")
    whole = tried(t)
    print(_line("learned from the other gameweeks", t, whole))
    print(_line("only the ones with news", t, np.where(t.heard, whole, np.nan)))
    print(_line("learned from earlier gameweeks only", t, tried(t, ahead=True)))
    for hours in (2.5, 9, 20):
        print(_line(f"news from {hours}+ hours before", t, tried(t, table(data, news, hours))))
    table_ = pd.DataFrame({"said": whole, "started": t.y}).groupby(pd.cut(whole, [0, 0.1, 0.3, 0.5, 0.7, 0.85, 1]), observed=True)
    print(table_.agg(players=("said", "size"), said=("said", "mean"), started=("started", "mean")).round(2))
    print("weights, fitted on all of them:")
    for name, w in zip([*FEATURES, "intercept", "stretch"], fit(t), strict=True):
        print(f"  {name:10}{w:7.3f}")
