-- Topic refill: the stack keeps every enabled channel's topic bank at topics.bank_size unused
-- ideas. ./channels is read-only in the stack, so what it adds and researches lives here. Add-only.

-- Topics the stack added. The bank = topics.txt lines first, then these in id order.
create table if not exists channel_topics (
  id          bigserial primary key,
  channel     text not null,
  topic       text not null,
  why         text not null default '',
  source      text not null default 'auto',        -- auto = the orchestrator's refill
  created_at  timestamptz not null default now()
);
create unique index if not exists channel_topics_one on channel_topics (channel, lower(topic));

-- Each research run of the refill (the latest per channel is reused for 3 days).
create table if not exists channel_research (
  id          bigserial primary key,
  channel     text not null,
  brief       text not null default '',
  trending    jsonb not null default '[]',
  sources     jsonb not null default '[]',
  web         boolean not null default false,
  created_at  timestamptz not null default now()
);
create index if not exists channel_research_latest on channel_research (channel, created_at desc);

-- Refill state per channel: a failure waits an hour before the next try; one problem notice a day.
create table if not exists topic_refills (
  channel      text primary key,
  ok_at        timestamptz,
  failed_at    timestamptz,                         -- null after a refill that worked
  error        text,
  notified_on  date                                 -- last "out of topics" problem notice
);
