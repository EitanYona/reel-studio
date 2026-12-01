-- Learning loop: post numbers, channel-level daily tasks, and what the channel has learned. Add-only.

-- Numbers for one published post on one platform at one checkpoint after its slot (1h, 24h, 72h, 7d).
-- NULL = the platform does not give that number.
create table if not exists post_metrics (
  id                 bigserial primary key,
  story_id           bigint not null references stories(id) on delete cascade,
  channel            text not null references channels(slug),
  platform           text not null,
  checkpoint         text not null,                 -- 1h | 24h | 72h | 7d
  views              bigint,
  likes              bigint,
  comments           bigint,
  shares             bigint,
  saves              bigint,
  avg_watch_seconds  numeric(10, 2),
  retention          numeric(6, 4),                 -- average share of the video watched, 0..1
  follower_delta     bigint,
  url                text,
  raw                jsonb not null default '{}',
  fetched_at         timestamptz not null default now(),
  unique (story_id, platform, checkpoint)
);
create index if not exists post_metrics_channel on post_metrics (channel, fetched_at);

-- Work that belongs to a channel, not to a story: metrics fetches and the daily tasks
-- (learn, trends, topics_refill). Same life cycle as jobs. unique (channel, task, key) makes
-- scheduling idempotent: key is the channel's local date for daily tasks, so each runs once a day.
create table if not exists channel_tasks (
  id            bigserial primary key,
  channel       text not null references channels(slug),
  task          text not null,                      -- metrics | learn | trends | topics_refill
  key           text not null,                      -- e.g. 2026-12-01 (daily) or 2026-12-01T14 (metrics)
  role          text not null,                      -- worker role that runs it: llm | publish
  status        text not null default 'queued',     -- queued | running | done | failed | skipped
  attempts      int not null default 0,
  max_attempts  int not null default 3,
  run_after     timestamptz not null default now(),
  locked_by     text,
  locked_at     timestamptz,
  last_error    text,
  result        jsonb not null default '{}',
  created_at    timestamptz not null default now(),
  finished_at   timestamptz,
  unique (channel, task, key)
);
create index if not exists channel_tasks_claim on channel_tasks (role, run_after) where status = 'queued';

-- What the learner and the scouts wrote, one row per version (the latest per doc wins).
-- doc: playbook.md | failed-directions.md | kit-notes.md | trends.md
create table if not exists channel_docs (
  id          bigserial primary key,
  channel     text not null references channels(slug),
  doc         text not null,
  body        text not null,
  task_id     bigint references channel_tasks(id) on delete set null,
  created_at  timestamptz not null default now()
);
create index if not exists channel_docs_latest on channel_docs (channel, doc, created_at desc);

-- Topics the studio added itself (topics_refill, trends). The owner's topics stay in topics.txt.
-- priority > 0 puts a topic ahead of the file's order (trends promotes at most one a day).
create table if not exists channel_topics (
  id          bigserial primary key,
  channel     text not null references channels(slug),
  topic       text not null,
  source      text not null,                        -- topics_refill | trends
  priority    int not null default 0,
  why         text,
  created_at  timestamptz not null default now()
);
create unique index if not exists channel_topics_unique on channel_topics (channel, lower(topic));

-- LLM cost of channel tasks: no story, so they carry their channel and task.
alter table costs add column if not exists channel text;
alter table costs add column if not exists task_id bigint references channel_tasks(id) on delete set null;
create index if not exists costs_channel_day on costs (channel, created_at) where channel is not null;
