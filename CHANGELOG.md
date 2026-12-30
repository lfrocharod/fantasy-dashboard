# Changelog

Notable changes, newest first. The app is versioned as a whole: a fix bumps the
patch, a feature the minor. Each version is a tag and a GitHub release.

## [Unreleased]

### Added
- **Demo:** a Champions League matchday already played and one still to come, so form,
  start chances and the page on past advice have something to show. Its dates move on by
  themselves once they've passed.
- **UCL:** the knockout rounds, up to the final ([how](docs/ucl-projections.md#the-knockout-rounds)).
  Before the play-offs and the round of 16 every transfer is free, so the Optimizer advises
  a whole new squad. From then on the eleven, the bench and the captain are those after the
  suggested transfers, until you confirm what you did, with one button for all of them. The
  phone's messages and Home go by the same. Between two rounds, until the next matches are
  known, the pages say so instead of showing zeros, and the checklist names starters without
  a match.
- **UCL:** the phone says what came of your answer to "did you make these transfers?":
  "Saved: Malen in, Dembélé out", "Saved: no transfer", "Already answered", or why nothing
  was saved. Home and Settings say the same for a day, and Settings shows a test's answer
  after "Choose" too.
- **UCL:** your phone hears when an official lineup leaves out one of your starters:
  who isn't starting, who to put in, and the new captain if it's him. On a matchday
  whose matches all start together the message has the whole plan instead, because
  every lineup is out before the deadline: transfers, bench and captain.
- **NBA:** the page on past advice has your NBA nights: what the app's lineup made and
  what yours did. A night's points are what ESPN's season totals grew by, so no update
  asks for more than before. Nights with the same lineup on both sides aren't listed.
- Home says when a league isn't updated every hour, such as "UCL data 11h ago, updates
  daily until January 18", and what a paused one waits for.
- **FPL:** start chances also go by the team news from before the deadline: how many
  predicted lineups a player is in, and whether he's said to be rested or to start.
  The reason next to the chance says so, and Team watch links to the articles. A
  small gain, tested on gameweeks the model hadn't seen (docs/ml/fpl-news.md).
- **FPL:** Team watch places each club's lineup where the players really play: full-backs
  and wingers on their side, holding midfielders behind attacking ones, with the
  formation that makes (4-2-3-1, say). FPL itself only says defender or midfielder.
- **UCL:** after each deadline your phone asks if you made the suggested transfers,
  with the buttons Yes, No and Choose. Home has the same question until you answer
  or the next deadline passes. Settings has a button to try it.
- **FPL:** the Start chances page shows how the chances turned out: after every
  gameweek, how many starters they named, next to simply expecting the same
  lineup again, and the biggest misses.
- **FPL:** start chances are learned from who really started since 2025-26. On this
  season's gameweeks 4 to 17, which the model hadn't seen, they were about 14%
  closer to what happened than the old formula. It had rated squad players too high.
- **UCL:** the main reason behind every start chance, in Team watch and on a new
  Start chances page: your squad, and the most picked players who may not start.
- **FPL:** the hourly sync on Vercel can collect team news from before each
  deadline (a free search service, off without its key). Nothing uses it yet:
  it's what a model of our own will be trained and tested on.
- **FPL:** the main reason behind every start chance, and a page with the ones
  that matter: your squad, free agents likely to start, and who moved since the
  last gameweek.
- **FPL:** Team watch draws each club's likely lineup on a pitch, with how
  likely its shape is and who else might start. A doubtful player can be in it.
- **FPL:** a waiver plan: your claims in the order to enter them, who to drop
  for each, your place in the waiver order and when claims close.
- **FPL:** opening an FPL page or Home asks FPL who owns whom, so a player you
  have just added or dropped counts at once, without a login and without waiting
  for the next sync. The page opens with next gameweek's lineup and says who is
  new; the gameweek that's over has moved to the bottom.
- **FPL:** the recommended lineup counts automatic substitutions. Someone who may
  not play can start if the first man on the bench would come on for him and he
  is worth more when he does play, and the page says so. The Optimizer shows
  that lineup too, with and without the pickups it suggests.
- **FPL:** Home says when waivers close and when the lineup locks, during the
  last day before each, and its waiver tips open the waiver plan.
- **UCL:** the Champions League syncs from the website's own host, without a login or
  the home machine: daily on quiet days, hourly around a matchday, every 15 minutes
  before a deadline and during matches. "Sync now" covers it too.
- **UCL:** your squad is kept in the app. Confirm it once on the Optimizer page, then
  tell it each transfer, chip and line-up change; the advice follows at once.
- **UCL:** tap a player's expected points to see what they're made of: playing,
  goals, assists, balls recovered, clean sheet, cards and the rest.
- **UCL:** when all matches of the next matchday start together, the Optimizer
  compares using every free transfer now with saving one until the teams are out.
- **UCL:** what to change between the days of a matchday: who to take off, played
  or not, for whom, and who gets the armband, less what UEFA's automatic
  substitutions are worth. It's on the Overview and in the phone message.
- **NBA:** a pickup plan for the whole matchup: who to add, whom to drop, on
  which day, and what it does to your points and your win chance. One spot can
  serve several players in turn.
- One phone message a day, only when there's something to do: FPL and Champions
  League deadlines, NBA pickups and lineups. It comes from whichever machine
  syncs first after 8:00. An NBA starter ruled out later in the day is told once.
- Home has a "Sync now" button for each league.
- The hourly updates run until 23:20, so late NFL and NBA games count the same evening.
- The daily phone message covers the NFL lineup too. A league that misses two
  updates in a row is told once, and once more when it works again.
- **NBA:** on game evenings the app checks every 15 minutes whether one of your
  starters was ruled out, and tells your phone who to start instead and who to
  pick up.
- The FPL model's predictions come from the website's host once a day, with the
  model in the database, so they no longer need the home machine.
- A finished season rests: updates, phone messages and warnings stop a week after
  a league's final, and its pages say how it ended. Once a week the app looks
  whether the next season is open, tells your phone, and Settings starts it with
  last season's numbers kept apart.
- A page that shows how past advice did: the app's lineups, claims and transfers
  next to yours, on real points. FPL goes back to gameweek 7 and the Champions
  League to matchday 2, from the points the app had saved then.
- A note next to "Data updated" when one source behind a league has gone quiet:
  since which day its numbers stand still.
- An icon and a short name for a phone's home screen.


### Fixed
- **UCL:** answer the phone's question while Home, the Optimizer or Settings is open, and
  the page shows it by itself. You had to reload it before.
- **UCL:** the bank gets the €5 million that UEFA gives everyone after the league phase.
- **UCL:** the phone's messages name the same captain as the pages. They could name another
  one when two were close.
- **UCL:** the Fixtures page shows every matchday whose matches are known, not just the
  league phase, and Teams and Start chances leave out clubs without a match.
- **UCL:** a player who isn't in his club's official squad for a match counts as out.
  He kept his usual start chance, so the advice in the last hour could still have him.
- **UCL:** official line-ups of a matchday's second and third day could arrive an hour
  late. Updates now run every 15 minutes from 80 minutes before each day's first kickoff.
- **NFL:** Home checks the lineup you set against the best one. It compared the best lineup
  with itself, so it never found a mistake.
- **NFL:** every page shows the same win chance. The Optimizer left out the live score. Once
  a game begins, its players stay where they are in the advised lineup.
- **NBA:** moves made in the evening show with the next sync. ESPN keeps a roster
  for each day, and a move made after a player's game has begun counts from the
  next one. The app read today's only, so players already taken were still
  suggested and a new IR player didn't show. It now goes by tomorrow's roster,
  and by today's for tonight's lineup. Once your last game of the day has begun,
  the page shows the next day's lineup.
- A page left open while a new version went live could miss buttons. It now looks
  for one when it opens and when you come back to it, and reloads by itself, or
  asks you to tap if you were in the middle of something.
- **FPL:** start chances of doubtful players. FPL's 75% was taken as 75% of a
  player's usual chance to start; over two seasons such regulars started about
  half the time, so it now counts as 55%, 50% as 28% and 25% as 10%.
- **FPL:** once the claims have run, the app still knows when the lineup locks.
  Until then the waiver plan, Home and the phone message show the free agents
  worth adding, without the players dropped that day: nobody can add those yet.
- **UCL:** free transfers follow the 2026/27 rules at every stage, and a squad
  last saved before its deadline no longer counts as the one that played. When
  a squad was missed the number is marked as an estimate, and you can correct it.
- **UCL:** start chances. This season's minutes were read as last season's, so
  someone who had started all six matches counted as 60%; injured and suspended
  players kept half their chance; and some regulars were taken for a namesake
  at another club.
- **UCL:** every way of scoring counts, with each player's own numbers: his chances
  in the league, and his goals, assists, ball recoveries and saves in this season's
  Champions League, mixed with what's usual at his position and price. Before,
  every defender got the same for attacking, and every player his position's
  average for recoveries. On matchdays 2 to 6 the 25 best players it named scored
  5.2 points on average, not 4.9.
- **UCL:** a keeper who has saved a penalty is no longer marked as his club's
  penalty taker.
- **UCL:** the pages agree on the captain. "Keep" names the captain you have,
  where it could show someone else, and Home, the overview and the checklist
  follow the same call. The tip to bench late-day players leaves your captain
  out and waits until two days before the deadline. Projected totals are for a
  legal eleven.
- **UCL:** transfers are chosen together, so a cheaper player can make room for
  a better one somewhere else.
- **UCL:** chip advice covers only the chips you still have. The Wildcard is
  valued for the matchdays its squad would really last, within your real
  budget, against the team your free transfers get you anyway. It no longer
  shares a matchday with Limitless.
- **UCL:** the Rivals page follows each rival's own team. Every rival had been
  saved with your squad, captain and points, because UEFA answers that request
  with the signed-in manager's team. They are now asked for the way UEFA's site
  does, and the squads saved before are ignored. UEFA shows nobody's new team
  until a matchday's deadline, so until then the page works from the teams your
  rivals played last.
- **FPL:** while a gameweek is being played, a player whose match is still to
  come no longer counts as left out of it. That cut a regular's start chance
  from 94% to 77%, and his projections by 15%, until his club played. The live
  panel stops listing players as still to play once their match has ended, and
  shows the likely automatic substitutions from then.
- **FPL:** Team watch names each club's penalty, free-kick and corner takers.
  They read "unknown" for all 20 clubs, because FPL's draft feed leaves them
  empty; they now come from its main feed.
- **FPL:** the booking warnings follow the Premier League's cut-offs: 5
  bookings count up to a club's 19th match, 10 up to its 32nd, 15 all season.
  Every fifth booking used to count.
- **FPL:** the projected final table counts the best eleven each squad can
  field. It added up all 15 players, so a deep bench looked like points.
- **NBA:** projected scores and win chances come true. Healthy players miss
  about one game in ten, which the app left out, and a side given 85% won 78%
  of the time.
- **NFL:** the trade lab judges a trade by what it adds to your best lineup, and to the
  rival's. It used to add up the players, bench or not. After the league's trade deadline
  it says so, and it stops suggesting trades then and in the playoffs.
- **NBA:** trade ideas judge the other manager's side by this season's
  averages. They went by ESPN's preseason projections, so they kept offering
  players who had fallen far below them.
- **UCL:** in the knockout rounds the advice follows their rules: a budget of
  €105m, and four players or more from one club.
- **NFL:** floors and ceilings come from real results. About half of all weeks fell outside
  them; now eight in ten land inside. The lineup's total has a range of its own, because
  not every player has his worst week at once.
- **NBA:** the tip for tonight's lineup names one player to bench for each one
  to start, and nobody when a slot is open.
- **Phone:** tables fit the screen, so the columns that decide something
  (expected points, gain, who to drop) are no longer off to the right. Buttons
  are easier to tap, and the page doesn't zoom in when you pick a field.
- A page that crashes no longer takes the menu with it.

### Changed
- **UCL:** the start chances of the English clubs' players go by who starts in the
  Premier League now, which the FPL part already knows. The other clubs' league
  minutes are still those of 1 November.
- **UCL:** the recommended eleven and captain favour players of a matchday's
  earlier days where it's close. If they do badly, someone who plays later can
  still come on or take the armband.
- **FPL:** every way of scoring now counts in the app's own projection, with each
  player's own record: a keeper's saves and penalties, yellow and red cards, own
  goals and missed penalties were missing or the same for everyone. Bonus points,
  goals conceded and defensive contributions follow what really happens more
  closely ([how it works](docs/fpl-projections.md)).
- **FPL:** no login. The overview recommends an XI for the next gameweek, and
  shows the one you really fielded once it's public. It no longer compares the
  recommendation with an earlier gameweek's lineup.
- **FPL:** every projection mixes the learned model, the app's own model and
  the player's points so far, and the learned model looks six gameweeks ahead.
  In a test on gameweeks 7 to 14 the first waiver claim brought 2.4 points a
  gameweek instead of 1.1.
- **FPL:** waivers are ranked by what a claim adds to your best eleven next
  gameweek, on the Optimizer, on Home and in the phone message. They went by six
  gameweeks. A fit top-20 draft pick can now be the one to drop, when the
  newcomer has scored more points a game.
- **UCL:** a player's points come from his price, his position and the
  opponent. His own few matches say little that his price doesn't. Clean sheets
  follow this season's goals.
- You stay signed in for 30 days after your last visit, not after signing in.
- Vercel builds only `main`. Preview links on pull requests are gone.
- **NFL:** projections count in your league's own scoring. They came in ESPN's standard
  PPR, which gets a defence about a point a week wrong for your league. Leagues with
  RB/WR, WR/TE or superflex slots get those filled too.
- **NFL:** projections are ESPN's alone. FantasyPros' expert ranks are gone from
  them and from the draft board, which shows ESPN's own draft rank instead: in
  this season's weeks they changed the average miss by 0.05 points a player.
- Vercel's hourly sync covers the NFL too, saves how much processor time each
  league took, and tells your phone which league keeps failing.
- GitHub tries to sync three times an hour, because it drops some scheduled runs.
  The home machine also syncs FPL, NFL or NBA when its data is more than two
  hours old.
- **FPL:** the waiver plan also names a swap that adds little next gameweek and a
  lot over six. "Weak starters", a second list with other numbers for the same
  swaps, is gone.
- Team watch opens one club at a time. On a phone it was up to 43 screens long.
- **NFL:** the draft board's tab shows from mid-July to mid-September. The league's
  setup is on the overview all year.
- Settings keeps the model's parameters under "Advanced".

### Removed
- **FPL:** effective ownership. In a draft only one manager can own a player, so
  everyone showed the same percentage.
- **UCL:** two expected-goals columns that were always 0, the match ratings and
  the list of players without data. The last two came from Sofascore, which has
  refused the app since October; its reader is gone too.
- Two empty tables and five empty columns that nothing used any more.

## [2.1.5] — 2026-10-15

### Fixed
- **UCL:** team sheets come from UEFA's match centre, under UEFA Fantasy's own
  ids, and recent form from Understat; Sofascore, which refuses the app, is
  opt-in. The live advice follows UEFA's rule that any change made in play
  switches its automatic subs off, and once UEFA has scored a matchday its own
  result is shown, for you and every rival (MD2 is 83, with a Player of the
  Match bonus the live feed missed). Once a matchday kicks off, transfers and
  chips plan the next one. The league table shows the last matchday's settled
  standings.
- **FPL:** a starter still to play in the live gameweek counts at that
  gameweek's projection, not the next one's.
- **NFL:** weekly projections are this season's; they were last season's
  (Brock Purdy 14.2 instead of 21.4). The rest of the season sums ESPN's weekly
  projections, expert ranks are priced within each position, and once games
  are on the win chance counts the points already scored.
- **NBA:** matchups start on their real dates: matchup 1 is Oct 20–25 with six
  pickups, not thirteen days and thirteen, and the All-Star matchup covers two
  weeks. Tonight's lineup advice works around players whose games have tipped
  off.

## [2.1.4] — 2026-10-15

### Fixed
- **UCL:** a finished matchday keeps its real score until the next one kicks
  off. Once the next matchday became current, the result still on screen was
  re-scored with the new squad (an 80 read as 43) on the overview, the home
  card and the mini-league table; it now reads as final. The league page counts
  only matchdays that have kicked off, and the overview's squad faces the
  current matchday's opponents.
- **FPL:** the live gameweek is scored with the lineup fielded for it and ends
  when FPL marks it finished. In a classic-scoring league it read "live" until
  the next gameweek, and once scored the previous week's XI. Reads an expired
  login made FPL refuse are retried without it.
- **NBA:** tonight's games aren't counted twice in the matchup projection once
  they tip off.

### Added
- A public, read-only [live demo](https://fantasy-dashboard-demo.vercel.app)
  of the anonymised dataset. It runs from its own database and database role.
- An [MIT license](LICENSE) for the code.

## [2.1.3] — 2026-10-11

### Fixed
- **NBA:** the pickup limit is per matchup, scaled by the matchup's NBA game
  days when the league counts it per day — seven in an ordinary week, thirteen
  in the opening one, four around the All-Star break — instead of "one a day".
  The overview shows what's left; streams aren't suggested once it's used up.

## [2.1.2] — 2026-10-11

### Fixed
- **UCL:** the mini-league table and rival tracking work. Matchday points were
  read from field names UEFA doesn't send (every rival scored 0); the table is
  now requested the way UEFA's own site asks for it, paged, and re-resolved
  from the league code if the stored id is refused. The other half of the
  outage was a saved UEFA session that could read the squad but not leagues —
  a fresh login fixed it.
- **FPL:** the best XI can field two midfielders (5-2-3), as FPL Draft allows.

### Added
- A home-page alert when the UEFA login has expired.
- Conventions: commit subjects checked in CI, a pull-request template,
  [CONTRIBUTING.md](CONTRIBUTING.md), this changelog with tagged releases, and
  Dependabot for the pinned GitHub Actions.

## [2.1.1] — 2026-10-11

### Fixed
- **FPL:** the live gameweek panel fills again (the request ran on a closed
  HTTP client).

### Removed
- The Next.js app (`web/`), its drizzle migrations (`db/`) and the league
  state left in `settings` after its copy to real tables (migration 0004).

## [2.1.0] — 2026-10-11

### Added
- **NBA:** ESPN fantasy basketball (head-to-head points) — the best legal
  lineup for every day of the matchup, win probability, streaming add/drops
  that count only the games a pickup would start, games per matchup and light
  days, playoff odds, rival rosters and a trade lab.

## [2.0.0] — 2026-10-11

The rebuild: one repository, Python owns the numbers.

### Added
- A FastAPI backend serving every page, with SQLAlchemy models and Alembic
  migrations (the original schema stamped as the baseline).
- A React + TypeScript + Vite single-page app on a client generated from the
  API's OpenAPI schema.
- A learned FPL points model (gradient-boosted trees), walk-forward
  backtested over four seasons and graded live every gameweek.
- A deterministic demo dataset, Docker images, CI on every push and a home
  runner on systemd timers.

### Changed
- The decision logic moved from the browser to Python, checked against the
  original TypeScript with parity goldens.
- Hosting moved to Vercel's free tier (an earlier Cloud Run setup needed a
  billing account).

## [1.0.0] — 2026-10-10

The original Next.js app over Postgres, fed by a Python ingest job.

### Added
- **UCL Fantasy:** projections from minutes, team strength and form, an
  integer-programming optimizer, chips and captaincy, the mini-league, live
  matchdays and model calibration.
- **FPL Draft:** player board, rotation planner, waivers, trade lab, rival
  rosters and simulated standings.
- **NFL (ESPN):** a draft-night board, then the in-season league — lineups,
  streaming, trades and playoff odds.
- A cross-league home page with deadline checklists and alerts.

[Unreleased]: https://github.com/lfrocharod/fantasy-dashboard/compare/v2.1.5...HEAD
[2.1.5]: https://github.com/lfrocharod/fantasy-dashboard/compare/v2.1.4...v2.1.5
[2.1.4]: https://github.com/lfrocharod/fantasy-dashboard/compare/v2.1.3...v2.1.4
[2.1.3]: https://github.com/lfrocharod/fantasy-dashboard/compare/v2.1.2...v2.1.3
[2.1.2]: https://github.com/lfrocharod/fantasy-dashboard/compare/v2.1.1...v2.1.2
[2.1.1]: https://github.com/lfrocharod/fantasy-dashboard/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/lfrocharod/fantasy-dashboard/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/lfrocharod/fantasy-dashboard/compare/v1.0.0...v2.0.0
[1.0.0]: https://github.com/lfrocharod/fantasy-dashboard/releases/tag/v1.0.0
