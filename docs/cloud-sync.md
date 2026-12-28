# Cloud sync: FPL, NFL and NBA with the home machine off

`.github/workflows/cloud-sync.yml` syncs the three leagues from GitHub's
runners every hour at 17 minutes past, 05:17–22:17 Mexico City. It costs
nothing: Actions minutes are free for a public repository. **It does nothing
until you finish the steps below.**

Still at home: the Champions League (UEFA's fantasy API times out from cloud
addresses, checked 2026-10-15), its matchday alerts, and the learned FPL model,
which is trained there and keeps predicting there whenever the machine is on.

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
4. **The four secrets**, from a terminal on the home machine:

   ```bash
   read -rsp 'Password from step 1: ' P; sed -nE "s#^DATABASE_URL=(postgres(ql)?://)[^@]*@#\1fantasy_sync:$P@#p" ~/.config/fantasy-dashboard/env | gh secret set DATABASE_URL --env cloud-sync --repo lfrocharod/fantasy-dashboard; unset P
   ```
   ```bash
   sed -n 's/^WEB_CRYPTO_KEY=//p' ~/.config/fantasy-dashboard/env | gh secret set WEB_CRYPTO_KEY --env cloud-sync --repo lfrocharod/fantasy-dashboard
   ```
   ```bash
   sed -n 's/^NTFY_TOPIC=//p' ~/.config/fantasy-dashboard/env | gh secret set NTFY_TOPIC --env cloud-sync --repo lfrocharod/fantasy-dashboard
   ```
   ```bash
   gh secret set HEALTHCHECK_URL --env cloud-sync --repo lfrocharod/fantasy-dashboard
   ```

   The last one asks you to paste the ping URL. `NTFY_TOPIC` and
   `HEALTHCHECK_URL` are optional: without them those steps do nothing.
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
* **Logs are public.** Anyone can read this repository's workflow logs. The
  syncs print counts, not league names, ids or error text.
* **The risk.** The key and the database login together can read the ESPN and
  FPL logins stored for the draft leagues. Those secrets are only given to the
  sync step, only on `main`; a pull request can't reach them. The login can't
  read the UEFA session or change the tables' structure. If you suspect a leak:
  switch off, `alter role fantasy_sync password '…'`, and log out of ESPN
  everywhere.
* **A new table** the syncs write needs its own `grant` to `fantasy_sync`.
