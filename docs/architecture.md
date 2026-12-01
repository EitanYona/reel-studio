# Architecture

reel-studio is one Python package (`studio`) run in several roles, plus Postgres and an optional TTS server. There is no message broker and no web server. Postiz, when you post through it, is separate software you run yourself.

## Components

| Component | Runs as | Job |
|---|---|---|
| **Postgres** | `postgres` service (or your own) | State store (`channels`, `stories`, `artifacts`, `costs`, `posts`, `post_metrics`, `channel_docs`, `channel_topics`) and job queue (`jobs` for stories, `channel_tasks` for channel-level work). |
| **migrate** | `studio migrate`, one-shot | Applies `studio/migrations/*.sql`. Every other service waits for it. |
| **orchestrator** | `studio orchestrator` | Safety-net reconcile loop: reclaims stale jobs, starts new stories from the topic bank, advances stuck stories, enforces the daily budgets, and schedules channel tasks (metrics fetches, the daily learn / trends / topics_refill). |
| **worker-llm** | `studio worker --role llm` | Script and review stages, through the LLM provider. |
| **worker-tts** | `studio worker --role tts` | Voice stage: narration audio plus word timings, through the TTS provider. |
| **worker-render** | `studio worker --role render` | Render stage: Pillow frames + ffmpeg into `final.mp4` and `cover.jpg`. |
| **worker-publish** | `studio worker --role publish` | Publish stage: takes the channel's next free slot and schedules the video through the publish provider. Network only. |
| **kokoro** | `kokoro` service | Local Kokoro-FastAPI TTS server (CPU). Not needed with `tts.provider: fake`. |
| **storage** | `/data` volume or a bucket | Artifact files, addressed by key. `local` (one machine) or `s3` (any S3-compatible service). |
| **notify** | inside every worker and the orchestrator | Messages to you on Telegram and/or email. Best effort. |

Providers are pluggable and bring-your-own: `llm: anthropic | claude-code | fake`, `tts: kokoro | openai | fake`, `storage: local | s3`, `publish: none | postiz | fake`, `notify: telegram, email`. They implement the protocols in `studio/contracts.py`. Guides: [all providers](providers/README.md), [LLM](providers/llm.md), [TTS](providers/tts.md), [Postiz](providers/postiz.md), [S3](providers/s3.md), [notifications](providers/notifications.md).

## How a story moves

A channel's `pipeline:` lists stages in order. For the demo channel:

```
script (llm) → review (llm, on_fail: script) → voice (tts) → render (render) → publish (publish)
```

A stage counts as done when its artifact exists and is newer than the previous stage's artifact. So "what to do next" is always computed from the artifacts, never stored as a flag that can drift.

Advancing is **event-driven, with a reconcile loop as backup**:

1. `studio story add`, or the orchestrator picking the next topic, creates a story and calls `advance`.
2. `advance` computes the next stage and enqueues one job for it (`role` from the pipeline entry). The unique index `jobs_one_open` makes enqueueing twice a no-op, so concurrent advances are safe.
3. The insert fires `NOTIFY`, which wakes an idle worker of that role at once. Workers also poll every `workers.poll_seconds` in case a notification is missed.
4. The worker runs the stage, saves the artifact, records cost, marks the job `done`, and **calls `advance` again** right away. The story walks the whole pipeline without waiting for the orchestrator.
5. A failed review sends the story back to `script` with the reviewer's notes, at most `review.max_rounds` times; after that the story is parked.
6. After the last stage the story is `done`.

Every `orchestrator.tick_seconds`, the orchestrator reconciles: it reclaims stale jobs, re-advances any active story with no open job, tops each enabled channel up to `stories_in_flight`, and holds queued LLM jobs until tomorrow once a budget is reached.

## Channel tasks and the learning loop

Some work belongs to a channel rather than a story: fetching the numbers of published posts, and the daily `learn`, `trends` and `topics_refill`. These rows go in `channel_tasks`, a second table with the same life cycle as `jobs` (claim with `SKIP LOCKED`, retry with backoff, defer, stale reclaim; the SQL is shared in `studio/queue.py`). `unique (channel, task, key)` makes scheduling idempotent. For daily tasks the key is the channel's local date, so each runs once a day.

