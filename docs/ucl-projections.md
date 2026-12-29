# What a Champions League projection counts

Every way UEFA Fantasy gives or takes points in 2026/27 is in a player's expected
points. The Players and Overview pages show the parts: tap a player's xPts.

| Way of scoring | Points | What the projection goes by |
|---|---|---|
| Playing, and reaching 60 minutes | 1, or 2 | **his own** minutes, line-ups and flags, with his price |
| Goals | GK, DEF 6 · MID 5 · FWD 4 | **his own** chances in his league (xG without penalties) and goals in this season's Champions League, mixed with what's usual at his price |
| Assists | 3 | **his own** xA and assists, mixed the same way |
| Goals from outside the box, penalties won | +1, +2 | **his own** from this season's Champions League, with his goals and assists |
| Player of the match | 3 | a share of what his goals and assists bring |
| Ball recoveries | 1 for every 3 | **his own** from this season's Champions League, mixed with his position's average |
| Saves | 1 for every 3 | the goals expected against his side, mixed with **his own** saves |
| Clean sheet | GK, DEF 4 · MID 1 | his side's defence against this opponent's attack |
| Goals conceded | GK, DEF −1 for every 2 | the same |
| Yellow and red cards, own goals, penalties missed or conceded | −1, −3, −2, −2, −1 | the average for his position |
| Penalties saved | 5 | the average for a keeper |

Goals, assists and the match award also move with the opponent.

## How much a player's own numbers count

They're mixed with what's usual, and the usual counts as a number of matches: the
less a number is down to luck, the fewer. All of it was measured on the 108 matches
of matchdays 1 to 6, each matchday predicted from the ones before it.

* **Ball recoveries** differ most between players, so his own record passes the
  average after two matches for a midfielder and about six for a defender.
* **Goals and assists**: his league numbers count one for one, against twelve
  matches of the usual. They added to what the price says at every position,
  defenders included.
* **Goals and assists in the Champions League** are mostly luck after six matches.
  One of those matches counts 0.3; counted in full, the projections got worse.
* **Cards and penalties**: nobody's own record said anything about his next match,
  so everyone gets the average. That can change with more matches.

## Is it better?

On matchdays 2 to 6, against the version that gave everyone the average for his
position or price:

| | Average only | Own numbers |
|---|---|---|
| Real points of its 11 best players each matchday | 4.98 | **5.33** |
| ... of its 25 best | 4.93 | **5.17** |
| ... of its 50 best | 4.43 | **4.67** |
| Correlation with the real points of those who played | 0.177 | **0.189** |
| Typical miss, all players (RMSE) | 2.394 | **2.390** |

The 132 likely starters it raised by 0.3 points or more scored 4.27 on average (4.32
expected, 3.75 before), and the 172 it lowered scored 3.20 (3.17 expected, 3.62
before). In total the gain is small, because most of a single match is luck. Both
versions were fitted on these matchdays; fitted without the one it predicts, the
gain stays, but five matchdays can't prove it.

The league numbers come from Understat and Sofascore and stood still from 1 November
2026. A player without 200 league minutes gets what's usual at his price.
