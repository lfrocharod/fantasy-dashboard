# How FPL's projected points are made

A player's number for one match is a mix of three views of him:

| View | Share | What it goes by |
|---|---|---|
| The learned model | about half | everything FPL counts, learned from past seasons ([docs/ml](ml/)) |
| His points per gameweek this season | about a quarter | everything he has scored |
| The app's own model | about a quarter | each way of scoring on its own, below |

The first two go by total points, so every way of scoring is in them already. The third works out each one. It also keeps a fifth for his recent points and FPL's draft rank, which say more about someone who has hardly played.

| Way of scoring | Points | Where his number comes from |
|---|---|---|
| Playing, and playing 60 minutes | 1, and 1 more | his start chance |
| Goals | 10 / 6 / 5 / 4 (keeper, defender, midfielder, forward) | his expected goals, his penalty duty, the opponent's defence |
| Assists | 3 | his expected assists, and the assists FPL adds for rebounds and penalties won |
| Clean sheet | 4 / 4 / 1 / 0 | the opponent's attack, his club's defence |
| Every two goals conceded | −1 (keeper, defender) | the same, counting full pairs only |
| Every three saves | 1 (keeper) | his saves, the opponent's attack |
| Penalty saved | 5 (keeper) | the average |
| Defensive contributions (10 for a defender, 12 for the others) | 2 | his own count, and how much it varies |
| Bonus | 1 to 3 | his bonus system points (BPS) |
| Yellow card | −1 | his own cards |
| Red card, own goal | −3, −2 | the average for his position |
| Penalty missed | −2 | the average for a penalty taker |

## His record and the average

After a few matches a player's own record is part skill, part luck. So it's mixed with the average for his position, which counts as much as a number of matches:

| | The average is worth |
|---|---|
| Expected goals, expected assists | 8 matches |
| Defensive contributions | 3 matches |
| Bonus system points | 5 matches |
| Saves | 20 matches |
| Yellow cards | 40 matches |

Saves would predict saves best with the average worth 5 matches. But a keeper who saves a lot also plays behind a weak defence, so for his points as a whole his own saves say less.
For red cards, own goals and penalties his own record added nothing, so they are averages.

## How it was checked

On 30,030 starts from 2022-23 to 2026-27, always with only what was known before the match, the app's own model now misses by 3.07 points instead of 3.11. Each way of scoring matches its real average. Before, bonus points came out 0.2 to 0.4 a match too low, goals conceded cost 0.2 too much and defensive contributions gave 0.1 to 0.2 too much.

On gameweeks 7 to 17 of 2026-27 the number you see got a little closer to the real points in 10 of 11 gameweeks. Lineups and waiver claims made with it did as well as before, on 2,200 made-up squads: the players it ranks highest are mostly the same. In gameweek 17, four in a hundred regulars moved by more than 0.2 points and none by more than 0.3.
