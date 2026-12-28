-- A database login for the cloud sync (.github/workflows/cloud-sync.yml) that
-- can do what the FPL, NFL and NBA syncs do and nothing else. Run it once in
-- Neon's SQL editor, as the database's owner, with a password of your own in
-- place of CHANGE_ME (docs/cloud-sync.md). Create it here, not on Neon's Roles
-- page: roles made there can do nearly everything.

begin;

create role fantasy_sync login password 'CHANGE_ME';
grant usage on schema public to fantasy_sync;

-- the tables those syncs write
grant select, insert, update, delete on
  leagues, league_entries, matchups, my_lineup, draft_players, draft_picks,
  documents, model_predictions
to fantasy_sync;
-- its rows are never deleted
grant select, insert, update on advice_log to fantasy_sync;
-- numbers the draft picks
grant usage on sequence draft_picks_id_seq to fantasy_sync;

-- Settings also hold the UEFA login. This login sees only the draft leagues'
-- rows; the app and the home machine own the table, so nothing changes for them.
grant select, insert, update on settings to fantasy_sync;
alter table settings enable row level security;
create policy sync_draft_settings on settings to fantasy_sync
  using (key like 'draft.%') with check (key like 'draft.%');

commit;

-- To remove it again (row level security stays on: it changes nothing for the
-- app and the home machine, and sync-role-ucl.sql's login relies on it):
--   drop policy sync_draft_settings on settings;
--   drop owned by fantasy_sync;
--   drop role fantasy_sync;
