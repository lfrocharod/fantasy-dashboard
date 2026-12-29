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

## Between the match days

A matchday runs over two or three days. Once a day's matches are over, UEFA lets you
take off up to four starters, whether they've played or not, for bench players still to
play, and give the armband to a starter still to play. The points of whoever goes off
are lost, nothing can be undone, and after any change there are no automatic
substitutions. None of it works when all matches start together (matchday 8, the final).

* **During the matchday** the Overview compares your team left alone, with what the
  automatic substitutions are worth, with the best team you can make of it. It only
  speaks up for a point or more, and never while the day's matches are on.
* **Before it** the recommended eleven starts players of the earlier days even if they're
  projected up to 2 points lower, and gives them the armband up to 1 point sooner. If
  they do badly, the others can still come on.

Tested on matchdays 2 to 6 with real points: 2,000 made-up squads that cost at most
€100m, with likely starters and at most three from a club.

| Points a matchday, against the highest projections left alone | |
|---|---|
| Moving the armband only, as the app did before | +0.2 |
| Swaps and armband between the match days | +1.0 |
| The same, with the earlier days' players first | **+2.0** |
| Earlier days' players first, then nothing changed | −0.3 |

Every row but the last was better on all five matchdays. When it advised a change it
expected 3.2 points from it and got 4.0; two in three paid off and one in five cost
points. Any lead for the early players from 2 points up did as well. The projections
were fitted on these same matchdays, so expect a little less.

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
