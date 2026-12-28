-- A database login for the Champions League cloud sync
-- (.github/workflows/cloud-sync-ucl.yml) that can do what that sync does and
-- nothing else. It can't read the UEFA login or the ESPN and FPL ones, and
-- can't change your squad or the mini-league. Run it once in Neon's SQL
-- editor, as the database's owner, with a password of your own in place of
-- CHANGE_ME (docs/cloud-sync-ucl.md).

begin;

create role fantasy_sync_ucl login password 'CHANGE_ME';
grant usage on schema public to fantasy_sync_ucl;

-- what the home machine last saved: read only
grant select on
  my_squad, league_standings, player_stats, player_form, set_piece_roles
to fantasy_sync_ucl;

-- what the sync writes
grant select, insert, update on
  teams, players, fixtures, player_scores, live_snapshots, ingest_runs, leagues, advice_log
to fantasy_sync_ucl;
grant select, insert, update, delete on projections, documents to fantasy_sync_ucl;
grant usage on all sequences in schema public to fantasy_sync_ucl;

-- Settings also hold the logins: it reads the rows it needs, by name, and
-- writes fewer still.
grant select, insert, update on settings to fantasy_sync_ucl;
alter table settings enable row level security;
create policy sync_ucl_read on settings for select to fantasy_sync_ucl using (key in (
  'model.params', 'ucl.matchday_override', 'ucl.league_id', 'ucl.league_code', 'ucl.entry_id',
  'ucl.bank', 'ucl.free_transfers', 'ucl.min_start_prob',
  'ucl.subs_allowed', 'ucl.subs_carry', 'ucl.last_alert_hash',
  'ucl.sync_turn', 'ucl.synced_full', 'ucl.synced_live', 'ucl.cloud_paused'));
create policy sync_ucl_add on settings for insert to fantasy_sync_ucl with check (key in (
  'ucl.subs_allowed', 'ucl.subs_carry', 'ucl.last_alert_hash',
  'ucl.sync_turn', 'ucl.synced_full', 'ucl.synced_live', 'ucl.cloud_paused'));
create policy sync_ucl_change on settings for update to fantasy_sync_ucl using (key in (
  'ucl.subs_allowed', 'ucl.subs_carry', 'ucl.last_alert_hash',
  'ucl.sync_turn', 'ucl.synced_full', 'ucl.synced_live', 'ucl.cloud_paused'));

commit;

-- To remove it again (row level security stays on: it changes nothing for the
-- app and the home machine, and the other cloud sync's login relies on it):
--   drop policy sync_ucl_read on settings;
--   drop policy sync_ucl_add on settings;
--   drop policy sync_ucl_change on settings;
--   drop owned by fantasy_sync_ucl;
--   drop role fantasy_sync_ucl;
