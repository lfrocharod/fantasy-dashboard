# Operations

Where everything runs, how data stays fresh with nobody touching it, and the
few things that do need a human.

## Moving parts

| Piece | Runs on | What it does |
|---|---|---|
| **App** — the React SPA + the FastAPI API | Vercel (Hobby plan), one project with two services | The SPA is static files on Vercel's CDN; `/api/*` runs FastAPI as a Python function in `cle1` (Cleveland), next to the database. Reads the database; the only writes are your settings and the draft board. |
| **Database** | Neon Postgres (AWS us-east-2) | Everything. Schema owned by Alembic (`backend/src/fantasy/migrations`). |
| **Syncs** | [Vercel's scheduler](vercel-sync.md), for every league; systemd user timers on a home machine can fill in | Pull every league's data, rebuild projections, write the database. |
| **CI** | GitHub Actions, every push | Lint, types, tests (Postgres 18), the generated API client check, both Docker images and an API smoke test. |
| **Deploys** | Vercel's Git integration | Only `main` is built (`git.deploymentEnabled` in `vercel.json`): the Hobby plan allows 100 deployments a day, and a push used two, one for the app and one for the demo. The build runs `fantasy db upgrade` before the new version takes traffic. |

## The schedule (nothing to run by hand)

| Timer | When (local) | Runs |
|---|---|---|
| `fantasy-sync-fast` | every 30 min, 06:00–23:30 | `fantasy sync all --mode fast` — feeds, prices, lineups, projections, the optimizer; FPL live gameweek and ESPN scores |
| `fantasy-sync-full` | daily 05:40 | `fantasy sync all --mode full` — the same plus the recent-form / xG scrape and model calibration |
| `fantasy-sync-live` | every 5 min, 09:00–18:55 | `fantasy sync ucl --mode live --if-live` — live matchday refresh; exits at once unless a Champions League match is in play |
| `fantasy-ml-train` | Mondays 04:30 | `fantasy ml train` — refits the learned FPL model |

The runner works from its own clone (`~/.local/share/fantasy-dashboard/runner`)
and resets it to `main` before every fast/full run — merging to `main` ships
both the app (via Vercel) and the pipelines (via the runner). A `flock`
keeps runs from overlapping; a live tick that finds a long run going just skips.

```bash
systemctl --user list-timers 'fantasy-*'          # what runs next
journalctl --user -u 'fantasy-sync@*' -f          # follow the logs
systemctl --user start fantasy-sync@fast          # run one now
```

**Retries**: a run first waits up to 10 minutes for the database to be reachable,
because a laptop that has just woken is often not online yet. A league that fails
gets one more try a minute later.

**Failures** push a phone notification when `NTFY_TOPIC` is set in
`~/.config/fantasy-dashboard/env` (subscribe to the topic in the ntfy app). The
home page also flags any league whose data is going stale.

**One message a day** goes to the same topic, and only when there is something to
do: FPL waivers, free agents or a deadline coming up, an NFL or NBA lineup to
fix, an NBA pickup, the Champions League deadline. The first sync after 8:00 that finds
something sends it for every league, on whichever machine. After that only an NFL
or NBA starter ruled out later is told.
`DAILY_MESSAGE=0` in the env file stops it at home; a repository variable of that
name stops it on GitHub, and an environment variable on Vercel.

**What the logs say.** No sync prints a league's name or id. On a GitHub
runner, whose logs are public here, errors show only their type and where they
happened; at home the journal has the full text (`core/joblog.py`).

**Asleep or offline?** Missed fast/full runs catch up as soon as the machine
wakes (`Persistent=true`); live ticks during the outage are simply lost. For
match nights, keep the machine awake — or install the runner on anything
always-on (a Raspberry Pi works: `infra/home/install.sh` is all it needs).

## Between seasons

`backend/src/fantasy/season.py` decides where each league's season stands, for
every sync, message and page. It ends when the stored data says so, never by the
calendar alone:

| League | Over when |
|---|---|
| NFL, NBA | every matchup of the last playoff round has a result, a tie included, and none is missing |
| FPL | FPL calls gameweek 38 finished |
| Champions League | matchday 17 (the final) is finished |

A round that isn't stored yet, a postponed match and an undecided one all keep the
season going, and so does a source that answers with an error or with nothing. Once
a season is over it stays over: in summer the sources empty themselves for the new
one, and that wakes nothing. Only in the first week can an undecided last round take
the end back. After the end comes a week with one update a day, then none. While
a league rests, once a week one request from Vercel asks whether the next season
is open. If so, the phone gets one message and **Settings** shows a button to start
it. Starting moves last season's rows to `documents`, under
`archive.<league>.<year>.<table>`, and empties the league.

**Settings → Updates by league** pauses a league at once, or resumes one the app
paused wrongly. After you resume, the app doesn't look for the end again for a week.
`fantasy sync <league>` still syncs a resting league by hand.

## Cloud sync (optional): FPL, NFL and NBA without the home machine

`.github/workflows/cloud-sync.yml` can refresh FPL, NFL and NBA about every hour
from GitHub's runners, for free. The home machine then syncs those three only when
their data is more than 2 hours old. It's off until you switch it on: see
[cloud-sync.md](cloud-sync.md).

## The advice log

`advice_log` keeps what each league's page advised beside what you did, so the
advice can be judged on real points: the lineup, FPL's claims and free agents, and
Champions League transfers. `fantasy sync all` writes it after each league
(`src/fantasy/advice.py`). A lineup is final once the round begins, a claim or a
transfer once your squad changes. A round is settled when its points are in; FPL's
automatic substitutions count for both lineups. If it can't be saved, the log says
`advice not saved` and the sync carries on.

The NBA's rounds are nights. ESPN's player pool only has season totals, so a night
is what they grew by between the last sync before its first game and the first one
after its last (`src/fantasy/leagues/nba/nights.py`, document `nba.nights`). If no
sync ran between two nights, a player who played in both has no points for either,
and those rows wait for good. NFL weeks aren't settled yet.

Home links to the page that shows it, `/advice`. FPL gameweeks and Champions
League matchdays from before the log began are worked out from the predictions
saved in time (`src/fantasy/advice_past.py`) and marked with a star: the app had
no such page then, so nobody saw that advice.

To undo it, revert the change; the unused table can stay. To remove it too, after
the revert is live: `drop table advice_log` and `update alembic_version set
version_num = '0004_drop_legacy_settings'`, which is all the migration's
downgrade does.

## What does need a human

* **Your Champions League transfers.** UEFA shows a squad only to its owner's login,
  which the app doesn't use. Tell it what you changed on the Optimizer page, line-up
  and chips included; it counts the bank and the free transfers, and you can correct
  both there. Without that the advice is for the squad it last knew.
* **Expired logins.** The ESPN `espn_s2` /
  `SWID` cookies (NFL → Setup; basketball uses the same ones
  unless it has its own) expire every few weeks. The home page flags a
  league that stops updating. Re-paste in the app — the next sync uses it. The
  Champions League and FPL need no login.
* **Draft night.** `fantasy draft-board --sport nfl --sync --loop 15` follows
  live ESPN picks every 15 seconds for the evening.
* **A new season for the ML model.** Add the finished season to
  `SEASONS` in `backend/src/fantasy/ml/history.py`, re-run the backtest
  (`fantasy ml backtest`) and commit the updated report.

## How a deploy works

`vercel.json` declares two services in one Vercel project:

* **web** — `frontend/`, built by Vite, served from the CDN. Unknown paths fall
  back to `index.html` so client-side routes load; hashed assets are cached for
  a year.
* **api** — `backend/`, FastAPI as one Python function (`backend/asgi.py`).
  Vercel installs the base dependencies from `uv.lock` (no extras, no dev
  tools: ~155 MB of a 500 MB limit). Its build step runs
  `fantasy db upgrade` on production builds only — previews never migrate the
  shared database. The existing database is recognised and stamped on the
  first run, then upgraded.

`/api/*` goes to the API, everything else to the SPA, on one origin (no CORS;
the session cookie just works). Migrations must stay backward compatible with
the version still serving while a build runs (add, backfill, and only drop in a
later release).

## Setting it up from scratch

1. **Database.** A Neon Postgres database (the free plan is plenty). Note its
   connection string.
2. **App.** Import the repository into Vercel. Settings → Build and
   Deployment: *Framework Preset* → **Services**, *Root Directory* → empty.
   Environment variables: `DATABASE_URL`, `SESSION_SECRET` (any long random
   string), `APP_PASSWORD_HASH` (a bcrypt hash of your password) and
   `WEB_CRYPTO_KEY` (32 random bytes, base64). Deploy: the build creates the
   schema.
3. **Syncs.** Put `DATABASE_URL` and `WEB_CRYPTO_KEY` in a file and run
   ```bash
   infra/home/install.sh --from-env that-file
   ```
   It clones the runner, writes `~/.config/fantasy-dashboard/env` (mode 600),
   migrates, installs and starts the timers, and trains the FPL model once.
   Add `NTFY_TOPIC=…` to that env file for phone alerts.
4. **Leagues.** Sign in and set up each one: your Champions League squad on its
   Optimizer page, the
   FPL Draft league and entry on the FPL overview, the ESPN league and cookies
   in NFL → Setup, and basketball in NBA → Setup (paste your
   ESPN team page URL; it reuses the NFL cookies). The next sync pulls them.

## Public demo

<https://fantasy-dashboard-demo.vercel.app> is a second Vercel project built
from the same repository and commits. It serves the anonymised demo dataset
with `DEMO_MODE=1`: no sign-in, and every endpoint that writes answers 403.

* **Database.** The demo has its own database, `fantasy_demo`, on the same Neon
  server. It belongs to its own login role, so the public deployment holds no
  credential that can reach production:
  ```sql
  create role fantasy_demo login password '…';
  grant fantasy_demo to current_user;  -- needed to create a database it owns
  create database fantasy_demo owner fantasy_demo;
  ```
  With that role's connection string, migrate it and load the dataset:
  `uv run fantasy db upgrade && uv run fantasy demo seed`. The seed wipes
  league data first, and the role keeps it away from the real database.
* **Vercel.** Import the repository a second time: *Framework Preset* →
  **Services**, *Root Directory* → empty. Set two variables, `DATABASE_URL`
  (the demo role's) and `DEMO_MODE=1`.
* **Upkeep.** Production builds of the demo migrate its database, as they do
  the real one. Re-run `fantasy demo seed` when what the demo shows changes.
  `fantasy demo record` refreshes the recorded public data first.

## Secrets

| Secret | Lives in | Rotate |
|---|---|---|
| `DATABASE_URL`, `SESSION_SECRET`, `APP_PASSWORD_HASH`, `WEB_CRYPTO_KEY` | Vercel environment variables (app) and `~/.config/fantasy-dashboard/env` (runner: the first and last) | change them in Vercel → Settings → Environment Variables and redeploy; edit the runner's file |
| League cookies / tokens | the database, AES-GCM encrypted with `WEB_CRYPTO_KEY` | re-paste in the app |
| The demo's `DATABASE_URL` (role `fantasy_demo`) | the demo project's Vercel variables and `~/.config/fantasy-dashboard/demo.env` | `alter role fantasy_demo password '…'`, then update both |

Nothing secret lives in GitHub — CI needs none, and Vercel deploys through its
own GitHub app.

## Cost

Nothing, and no card on file anywhere: Vercel's Hobby plan (free, for
non-commercial use) serves the app and the demo, Neon's free plan holds both
databases, GitHub Actions is free for a public repository, and the syncs run
at home. A personal dashboard stays far inside every free allowance.
