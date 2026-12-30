# Vercel sync: every league from the website's own host

Vercel's scheduler can sync every league every hour, 05:05–23:20 Mexico City
(on the free plan a run starts within 15 minutes of its time). GitHub drops many
scheduled runs, and its terms reserve Actions for developing and testing software,
so this is meant to replace [the cloud sync](cloud-sync.md). **It does nothing
until you switch it on.** Vercel's rules exclude scrapers, so no league here may
read web pages: the NFL's numbers are ESPN's, plus nflverse's open data.

It runs in a service of its own (`sync` in `vercel.json`) without a web address:
only Vercel's scheduler can start it. A league synced less than half an hour ago, by
any machine, is left alone. A lock per league in the database keeps two syncs from
overlapping.

## Switching it on

In Vercel, the dashboard's project (not the demo's) → **Settings → Environment
Variables**, for **Production** only:

1. `VERCEL_SYNC` with the value `1`.
2. `HEALTHCHECK_URL` with the ping URL of your healthchecks.io check, marked
   sensitive. With a phone channel (3), the check hears from every run that could
   save its result, so it only reports that the runs themselves stopped. Without
   one, it hears only when no league failed and all are less than 2 hours old. Its schedule: `0 5-21 * * *`,
   `America/Mexico_City`, grace time 2 hours.
3. Optional, for the phone: `NTFY_TOPIC`, marked sensitive. It brings the daily
   message, one that names a league that missed two updates in a row (from 8:00),
   one when the FPL predictions are over two days old, and one when either works
   again.

4. Optional, to collect FPL team news: `TAVILY_API_KEY`, marked sensitive, from a
   free account at tavily.com with "Pay as you go" off. The first 17 or so runs
   look up one played gameweek each (20 searches); after that it's up to three
   looks per gameweek, about 270 of the 1,000 free searches a month. It stops at 800.
   Tavily's terms license it for "internal business purposes" and don't mention
   personal use. Sites whose terms rule out automated reading are left out.

They count from the next production deployment: **Deployments** → the newest one →
**Redeploy**. The site's database access is already there.

**Observability → Schedules** lists the runs; **Run** there starts one at once.

## What it uses

The free plan has 4 hours of processor time a month, website included. Every run
adds up what it took in the database, so there's no need to open Vercel:

```sql
select day.key as day, lg.key as league, lg.value as "syncs, seconds, processor seconds"
from documents, jsonb_each(payload) day, jsonb_each(day.value) lg
where documents.key = 'sync.times' order by 1, 2;
```

`run` is the whole run, starting up included, and also counts runs that found
nothing to do. It's the process's own count, which can differ from Vercel's. The
last 60 days are kept.

## Sync now

Home has a button next to each league that updates it at once, from the
website itself and only when you're signed in. It leaves a league alone that was
updated in the last 2 minutes or is being updated.

## The Champions League

It reads only what UEFA's fantasy site shows everyone: players and prices, fixtures,
live points and team sheets. No login, and the app says its own name. If UEFA refuses
one request, the sync stops asking until the next one.

How often depends on the day:

- a quiet day: once;
- from 24 hours before a deadline until the matchday's last match has ended: hourly;
- the last 90 minutes before a deadline, the last 80 before each match day's first
  kickoff, and while matches are on: every 15 minutes, by `ucl-check` and
  `ucl-check-final`. They look at 20, 35 and 50 past the hour,
  08:20 to 16:50 Mexico City time, Tuesday to Thursday and on Saturdays in May and
  June for the final. With nothing on they end at once, without asking UEFA.

The updates before a deadline read the first matches' team sheets, which come out
about 75 minutes ahead. If one of your starters isn't in them, the phone hears who to
put in, once, and again only if that changes. When all matches of a matchday start
together, it gets the whole plan instead: transfers, bench and captain. Between match
days it hears what to change, and again when the next team sheets are out.

Your squad is kept in the app, because UEFA shows it only to your own login. The
Optimizer page asks you once whether it's right. After that, make a transfer in
UEFA's app and confirm it there. The advice is worked out again at once. A transfer
counts for the matchday whose deadline hasn't passed yet.

## NBA evenings

