-- reel-studio: initial schema. Postgres 14+.

create table if not exists channels (
  slug        text primary key,
  enabled     boolean not null default false,
  updated_at  timestamptz not null default now()
);

create table if not exists stories (
  id          bigserial primary key,
  channel     text not null references channels(slug),
  topic       text not null,
  status      text not null default 'active',   -- active | done | parked | failed
  stage       text,                              -- last computed next stage, for status display
  note        text,                              -- why parked/failed
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
create index if not exists stories_active on stories (channel) where status = 'active';

-- One row per (story, kind): the latest output of a stage. Files live in storage under key_prefix.
create table if not exists artifacts (
  id          bigserial primary key,
  story_id    bigint not null references stories(id) on delete cascade,
  kind        text not null,                     -- script | review | voice | video
  key_prefix  text not null,                     -- storage prefix, e.g. stories/12/script/3/
  files       jsonb not null default '[]',       -- file names under key_prefix
  meta        jsonb not null default '{}',
  version     int not null default 1,            -- bumps every time the stage runs again
  created_at  timestamptz not null default now(),
  unique (story_id, kind)
);

create table if not exists jobs (
  id            bigserial primary key,
  story_id      bigint not null references stories(id) on delete cascade,
  stage         text not null,
  role          text not null,                   -- llm | tts | render
  status        text not null default 'queued',  -- queued | running | done | failed
  attempts      int not null default 0,
  max_attempts  int not null default 3,
  run_after     timestamptz not null default now(),
  locked_by     text,
  locked_at     timestamptz,
  last_error    text,
  created_at    timestamptz not null default now(),
  finished_at   timestamptz
);
-- at most one open job per story stage: enqueueing twice is a no-op
create unique index if not exists jobs_one_open on jobs (story_id, stage) where status in ('queued', 'running');
create index if not exists jobs_claim on jobs (role, run_after) where status = 'queued';

create table if not exists costs (
  id             bigserial primary key,
  job_id         bigint references jobs(id) on delete set null,
  story_id       bigint references stories(id) on delete cascade,
  provider       text not null,
  model          text,
  input_tokens   int not null default 0,
  output_tokens  int not null default 0,
  usd            numeric(10, 4) not null default 0,
  created_at     timestamptz not null default now()
);
