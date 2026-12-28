# Cloud sync: the Champions League with the home machine off

`.github/workflows/cloud-sync-ucl.yml` keeps the Champions League updated from
GitHub's runners when the home machine is off: every hour at 47 minutes past,
05:47–22:47 Mexico City, and every five minutes while a match is on, with the
matchday alerts on your phone. It costs nothing. **It does nothing until you
finish the steps below**, and has its own switch: `CLOUD_SYNC` (FPL, NFL and
NBA, [cloud-sync.md](cloud-sync.md)) doesn't turn it on.

## Before you decide

**UEFA's website terms (section 6.2) ban collecting content with scripts.** That
goes for this job, and for the home machine's syncs too. UEFA could block it, or
act on the account. Nothing here gets around that: switching it on is your
decision.

What the job does to stay modest:

* It asks for the same public feeds as the home machine, no more often, under
  this app's own name.
* The first time UEFA refuses or doesn't answer, it stops. You get one alert,
  and it asks nothing more until you resume it.
* It has no UEFA login and can't read the one stored for the home machine.

**What it can't do without that login:** see a transfer or captain change you
make while the home machine is off, or refresh your mini-league's official
table. It works with the squad and rivals the home machine last saved, so turn
the laptop on once after your last change before a matchday. It also skips the
daily recent-form scrape.

## Who syncs when

Nothing to hand over by hand; the two take turns by themselves.

* **Laptop on.** It syncs as always. GitHub's hourly run sees a home sync in the
  last 50 minutes and does nothing; on a match night it watches, and does
  nothing while home's five-minute refresh is running.
* **Laptop goes off.** The next hourly run takes over: usually within an hour or
  two, since GitHub can start late. If a match-night job is already watching, it
  takes over within about ten minutes.
* **Laptop comes back.** It syncs on its normal timer, and GitHub stands down.
* **Never both at once.** Each sync first takes a turn in the database, which
  only one can hold. A turn runs out by itself if a machine dies, and a laptop
  that slept through the end of its turn can't write when it wakes.

An hourly run up to 2 h 15 min before a kickoff hands over to the match-night
job, which ends by itself about 2 h 30 min after the last kickoff.

## Switching it on

Do these in order. No command prints a secret.

1. **A database login of its own.** Make a password with `openssl rand -hex 24`
   and keep it in your password manager. In the Neon console open your project →
   **SQL Editor**, pick the production database, paste
   [`infra/database/sync-role-ucl.sql`](../infra/database/sync-role-ucl.sql),
   replace `CHANGE_ME` with the password, and run it.
2. **A place for the secrets.** On GitHub: **Settings → Environments → New
   environment**, name it `cloud-sync-ucl`. Under **Deployment branches and
   tags** choose **Selected branches and tags** and add `main`.
3. **The two secrets**, from a terminal on the home machine:

   ```bash
   read -rsp 'Password from step 1: ' P; sed -nE "s#^DATABASE_URL=(postgres(ql)?://)[^@]*@#\1fantasy_sync_ucl:$P@#p" ~/.config/fantasy-dashboard/env | gh secret set DATABASE_URL --env cloud-sync-ucl --repo lfrocharod/fantasy-dashboard; unset P
   ```
   ```bash
   sed -n 's/^NTFY_TOPIC=//p' ~/.config/fantasy-dashboard/env | gh secret set NTFY_TOPIC --env cloud-sync-ucl --repo lfrocharod/fantasy-dashboard
   ```
4. **The switch.** **Settings → Secrets and variables → Actions → Variables →
   New repository variable**: `CLOUD_SYNC_UCL` with the value `1`.
5. **Try it once.** **Actions → cloud sync (Champions League) → Run workflow** on
   `main`. With the laptop on it ends green in about a minute, having said that
   the home machine is keeping the league up to date.

Change nothing on the home machine.

## When it says it stopped

"Champions League cloud sync stopped" on your phone means that UEFA refused or
didn't answer, or that a run failed for another reason. The Actions tab says
which. The home machine carries on either way.

After a refusal it stays stopped. To let it ask again: **Actions → cloud sync
(Champions League) → Run workflow**, tick **Start asking UEFA again after it
refused**. If it stops again, leave it off.

## Switching it off

Delete the `CLOUD_SYNC_UCL` variable, or set it to `0`. A job that is already
running finishes; cancel it on the Actions tab to stop it now. For good: also
delete the `cloud-sync-ucl` environment, which deletes its secrets, and run the
commands at the end of `sync-role-ucl.sql`.

## What to know

* **Late or missing runs.** GitHub delays scheduled runs when it's busy and can
  drop them. There's no missed-run alert for this one: hourly runs wait while a
  match-night job is on, which would set it off.
* **Logs are public.** They hold counts and public match facts. Your points,
  captain, transfer ideas and rivals are left out.
* **The risk.** Its database login can read your squad and mini-league, and
  change the Champions League data. It can't read any stored login. The ntfy
  topic lets whoever has it read and send your alerts.
