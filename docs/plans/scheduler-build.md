# Build plan: our own scheduler, run by the CLI and Claude Code

Phase 8 of [build-redesign.md](build-redesign.md), plus §2.8 (Claude Code runs the studio). Written
2026-12-05 against `main` at `451b8da`.

## As built (2026-12-05)

Differences from the plan below, decided while building:

- **No separate poster loop.** The story's own `publish` job is the poster: it books the post, then
  waits (`Defer`) until `slot - handoff_minutes` and hands it over. Every `post` change sets that job's
  `run_after` to now, so it looks again and waits for the new time. This reuses the queue's retries,
  back-off, storage and notifications as they are.
- A booked story no longer counts as "in flight" (`orchestrator.BOOKED`), so production keeps its pace
  while videos wait for their times.
- Migration 008 adds `posts.status`, `posts.title`, `posts.updated_at`, relaxes `slot_at` to allow
  `ready` posts, and adds `changes`. No `error`/`attempts`/`run_after` on posts: the job keeps those.
  `tests/test_migrations.py` now allows `alter column … drop not null` (safe for older code).
- A booked post whose time passed by more than `publish.late_minutes` (120) while the stack was down
  gets the next free slot instead of going out late.
- `post retry` is not built: a non-retryable publisher error still fails the story and frees the slot,
  as before. It comes with the Needs-you tab (phase 7).
- The Claude Code skill is ready at `docs/plans/schedule-skill/SKILL.md`; it belongs in
  `.claude/skills/schedule/`, which this session could not write to.

## Goal

Post times belong to reel-studio, not to the old scheduler. A finished video is **booked** into a slot in our
database; a **poster** hands it to the publisher when its time comes. Until then anything can change it:
the CLI, the dashboard later, or the user's Claude Code through the CLI (never a browser).

## How it works today

- The `publish` stage (`stages.publish`) takes the next free slot (`_take_slot`, race-safe through
  `unique (channel, slot_at)`) and immediately calls `Publisher.publish`, which schedules the post in
  the old scheduler. `posts.ref` set = scheduled. The story is then done.
- So a post can't be moved, held or unscheduled: the old scheduler already has it.
- Readers of `posts`: `cli_ops.cmd_status` (next posts), `dashboard/status.py` (Scheduled column,
  series view, video panel), `_wait_for_previous_episode` (series order).

## What changes

### 1. Migration `008_scheduler.sql`

```sql
alter table posts
  add column status    text not null default 'scheduled',
      -- ready (no time) | scheduled (has a time, still ours) | handed (given to the publisher)
      -- | failed (publisher refused; error says why)
  add column title     text,               -- for lists and name lookups ("A day on Venus")
  add column error     text,
  add column attempts  int not null default 0,
  add column run_after timestamptz,        -- retry back-off for the poster
  add column updated_at timestamptz not null default now();
alter table posts alter column slot_at drop not null;
update posts set status = case when ref is not null then 'handed' else 'scheduled' end;
create index posts_due on posts (slot_at) where status = 'scheduled';

create table changes (                     -- every change to a post: the log and Undo
  id bigserial primary key, at timestamptz not null default now(),
  by text not null,                        -- you | claude | auto
  post_id bigint references posts(id) on delete cascade,
  action text not null,                    -- book | move | unschedule | hold | now | retry
  before jsonb, after jsonb, undone boolean not null default false
);
```

Per-platform rows (`post_targets`) and accounts come with Direct Connect (phase 10); while the old scheduler is
the only backend, one post = one handoff, as today.

### 2. The `publish` stage books, it doesn't post