`nba-check` and `nba-check-weekend` look between the hourly syncs, at 20, 35 and 50
past the hour: 15:20 to 21:50 Mexico City time from Monday to Friday, and from 10:20
at weekends. Every 15 minutes is the most the free plan allows, and a run can start
15 minutes late, so news reaches the phone within about half an hour of ESPN
having it.

A check is one request to ESPN, for today's rosters. Only when one of your starters is
newly out, and his game hasn't begun, does it sync the NBA and send the phone
message: who to start instead, and who to pick up. After your last player's game
has begun, it asks ESPN nothing. The phone hears of each player once a day.

**The Champions League question.** The first update after a deadline asks if you
made the suggested transfers, with the buttons Yes, No and Choose. Yes and No call
`POST /api/answer`, which needs no login: the button carries a random code, only
its hash is stored, and it works once, for that question, until the next deadline.
Without an answer nothing changes, and Home has the same question. Settings can
send a test. A message's buttons need the app's address: Vercel gives it, or the
app remembers the one the test was sent from.

It is the hourly sync's function: Vercel names the schedule in the
`ce-vssschedulename` header. That is about 750 short runs a month. On a laptop a
check took 0.7 seconds of processor time, starting up included, so 0.15 hours a
month, or 0.3 if Vercel needs twice as long. What it really takes is under
`nba check` in the query above.

ESPN's terms ban access by scripts. This asks ESPN more often than the hourly
sync alone, up to 21 more requests on a weekday and 36 on a weekend day.

## The FPL model

`fpl-model` runs once a day at about 21:35, early enough for a deadline at five the
next morning; the 22:05 sync uses its numbers. It predicts the six gameweeks
ahead with the learned model. pandas and scikit-learn are too big for the hourly
sync, so it's a service of its own with its own package list (`model/`). Vercel
installs what doesn't fit in the function when it starts.

It trains only if the database has no model for this season, or if it was made with
other package versions. The model is in `documents` as `fpl.model`, encrypted with
`WEB_CRYPTO_KEY`: loading one can run code, so only what the app itself wrote is
loaded. After changing a dependency in `backend/`, run `uv lock` in `model/` too.

Measured on a laptop on one processor: 13 seconds of processor time a day and
314 MB of memory. Training takes it to 47 seconds and 539 MB.

## Switching it off

At once: disable `fpl-nba` (every league is in it), `ucl-check`, `ucl-check-final`,
`nba-check`, `nba-check-weekend` and `fpl-model` on the same **Schedules** page. They stay disabled
through later deployments. For good: delete `VERCEL_SYNC` and redeploy.

## Replacing the GitHub sync

1. Switch this on and let both run for a few days.
2. If the runs work, delete the `CLOUD_SYNC` variable on GitHub. The learned FPL
   model stays on the home machine, which trains it weekly and predicts with it
   whenever it's on.
3. A week later, delete GitHub's `cloud-sync` environment, which deletes its
   secrets, and the database login (the end of `infra/database/sync-role.sql`).

A home machine that still runs the timers should have an empty `FANTASY_LEAGUES`. A
league listed there is synced at home every half hour, and this sync then always
finds it young and leaves it alone.

## What it uses

The free plan includes 4 hours of processor time and 360 GB-hours of memory a
month, for the site and the demo together, and Vercel can pause an account that
goes over. Measured on 2026-12-28 on a laptop, with the writes left out: 3 seconds
of processor time and 160 MB for both leagues, in 14 seconds.

| Every | Processor time a month | With twice the time a run, for Vercel | Memory (2 GB, 30 s a run) |
|---|---|---|---|
| hour (18 a day, 19 since) | 0.5 h | 0.9 h | 9 GB-h |
| 2 hours (9) | 0.2 h | 0.5 h | 5 GB-h |
| 3 hours (6) | 0.2 h | 0.3 h | 3 GB-h |

The site itself is estimated at about half an hour a month. Check **Usage** after
the first day. If a month would pass 2 hours, change the schedule in `vercel.json`
to `5 5-23/2 * * *` and healthchecks.io's grace time to 3 hours, or stop it.

## Fair use

Vercel counts "functions that query DBs or APIs" as fair use and "scrapers" as
never fair use. These two syncs read the JSON services behind FPL's and ESPN's own
apps, a few requests an hour for one person's leagues, and no web pages. That is
this project's reading, not a ruling by Vercel.
