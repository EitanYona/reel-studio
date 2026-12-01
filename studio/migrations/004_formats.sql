-- Onboarding: one channel can make several formats (shorts, long). Add-only.
-- NULL = a channel without `formats:` (every story made before this migration).
alter table stories add column if not exists format text;
create index if not exists stories_channel_format on stories (channel, format, created_at);