- `stages.publish` keeps its checks, then calls `scheduler.book(conn, story, channel)`:
  - `publish.auto: false` (new, "Hold for me") → a `ready` post with no time.
  - else the next free slot (same rules as `_take_slot`; a series episode never goes before the
    previous episode's slot) → `scheduled`.
  - Writes `title` from the script, a `changes` row `by='auto', action='book'`.
- The story is done once booked. Notification stays as today but moves to the handoff (below).
- `_wait_for_previous_episode` checks "previous episode is booked" instead of "has a ref".

### 3. The poster

`studio/scheduler.py: run_due(conn, settings, channels, publisher, now)`:

- Picks `scheduled` posts whose `slot_at - handoff` has passed (`publish.handoff_minutes`, default
  10 for the old scheduler: the old scheduler still schedules the exact minute) and `run_after` is null or past;
  `for update skip locked`, so two posters never take the same post.
- Builds the `PublishRequest` from the story's artifacts (same as today) and calls the publisher with
  `when = slot_at` (or now + 1 min if the slot is already past).
- Success → `handed`, `ref`, `detail`, `posted_at`, notify "uploaded" (as today).
- Retryable error → `attempts += 1`, `run_after` = back-off (2, 5, 15, 30 min), stays `scheduled`.
- Not retryable, or 5 attempts → `failed` with the error text, notify "problem".
- Runs in the `publish` worker's loop (that worker already has the publisher), every poll.

### 4. `post` commands (CLI, all with `--json`)

| Command | Does |
|---|---|
| `post list [--channel] [--status] [--from] [--to] [--free]` | Posts in time order, with `--free` the channel's empty slots too |
| `post show <post>` | One post: title, channel, time (local + UTC), status, error, history |
| `post move <post> --to WHEN` | New time. `WHEN`: `2026-12-12 10:30`, `sat 10:30`, `tomorrow 14:00`, `sat` (first free slot that day), `next` (next free slot). In the channel's time zone. Refuses a taken time (names the post holding it and offers the next free ones) and a series episode before the previous one |
| `post book <post> [--to WHEN]` | Gives a `ready` post a time (default `next`) |
| `post unschedule <post>` | Back to `ready`, video kept |
| `post fill [--channel]` | Books every `ready` post into the next free slots |
| `post now <post> --yes` | Hands it to the publisher at once |
| `post retry <post>` | A `failed` post back to `scheduled` at the next free slot (or `--to`) |
| `post changes [--limit]` | The change log, newest first |
| `post undo <change_id>` | Puts a post back where that change found it, if nothing changed it since |

Rules for every write command:

- `<post>` is a post id (`12`, `#12`), a story id (`story:7`) or words from the title
  (`"day on venus"`). Several matches → `{"ok": false, "error": "2 posts match", "candidates": [...]}`.
- `--dry-run` prints what would change and changes nothing.
- `--by claude|you` (default `you`) is recorded in `changes`; the skill tells Claude Code to pass
  `--by claude`.
- Only `ready` and `scheduled` posts can change. A `handed` post is the old scheduler's now: the error says so.
- Every change is one transaction with its `changes` row.

### 5. Claude Code skill

`.claude/skills/studio/SKILL.md`: when to use (any request to see or change the schedule), the
commands, "dry-run first, show the user, then run", `--by claude`, name lookups and what to do with
candidates, and that it never opens a browser for this. `AGENTS.md` gets the new rows.

### 6. Readers that change

- `cli_ops.cmd_status` next posts: state from `posts.status`.
- `dashboard/status.py`: "scheduled" = `status in ('scheduled', 'handed')` with a time instead of
  `ref is not null`; `ready` posts show under Ready.
- `docs/configuration.md`: `publish.auto`, `publish.handoff_minutes`. `docs/cli.md`: regenerated
  (`studio help --markdown`). `docs/dashboard.md`: one line on statuses.

## Order of work

1. Migration 008 and `studio/scheduler.py` (book, free slots, resolve, parse WHEN, move, unschedule,
   fill, undo), with tests against Postgres.
2. Publish stage → `book`; poster in the publish worker; fix the existing publish-flow tests.
3. `post` CLI commands + transport table + docs/cli.md.
4. Readers (status, dashboard).
5. Skill, AGENTS.md, configuration docs.
6. Full test run (Postgres in a throwaway container).

## Not in this slice

- Calendar UI, post side peek, cover picker (phase 9).
- `post_targets`, accounts, Direct Connect, per-platform retry/skip (phases 10 to 12).
- `channel slots` / `channel posting --hold` commands (next slice; `publish.auto` can be read now).
- MCP server (later, optional).
