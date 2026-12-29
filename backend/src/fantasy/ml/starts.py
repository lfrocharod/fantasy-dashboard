"""Fit and test the start chances (`fantasy ml starts DATA`).

DATA is a copy of https://github.com/olbauday/FPL-Core-Insights, which keeps what
FPL showed in every gameweek since 2025-26: who started, his minutes, and FPL's
chance of playing. The model learns from 2025-26 and is tested on the season after,
which it hasn't seen. The weights the app uses are then fitted on both.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from fantasy.leagues.fpl import start_model as SM
from fantasy.leagues.fpl.board import _DOUBT_START

TRAIN, TEST = "2025-2026", "2026-2027"
FIRST = SM.NEEDS + 1  # gameweek
_COLUMNS = ["id", "starts", "minutes", "chance_of_playing_this_round"]


def load(data: Path, season: str) -> pd.DataFrame:
    """One row per player and gameweek: gw, id, team, position, started, minutes, there."""
    out = []
    for folder in (data / "data" / season / "By Gameweek").glob("GW*"):
        stats, players = folder / "player_gameweek_stats.csv", folder / "players.csv"
        if not (stats.is_file() and players.is_file()):
            continue
        who = pd.read_csv(players, usecols=["player_id", "team_code", "position"])
        d = pd.read_csv(stats, usecols=_COLUMNS).merge(who, left_on="id", right_on="player_id")
        out.append(d.drop_duplicates("id").assign(gw=int(folder.name[2:])))
    d = pd.concat(out).sort_values(["gw", "id"])
    d["started"] = d["starts"] > 0
    d["there"] = d["chance_of_playing_this_round"].fillna(100) / 100
    return d


def rows(d: pd.DataFrame) -> pd.DataFrame:
    """The features before each gameweek from FIRST on, and whether he then started."""
    # places of the last line-up that are free now, by club and position
    d = d.assign(was_in=d.groupby("id")["started"].shift(1, fill_value=False))
    d["free"] = d["was_in"] * (1 - d["there"])
    d["opened"] = d.groupby(["gw", "team_code", "position"])["free"].transform("sum") - d["free"]
    out = []
    for pid, h in d.groupby("id"):
        log = list(h[["gw", "started", "minutes", "there", "opened", "position"]].itertuples(index=False))
        for i, now in enumerate(log):
            fit = [r for r in log[:i] if r.there > 0 or r.minutes > 0]
            if now.gw < FIRST or now.there <= 0 or not fit:
                continue
            x = SM.features(
                [r.minutes for r in fit], [r.started for r in fit], sum(r.minutes for r in log[:i]),
                now.gw - 1 - (i - len(fit)), now.position == "Goalkeeper", now.opened)
            out.append({"id": pid, "gw": now.gw, "there": now.there, "back": fit[-1] is not log[i - 1],
                        "y": int(now.started), **x})
    return pd.DataFrame(out)


def fit(x: pd.DataFrame) -> LogisticRegression:
    """On fit players only: a doubt and a return from injury have their own factors."""
    x = x[(x["there"] == 1) & ~x["back"]]
    return LogisticRegression(max_iter=5000).fit(x[list(SM.WEIGHTS)], x["y"])


def said(model: LogisticRegression, x: pd.DataFrame) -> pd.Series:
    share = x["there"].map(lambda c: _DOUBT_START.get(round(c * 100), c))
    return pd.Series(model.predict_proba(x[list(SM.WEIGHTS)])[:, 1], index=x.index) * share


def run(data: Path) -> None:
    train, test = rows(load(data, TRAIN)), rows(load(data, TEST))
    p = said(fit(train), test)
    print(f"{TEST}, gameweeks {test.gw.min()}-{test.gw.max()}, learned from {TRAIN} only:")
    print(f"  mean squared error {((p - test.y) ** 2).mean():.4f} over {len(test):,} chances")
    bins = pd.cut(p, [0, 0.1, 0.3, 0.5, 0.7, 0.85, 1])
    table = pd.DataFrame({"said": p, "started": test.y}).groupby(bins, observed=True)
    print(table.agg(players=("said", "size"), said=("said", "mean"), started=("started", "mean")).round(2))
    final = fit(pd.concat([train, test]))
    print("weights, fitted on both seasons:")
    for name, w in zip(SM.WEIGHTS, np.ravel(final.coef_), strict=True):
        print(f"  {name:10}{w:7.3f}")
    print(f"  intercept {final.intercept_[0]:7.3f}")
