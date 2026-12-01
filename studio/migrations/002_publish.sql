-- M2: posting slots. Migrations are add-only: never edit or drop what an earlier file created.

-- One row per scheduled post. unique (channel, slot_at) makes taking a slot race-safe;
-- unique (story_id) means a retried publish job reuses its slot and, once ref is set, never posts twice.
create table if not exists posts (
  id          bigserial primary key,
  story_id    bigint not null references stories(id) on delete cascade,
  channel     text not null references channels(slug),
  slot_at     timestamptz not null,
  provider    text not null,
  ref         text,                              -- provider's post id(s), set once scheduled
  detail      jsonb not null default '{}',
  created_at  timestamptz not null default now(),
  posted_at   timestamptz,                       -- when the provider accepted it
  unique (channel, slot_at),
  unique (story_id)
);

-- per-channel daily budget sums costs by the story's channel
create index if not exists costs_story_day on costs (story_id, created_at);
