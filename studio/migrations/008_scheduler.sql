-- Our own scheduler (docs/plans/scheduler-build.md). A finished video is booked into a slot here and
-- stays ours until the publish job hands it to the publisher shortly before its time, so it can be
-- moved, held or unscheduled until then: from the CLI (`./studio.sh post ...`), the dashboard or
-- the user's Claude Code.
alter table posts add column if not exists status text not null default 'scheduled';
    -- ready (finished, no time) | scheduled (has a time, still ours) | handed (given to the publisher)
alter table posts add column if not exists title text;            -- for lists and name lookups
alter table posts add column if not exists updated_at timestamptz not null default now();
alter table posts alter column slot_at drop not null;
update posts set status = 'handed' where ref is not null and status = 'scheduled';
create index if not exists posts_status on posts (channel, status, slot_at);

-- Every change to a post: the log ("Claude moved A day on Venus to Sat 10:30") and Undo.
create table if not exists changes (
  id       bigserial primary key,
  at       timestamptz not null default now(),
  by       text not null,                         -- you | claude | auto
  post_id  bigint references posts(id) on delete cascade,
  action   text not null,                         -- book | move | unschedule | now | undo
  before   jsonb,                                 -- {status, slot_at} before the change
  after    jsonb,
  undone   boolean not null default false
);
create index if not exists changes_post on changes (post_id, id);
