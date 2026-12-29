# FPL team news: what it adds to the start chances

FPL flags only about a third of the regular starters who then don't start. The rest is
in the news, so the app collects what is written about each club before a deadline
(`leagues/fpl/news.py`), reads it (`news_read.py`) and moves the start chance by it
(`news_model.py`). Everything runs in the app; no text goes to another service.

What is read:

- **Predicted lineups:** how many have him in and how many leave him out, the newest
  counting most. A copy of an article doesn't count twice.
- **Rested or starting:** whether an article says it right next to his name.

Articles about another match, pages that are rewritten under their old date and
anything that mentions a result or a confirmed lineup are left out.

"Injured", "doubtful" and "back in training" were read too, and dropped: with FPL's own
flags already in the chance, they added nothing.

To repeat the test, with read access to the app's database (or a file of the articles):

```bash
git clone --depth 1 https://github.com/olbauday/FPL-Core-Insights /tmp/fpl
uv run --extra ml fantasy ml news /tmp/fpl
```

## The test

The chance without news is the one in [fpl-starts.md](fpl-starts.md), learned from 2025-26
alone. What the news adds was learned from this season's other gameweeks and tried on the
one left out. The error is the mean squared distance between the chance and what happened.

```
gameweeks 5-18: 6,560 chances, news about 64% of them
mean squared error without and with news:
  learned from the other gameweeks    0.1061 -> 0.1029   better in 11 of 14 gameweeks
  only the ones with news             0.1025 -> 0.0975   better in 11 of 14 gameweeks
  learned from earlier gameweeks only 0.1089 -> 0.1060   better in 7 of 9 gameweeks
  news from 2.5+ hours before         0.1061 -> 0.1029   better in 12 of 14 gameweeks
  news from 9+ hours before           0.1061 -> 0.1039   better in 12 of 14 gameweeks
  news from 20+ hours before          0.1061 -> 0.1049   better in 12 of 14 gameweeks
             players  said  started
(0.0, 0.1]      2464  0.05     0.04
(0.1, 0.3]       759  0.18     0.23
(0.3, 0.5]       446  0.40     0.43
(0.5, 0.7]       407  0.60     0.64
(0.7, 0.85]      551  0.79     0.74
(0.85, 1.0]     1933  0.93     0.92
weights, fitted on all of them:
  lineups     0.569
  rest       -0.998
  start       0.871
  intercept   0.109
  stretch    -0.162
```

As a check, the news of one to three gameweeks earlier, put in the place of the right
one, gained almost nothing (0.0001 to 0.0002). Boosted trees did no better.

## What to keep in mind

- **The gain is small**, about 3%. Most lineups are easy to guess, and the sites are
  often wrong about the others.
- **Past articles were searched afterwards.** A page can be edited and keep its date. Of
  the ten biggest gains none came from such a page, and one leaked lineup was found
  elsewhere; the filters now leave it out. Only news collected live is free of this, from gameweek 18 on. Run the
  test again once there are a few of those.
- News from the last morning matters most, so the app looks 36, 9 and 2.5 hours before a
  deadline. Syncs rest at night: a Saturday deadline at 5:00 AM in Mexico City gets its last look
  the evening before.
- **Gameweeks days apart** find less: for gameweek 18, three days after 17, most articles
  were about the match before. Since then the search names the opponent and starts at
  the previous deadline.
- Which cues to keep was decided on the same gameweeks, so the real gain may be a bit smaller.
