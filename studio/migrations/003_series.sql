-- M3: serial channels. Add-only.
-- A series is a story (episode 1) plus one story per later episode, all with series_id = episode 1's id.
alter table stories add column if not exists series_id bigint references stories(id) on delete cascade;
alter table stories add column if not exists episode int;
alter table stories add column if not exists meta jsonb not null default '{}';
create index if not exists stories_series on stories (series_id, episode) where series_id is not null;
