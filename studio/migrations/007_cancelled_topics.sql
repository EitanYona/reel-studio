-- Ideas a person cancelled (dashboard or `topics cancel`): left out of the topic bank, so they are
-- never started, and the refill doesn't suggest them again. `topics restore` deletes the row.
create table if not exists cancelled_topics (
  id          bigserial primary key,
  channel     text not null,
  topic       text not null,
  created_at  timestamptz not null default now()
);
create unique index if not exists cancelled_topics_one on cancelled_topics (channel, lower(topic));
