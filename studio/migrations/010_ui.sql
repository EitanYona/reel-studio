-- The dashboard becomes a place to work (docs/dashboard.md): saved calendar views, what the page
-- remembers (first visit, Getting started), the Up next order of ideas, and who added an idea.
create table if not exists saved_views (
  name        text primary key,
  page        text not null default 'calendar',      -- calendar | table
  filters     jsonb not null default '{}',
  created_at  timestamptz not null default now()
);

create table if not exists ui_state (
  key         text primary key,                      -- first_visit_done, getting_started, ...
  value       jsonb not null,
  updated_at  timestamptz not null default now()
);

-- Up next: the order a person gave the ideas of a line (`topics move`). Ideas not listed keep the
-- bank order after the listed ones.
create table if not exists topic_order (
  channel     text not null,
  topic       text not null,
  position    int not null,
  updated_at  timestamptz not null default now()
);
create unique index if not exists topic_order_one on topic_order (channel, lower(topic));

alter table stories add column if not exists source text not null default 'rocco';   -- rocco | user
