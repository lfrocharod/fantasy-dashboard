# Vercel sync: FPL and NBA from the website's own host

Vercel's scheduler can sync FPL and NBA every hour, 05:05–22:20 Mexico City
(on the free plan a run starts within 15 minutes of its time). GitHub drops many
scheduled runs, and its terms reserve Actions for developing and testing software,
so this is meant to replace [the cloud sync](cloud-sync.md). **It does nothing
until you switch it on.** The NFL stays out: its sync reads FantasyPros' web
pages, and Vercel's rules exclude scrapers.

It runs in a service of its own (`sync` in `vercel.json`) without a web address:
only Vercel's scheduler can start it. A league synced less than half an hour ago, by
any machine, is left alone. A lock per league in the database keeps two syncs from
overlapping.

## Switching it on

In Vercel, the dashboard's project (not the demo's) → **Settings → Environment
Variables**, for **Production** only:

1. `VERCEL_SYNC` with the value `1`.
2. `HEALTHCHECK_URL` with the ping URL of your healthchecks.io check, marked
   sensitive. Then the check hears from every run that finds FPL and NBA both
   less than 2 hours old, whoever synced them. Its schedule: `0 5-21 * * *`,
   `America/Mexico_City`, grace time 2 hours.
3. Optional, for the daily phone message: `NTFY_TOPIC`, marked sensitive.

They count from the next production deployment: **Deployments** → the newest one →
**Redeploy**. The site's database access is already there.

**Observability → Schedules** lists the runs; **Run** there starts one at once.

## Switching it off

At once: disable `fpl-nba` on the same **Schedules** page. It stays disabled
through later deployments. For good: delete `VERCEL_SYNC` and redeploy.

## Replacing the GitHub sync

1. Switch this on and let both run for a few days, at least until the NFL
   championship is over: GitHub also syncs the NFL.
2. If the runs work, delete the `CLOUD_SYNC` variable on GitHub. That also stops
   `fpl-model.yml`; the home machine still trains that model weekly and predicts
   with it whenever it's on.
3. A week later, delete GitHub's `cloud-sync` environment, which deletes its
   secrets, and the database login (the end of `infra/database/sync-role.sql`).

The home machine goes on filling in, the NFL included, when data is over 2 hours
old. Next season the NFL sync needs another source for its expert ranks before it
can move here.

## What it uses

The free plan includes 4 hours of processor time and 360 GB-hours of memory a
month, for the site and the demo together, and Vercel can pause an account that
goes over. Measured on 2026-12-28 on a laptop, with the writes left out: 3 seconds
of processor time and 160 MB for both leagues, in 14 seconds.

| Every | Processor time a month | With twice the time a run, for Vercel | Memory (2 GB, 30 s a run) |
|---|---|---|---|
| hour (18 a day) | 0.5 h | 0.9 h | 9 GB-h |
| 2 hours (9) | 0.2 h | 0.5 h | 5 GB-h |
| 3 hours (6) | 0.2 h | 0.3 h | 3 GB-h |

The site itself is estimated at about half an hour a month. Check **Usage** after
the first day. If a month would pass 2 hours, change the schedule in `vercel.json`
to `5 5-22/2 * * *` and healthchecks.io's grace time to 3 hours, or stop it.

## Fair use

Vercel counts "functions that query DBs or APIs" as fair use and "scrapers" as
never fair use. These two syncs read the JSON services behind FPL's and ESPN's own
apps, a few requests an hour for one person's leagues, and no web pages. That is
this project's reading, not a ruling by Vercel.
