-- Analytics (studio/analytics.py): one reading a day per connected account and per live post,
-- read from the accounts reel-studio posts to itself. Numbers the platform did not give stay null;
-- raw keeps the platform's answer and raw.missing names what an account's access can't read yet.

create table if not exists account_stats (
  account_id  bigint not null references accounts(id) on delete cascade,
  day         date not null,
  followers   bigint,
  views       bigint,                -- lifetime views of the whole account, where the platform has it
  videos      bigint,
  raw         jsonb not null default '{}',
  taken       timestamptz not null default now(),
  primary key (account_id, day)
);

create table if not exists target_stats (
  target_id   bigint not null references post_targets(id) on delete cascade,
  day         date not null,
  views       bigint,
  likes       bigint,
  comments    bigint,
  shares      bigint,
  saves       bigint,
  reach       bigint,
  raw         jsonb not null default '{}',
  taken       timestamptz not null default now(),
  primary key (target_id, day)
);
create index if not exists target_stats_day on target_stats (day);

create table if not exists analytics_runs (
  id          bigserial primary key,
  started_at  timestamptz not null default now(),
  finished_at timestamptz,
  result      jsonb not null default '{}'
);
