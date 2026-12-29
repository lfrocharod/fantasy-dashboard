# FPL start chances: what was learned, and how well it does

`fantasy/leagues/fpl/start_model.py` gives the chance that a fit player starts his
club's next match. It is a logistic regression on six things known before the
deadline: his minutes in the last gameweek, the last three and the season, whether
he hasn't started once lately, whether he is a goalkeeper, and how many places of
the last line-up in his position are free now.

The data is [FPL-Core-Insights](https://github.com/olbauday/FPL-Core-Insights), which
keeps what FPL showed in every gameweek since 2025-26. To repeat this:

```bash
git clone --depth 1 https://github.com/olbauday/FPL-Core-Insights /tmp/fpl
uv run --extra ml fantasy ml starts /tmp/fpl
```

## The test

Learned from 2025-26 alone, then tried on gameweeks 4 to 17 of 2026-27: 6,900
chances of players FPL didn't rule out. The error is the mean squared distance between the
chance and what happened, so lower is better.

| | Mean squared error | Error on players between 10 and 90% | Starters named right, of 220 |
|---|---|---|---|
| The formula before | 0.121 | 0.171 | 182 |
| The same without its extra for injured team-mates | 0.111 | 0.154 | 184 |
| Learned | **0.104** | **0.142** | **185** |

It was better in each of the 14 gameweeks. The other way round, learned from 2026-27
and tried on 2025-26, a version without the free places had 0.109 against 0.134.

| Chance given | Players | Average chance | Really started |
|---|---|---|---|
| under 10% | 2,597 | 5% | 4% |
| 10-30% | 785 | 19% | 25% |
| 30-50% | 491 | 40% | 43% |
| 50-70% | 519 | 60% | 62% |
| 70-85% | 652 | 79% | 79% |
| over 85% | 1,848 | 92% | 93% |

What was wrong before: a player whose better-ranked team-mates were injured got an
extra chance for each, so squad players given 30 to 50% started 17% of the time.

## What it doesn't know

- The old formula also used FPL's draft rank, which the data doesn't have. Here it was
  rebuilt from how many managers own a player, so its error is an estimate.
- For the regular starters the gain is small (0.102 against 0.106). Who gets rested is
  in the news, not in the minutes.
- Boosted trees did no better on the same things (0.101 to 0.103), so the app keeps the
  model that fits in a few numbers.
- The weights in the app are fitted on both seasons. Fit them again once a season.
