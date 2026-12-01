# reel-studio

Self-hosted pipeline that turns a list of topics into narrated short videos (9:16, ready for Reels, Shorts and TikTok). An LLM writes and reviews the script, a TTS engine voices it, and a Pillow + ffmpeg renderer cuts the video with word-timed captions. Everything runs in Docker on your own machine, with Postgres as the only moving part between steps. You bring your own model keys; nothing is sent anywhere else.

**Status: v0.1 alpha.** It works end to end, the interfaces may still change, and publishing is not built yet.

## How it works

```mermaid
flowchart LR
    T[topics.txt / studio story add] --> O[orchestrator]
    O -->|enqueue job| PG[(Postgres<br/>stories, jobs, artifacts, costs)]
    PG -->|SKIP LOCKED + LISTEN/NOTIFY| L[worker llm<br/>script, review]
    PG --> V[worker tts<br/>voice]
    PG --> R[worker render<br/>video]
    L --> S[(storage<br/>/data)]
    V --> S
    R --> S
    L -.-> A[[LLM provider<br/>anthropic, claude-code or fake]]
    V -.-> K[[TTS provider<br/>kokoro or fake]]
    L & V & R -->|job done, advance story| PG
```

A story moves through the channel's pipeline (`script → review → voice → render`). Each stage is a job in Postgres; a worker of the right role claims it, writes the artifact to storage and advances the story. Details: [docs/architecture.md](docs/architecture.md).

## Quick start

Needs Docker with Compose v2.

```sh
git clone <this repo> reel-studio && cd reel-studio
cp .env.example .env
# edit .env: pick the LLM (API key or your Claude subscription, see below), and change POSTGRES_PASSWORD (same value inside DATABASE_URL)
docker compose up -d --build
```

The first start builds the image and pulls Kokoro (TTS), which takes a minute or two to load its model. After pulling an update, run `docker compose up -d --build` again so the image is rebuilt.

```sh
# check config, database, providers, ffmpeg and font
docker compose run --rm orchestrator doctor

# turn on the demo channel and give it a topic
docker compose run --rm orchestrator channel on demo
docker compose run --rm orchestrator story add demo "Why octopuses have three hearts"

# watch it move
docker compose run --rm orchestrator status
docker compose logs -f worker-llm worker-tts worker-render
```

Finished videos land in the `studio-data` volume under `stories/<id>/video/<version>/final.mp4` (with `cover.jpg`). Copy them out:

```sh
docker compose cp orchestrator:/data/stories ./out
```

## Which Claude: API key or subscription

| `LLM_PROVIDER` | Needs | Notes |
|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` | Calls the Anthropic API directly. Fastest; billed per token. |
| `claude-code` | `CLAUDE_CODE_OAUTH_TOKEN` | Runs `claude -p` (Claude Code, bundled in the image) on your Claude plan. Create the token once with `claude setup-token`. The `$` in `studio status` is then a usage gauge, not money. |
| `fake` | nothing | Canned script, for a first run. |

## Run without any key

For a dry run with no accounts, set the LLM provider to `fake` in `.env`. You still get a real voice from the bundled Kokoro server, and a real video:

```sh
# .env
LLM_PROVIDER=fake     # canned script and review, no API calls
TTS_PROVIDER=kokoro   # or fake: silent audio with even word timings
```

```sh
docker compose up -d --build --force-recreate
docker compose run --rm orchestrator status    # the demo channel starts its first topic by itself
```

`run-once` pushes one story through every stage in a single process, which is also the fastest way to check the renderer.

## Configuration

- `.env`: secrets and per-machine values only (`ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN`, `DATABASE_URL`, `POSTGRES_PASSWORD`, optional `KOKORO_URL`, `STORAGE_PATH`, `RENDER_FONT`). See [.env.example](.env.example).
- `studio.yaml`: providers, models, worker timing, daily budget. `${VAR}` and `${VAR:-default}` are expanded from the environment.
- `channels/<slug>/channel.yaml`: one folder per channel, with its voice, look, topics and pipeline.

`studio.yaml` and `channels/` are mounted read-only, so config changes need no rebuild, only a restart. Every key with its default: [docs/configuration.md](docs/configuration.md).

## Make your own channel

A channel is config, not code.

```sh
cp -r channels/demo channels/space-facts
# edit channels/space-facts/channel.yaml: name, voice, palette, max_seconds
# edit the prompts in channels/space-facts/prompts/
# put one topic per line in channels/space-facts/topics.txt
docker compose restart
docker compose run --rm orchestrator channel list
docker compose run --rm orchestrator channel on space-facts
```

The orchestrator picks the next unused topic whenever the channel has fewer than `stories_in_flight` active stories.

## Scaling

- **More render workers** (rendering is the slow, CPU-heavy step; each worker is limited to 2 CPUs and 2 GB in `compose.yaml`):
  ```sh
  docker compose up -d --scale worker-render=3
  ```
  Workers claim jobs with `SELECT ... FOR UPDATE SKIP LOCKED`, so any number of them can share one queue, on one machine or several.
- **One-shot mode**: `studio orchestrator --once` and `studio worker --role render --once` do one pass and exit, for cron or CI.
- **External Postgres**: clear `COMPOSE_PROFILES` in `.env` (the bundled `postgres` service then stays off) and set `DATABASE_URL` to your server.
  > Use a **direct or session-mode** connection. Workers rely on `LISTEN/NOTIFY`, which transaction-mode poolers break: Supabase's pooler on port **6543**, Neon's `-pooler` hostnames and PgBouncer in transaction mode. On Supabase use the direct connection (port 5432) or the session pooler.
- **Without Docker**: `pip install .`, install `ffmpeg` and a bold font, then run the same `studio ...` commands.

## CLI

| Command | What it does |
|---|---|
| `studio migrate` | Create or update the database schema |
| `studio doctor` | Check config, database, providers, ffmpeg and font |
| `studio status` | Stories, stages, open jobs and today's cost |
| `studio channel list \| on \| off <slug>` | List channels, turn one on or off |
| `studio story add <channel> "<topic>"` | Queue a topic now |
| `studio orchestrator [--once]` | Reconcile loop: start stories, reclaim stale jobs, guard the budget |
| `studio worker --role llm\|tts\|render [--once]` | Process jobs of one role |
| `studio run-once <channel> "<topic>"` | Run one story through every stage in-process |

In Docker, prefix with `docker compose run --rm orchestrator` (the image's entrypoint is `studio`).

## Roadmap

- **M2: publishing.** A Postiz provider (you run Postiz yourself; it is AGPL, so it is not bundled), S3-compatible storage, a scheduler for posting slots, and a notifier.
- **M3: multi-channel templates.** Reusable looks and pipelines across channels.
- **M4: release hardening.** Images on a registry, fuller docs, CI.

## Licence

[GNU AGPL-3.0](LICENSE). You can use, change and self-host reel-studio. If you run a modified version as a service for others, you must publish your changes under the same licence.

Bundled third-party tools keep their own terms: Kokoro-FastAPI (Apache-2.0) runs as a separate container, and the Docker image installs the Claude Code CLI at build time under Anthropic's terms.
