# Cloud sync: FPL, NFL and NBA with the home machine off

`.github/workflows/cloud-sync.yml` syncs the three leagues from GitHub's
runners every hour at 17 minutes past, 05:17–22:17 Mexico City. It costs
nothing: Actions minutes are free for a public repository. **It does nothing
until you finish the steps below.**

Still at home: the Champions League (UEFA's fantasy API times out from cloud
addresses, checked 2026-10-15), its matchday alerts, and the learned FPL model,
which is trained there and keeps predicting there whenever the machine is on.
It predicts six gameweeks at a time, and the FPL sync here keeps using those
numbers while the machine is off.

## Switching it on

Do these in order. No command below prints a secret.

1. **A database login of its own.** Make a password with `openssl rand -hex 24`
   and keep it in your password manager. In the Neon console open your project →
   **SQL Editor**, pick the production database, paste
   [`infra/database/sync-role.sql`](../infra/database/sync-role.sql), replace
   `CHANGE_ME` with the password, and run it.
2. **A place for the secrets that only `main` can use.** On GitHub: the
   repository → **Settings → Environments → New environment**, name it
   `cloud-sync`. Under **Deployment branches and tags** choose **Selected
   branches and tags** and add `main`.
3. **The alerts for missed runs.** Create a free account at healthchecks.io and
   a check with the cron schedule `17 5-22 * * *`, time zone
   `America/Mexico_City`, grace time 90 minutes. Under **Integrations** add
   **ntfy** with your topic. The check's page shows its ping URL.
4. **The secrets.** On the home machine:

   ```bash
   ~/.local/share/fantasy-dashboard/runner/backend/.venv/bin/fantasy cloud-secrets
   ```

   It asks for the password from step 1 and the ping URL from step 3 (Enter to
   skip it). It signs in to the database with that password first, and only then
   saves `DATABASE_URL` (as the restricted login), `WEB_CRYPTO_KEY`,
   `NTFY_TOPIC` and, if you gave one, `HEALTHCHECK_URL`. If something is wrong it
   says what, and saves nothing. Run it again to change them.
5. **The switch.** **Settings → Secrets and variables → Actions → Variables →
   New repository variable**: `CLOUD_SYNC` with the value `1`.
6. **Try it once.** **Actions → cloud sync → Run workflow** on `main`. It takes
   about two minutes and should end green.
7. **Stop the home machine doing the same leagues.** Add this line to
   `~/.config/fantasy-dashboard/env`:

   ```
   FANTASY_LEAGUES=ucl
   ```

## Switching it off

1. Remove the `FANTASY_LEAGUES` line at home: it syncs every league again from
   its next run.
2. Delete the `CLOUD_SYNC` variable (or set it to `0`). Scheduled runs are then
   skipped.
3. For good: delete the `cloud-sync` environment, which deletes its secrets, pause
   the healthchecks.io check, and run the commands at the end of
   `sync-role.sql`.

## What to know

* **Late or missing runs.** GitHub delays scheduled runs when it's busy, can
  drop them, and disables schedules after 60 days without activity in the
  repository (re-enable it on the Actions tab). healthchecks.io notices all of
  these, because the check-in stops.
* **The learned FPL model** is trained and used here once a day too
  (`.github/workflows/fpl-model.yml`, 04:43 Mexico City), so its numbers stay
  fresh with the home machine off. It follows the same switch and needs no setup
  of its own.
* **Logs are public.** Anyone can read this repository's workflow logs. The
  syncs print counts, not league names, ids or error text.
* **The risk.** The key and the database login together can read the ESPN and
  FPL logins stored for the draft leagues. Those secrets are only given to the
  sync step, only on `main`; a pull request can't reach them. The login can't
  read the UEFA session or change the tables' structure. If you suspect a leak:
  switch off, `alter role fantasy_sync password '…'`, and log out of ESPN
  everywhere.
* **The daily phone message** for FPL and the NBA leaves from here, the one for
  the Champions League from the home machine ([operations.md](operations.md)). It
  uses the `NTFY_TOPIC` secret. Set the variable `DAILY_MESSAGE` to `0` to stop it.
* **A new table** the syncs write needs its own `grant` to `fantasy_sync`.