A worker takes a story job first, and a channel task of its role only when no story job is waiting. Metrics run on `publish` workers (network only); the daily tasks run on `llm` workers. Details: [learning.md](learning.md).

## Publishing and slots

The publish stage reserves a slot before it posts. A slot is one row in `posts`:

- `unique (channel, slot_at)`: two videos can never take the same slot, even with several publish workers.
- `unique (story_id)`: a story holds at most one slot. A retried publish job reuses the slot it already reserved.
- `ref` (the provider's post id) is set once, when the provider accepts the post. A job that finds `ref` set does not post again, so retries never double-post.
- A non-retryable failure (bad key, unknown platform) deletes the reservation, so the slot goes to the next video.
- A reservation that is not posted yet and whose slot is less than `lead_minutes` away is missed: it is dropped and the story takes a later slot.

Slots are the channel's `publish.slots` (local times in `publish.timezone`), from `lead_minutes` from now up to `days_ahead` days ahead, earliest first. With `PUBLISH_PROVIDER=none`, or no `platforms`, the stage takes no slot and records `posted: false`; the story is still `done`.

## Budgets

Two daily LLM limits, both in USD from the `costs` table, counted since the start of the day (Postgres `current_date`):

| Limit | Set in | Counts |
|---|---|---|
| Install | `limits.daily_budget_usd` in `studio.yaml` | All LLM cost today. |
| Channel | `budget.daily_usd` in `channel.yaml` (optional) | LLM cost today of that channel's stories. |

They are checked when an LLM job is queued (it is queued to run tomorrow) and again by the worker right before any LLM job runs (the job is deferred to tomorrow). TTS, render and publish jobs are not limited.

## Notifications

Events: `produced` (render finished, with the video), `uploaded` (post scheduled, with the slot and platforms) and `problem` (a story failed or was parked, or a job timed out). `notify.events` picks which ones are sent. Sending is best effort: a failed message is logged and never fails a job.

## Job lifecycle

```
queued ──claim──▶ running ──ok──▶ done
   ▲                 │
   │   retryable error, attempts < max_attempts
   └──── backoff ────┤
                     └── not retryable, or attempts used up ──▶ failed
```

- **Claim**: `SELECT ... WHERE role = $1 AND status = 'queued' AND run_after <= now() ORDER BY run_after FOR UPDATE SKIP LOCKED LIMIT 1`, then set `running`, `locked_by`, `locked_at`, `attempts + 1`. Many workers can share a queue without double work.
- **Retry with backoff**: a `ProviderError(retryable=True)` puts the job back to `queued` with `run_after = now() + 30s × 2^(attempts-1)` (30s, 60s, 120s...). `max_attempts` defaults to 3. Publish jobs get `publish.max_attempts` (8, about an hour of retries), so an outage of the posting service does not lose a finished video. A pipeline entry's own `max_attempts` wins over both.
- **Defer**: a job that cannot run yet (no free slot in the window, or a budget reached) goes back to `queued` with a later `run_after` and gives back the attempt its claim used. `last_error` reads `waiting: <reason>`.
- **Failed**: a non-retryable error, or the last attempt, marks the job `failed` and keeps the message in `last_error`.
- **Stale reclaim**: a job `running` for longer than `workers.job_timeout_minutes` (a worker crashed or was killed) is put back in the queue by the orchestrator, or failed if its attempts are used up.

## Artifacts and storage

One row per `(story, kind)` in `artifacts` holds the latest output of a stage; `version` increases every time the stage runs again. Files live in storage under:

```
stories/<story_id>/<kind>/<version>/<file>
```

| kind | files |
|---|---|
| `script` | `script.json` (see `Script` in `contracts.py`) |
| `review` | `review.json` (`passed`, `notes`) |
| `voice` | `voice.mp3`, `words.json` (word timings) |
| `video` | `final.mp4` (9:16, H.264 + AAC), `cover.jpg` |
| `publish` | `publish.json` (`posted`, and `provider`, `ref`, `slot`, `platforms` or a `reason`) |

Old versions are kept, so a rewritten script never overwrites the one that was reviewed. Workers download inputs into a temp folder, work there, and upload outputs; nothing depends on a shared filesystem except the `local` storage provider itself. With `s3` the same keys live in the bucket, under `S3_PREFIX` when set.

## Agent workspace

With `llm.provider: claude-code`, each LLM call runs `claude -p`. That CLI is an agent, so every call is locked down, and only the prompt and the schema reach the model:

| Control | How |
|---|---|
| No tools | `--tools ""` |
| No MCP servers | `--strict-mcp-config` (with no config), and `ENABLE_CLAUDEAI_MCP_SERVERS=false` |
| Private folder per call | A fresh `agent-*` folder (mode `0700`) inside the job's temp workspace, deleted afterwards. It is outside any repo, so no `CLAUDE.md` is loaded, and no other job's files are in reach. |
| Allowlisted environment | Only `PATH`, locale, `TZ`, `TMPDIR`, TLS and proxy variables, and the Claude credentials (`ENV_ALLOW` in `studio/providers/llm_claude_code.py`). There is no `DATABASE_URL`, no storage keys and no other tokens. |
| Own `HOME` | When a token or key is set, `HOME` is an empty folder inside the private folder, so the CLI cannot read the worker's config. |
| Pinned CLI | Installed at build time (`CLAUDE_CODE_VERSION`), with `DISABLE_AUTOUPDATER=1`. |

Details: [providers/llm.md](providers/llm.md#the-agent-workspace).

## Health and limits

**Heartbeat.** The orchestrator and every worker start a background thread when they run as long-lived services (not with `--once`). Every 15 seconds, the thread runs `select 1` on the database and then touches `/tmp/studio-heartbeat`. You can change that path with `STUDIO_HEARTBEAT`. If the database check fails, the file is not touched, and a warning is logged. A long job, such as a 10-minute render, does not stop the beat.

**Healthcheck.** `studio health` is the Docker healthcheck of every studio service. It passes while the heartbeat file is at most 90 seconds old, and fails when the file is older or missing. Compose runs it every 30 s (timeout 10 s, 3 retries, 30 s start period). `migrate` has no healthcheck. `docker compose ps` shows the result. Docker only marks a service unhealthy; nothing restarts it automatically. `restart: unless-stopped` acts only when the process exits.

**Limits.** Every service has a CPU and memory cap in `compose.yaml`:

| Service | CPUs | Memory |
|---|---|---|
| `postgres` | 1 | 1G |
| `kokoro` | 2 | 3G |
| `migrate`, `orchestrator` | 0.5 | 512M |
| `worker-llm` | 1 | 1G |
| `worker-tts` | 1 | 1536M |
| `worker-publish` | 0.5 | 768M |
| `worker-render` (each replica) | 2 | 2G |

The logs of the studio services rotate at 10 MB, and 3 files are kept per container (`json-file` driver).

**Pinned images.** `postgres`, `kokoro` and the `python` and `node` base images in the `Dockerfile` are pinned by tag and digest. The Claude Code CLI is pinned by npm version. A rebuild gets the same bits until you bump a pin ([upgrading.md](upgrading.md#image-pins)).

## Why Postgres and not Redis

- **One dependency.** Postgres already holds the stories, artifacts and costs. A second system would mean a second thing to back up, secure and keep in sync.
- **Transactions across state and queue.** Saving an artifact, finishing the job and enqueueing the next stage can happen in one transaction. With a separate broker a crash between steps loses or duplicates work.
- **Enough throughput.** A video takes minutes to make; the queue handles a few jobs per minute. `SKIP LOCKED` and `LISTEN/NOTIFY` cover this with room to spare.
- **Inspectable.** `select * from jobs where status = 'failed'` is the whole debugging story.

The cost: workers need a **direct or session-mode connection**. `LISTEN/NOTIFY` does not survive transaction-mode poolers (Supabase port 6543, Neon pooled URLs, PgBouncer transaction mode).

## Scaling path

1. **One machine, more render workers**: `docker compose up -d --scale worker-render=N`. Rendering is the CPU-bound step; each worker is capped at 2 CPUs and 2 GB.
2. **Several machines**: point every machine at the same `DATABASE_URL`, set `STORAGE_PROVIDER=s3` on all of them, and run only the workers you want there. See [providers/s3.md](providers/s3.md). Step by step: [multi-machine.md](multi-machine.md).
3. **Batch or cron**: `--once` on the orchestrator and workers does one pass and exits.
4. **GPU TTS**: swap the `kokoro` image for `kokoro-fastapi-gpu`, or point `KOKORO_URL` at a server elsewhere.
