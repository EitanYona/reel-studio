-- Claude subscription usage the CLI reported with a call: window -> {used (0-1), resets_at (epoch)}
alter table costs add column if not exists plan jsonb;
