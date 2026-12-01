# Configuration

Three places, each with one job:

| File | Holds | Committed? |
|---|---|---|
| `.env` | Secrets and per-machine values | No. Copy from `.env.example`. |
| `studio.yaml` | Settings for the whole install | Yes |
| `channels/<slug>/channel.yaml` (+ prompts, topics) | One channel's voice, look and pipeline | Yes |

In Docker, `studio.yaml` and `channels/` are mounted read-only at `/app`, so edit them on the host and run `docker compose restart`. No rebuild needed.

Defaults below are the values shipped in the repo files.

## Environment (`.env`)

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | with `llm.provider: anthropic` | none | Anthropic API key. |
| `ANTHROPIC_AUTH_TOKEN` | alternative to the key | none | Bearer token instead of an API key. |
| `CLAUDE_CODE_OAUTH_TOKEN` | with `llm.provider: claude-code` | none | Claude subscription token from `claude setup-token`. |
| `LLM_PROVIDER` / `TTS_PROVIDER` | no | `anthropic` / `kokoro` | Pick providers without editing `studio.yaml`. |
| `DATABASE_URL` | yes | `postgresql://studio:change-me@postgres:5432/studio` | Postgres connection. Must be a direct or session-mode connection (see below). |
| `POSTGRES_PASSWORD` | with the bundled Postgres | `change-me` | Password for the bundled `postgres` service. Must match the one in `DATABASE_URL`. |
| `COMPOSE_PROFILES` | no | `db` | `db` starts the bundled Postgres. Empty = use your own. |
| `KOKORO_URL` | no | `http://kokoro:8880` | Kokoro-FastAPI server. |
| `STORAGE_PATH` | no | `/data` | Root folder for the `local` storage provider. |
| `RENDER_FONT` | no | `/usr/share/fonts/opentype/inter/Inter-Bold.otf` (image) | Bold font for on-screen text. `/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf` is also installed. |
| `STUDIO_CONFIG` | no | `studio.yaml` in the working directory | Path to the settings file. |

Leave optional variables commented out rather than empty: an empty value overrides the default.

**Poolers.** Workers use `LISTEN/NOTIFY`, which needs a session that stays open. Transaction-mode poolers break it: Supabase's pooler on port 6543, Neon hostnames with `-pooler`, PgBouncer in `pool_mode = transaction`. Use the direct connection (Supabase port 5432) or a session-mode pooler.

## `studio.yaml`

`${VAR}` and `${VAR:-default}` are expanded from the environment. Never put secrets in this file.

| Key | Default | Meaning |
|---|---|---|
| `database_url` | `${DATABASE_URL}` | Postgres connection. |
| `channels_dir` | `channels` | Folder that holds one sub-folder per channel. |
| `storage.provider` | `local` | `local`. (`s3` is planned.) |
| `storage.path` | `${STORAGE_PATH:-/data}` | Root folder for `local` storage. |
| `llm.provider` | `anthropic` | `anthropic` (API key), `claude-code` (Claude subscription via `claude -p`; tools and MCP servers off) or `fake` (no key, canned output). |
| `llm.models.write` | `claude-opus-5-5` | Model used by stages with `model: write`. |
| `llm.models.check` | `claude-sonnet-5-5` | Model used by stages with `model: check`. |
| `llm.effort.write` | `high` | Effort level for `write` calls. |
| `llm.effort.check` | `medium` | Effort level for `check` calls. |
| `llm.prices_usd_per_mtok.<model>` | opus `{input: 4.0, output: 20.0}`, sonnet `{input: 2.0, output: 10.0}` | USD per million tokens, used only for the cost table and budget. Update when prices change; unknown models count as 0. |
| `tts.provider` | `kokoro` | `kokoro` or `fake` (silent audio with even word timings). |
| `tts.url` | `${KOKORO_URL:-http://kokoro:8880}` | Kokoro-FastAPI server. |
| `workers.poll_seconds` | `5` | Fallback poll interval. `NOTIFY` usually wakes workers sooner. |
| `workers.job_timeout_minutes` | `30` | A `running` job older than this is reclaimed by the orchestrator. |
| `orchestrator.tick_seconds` | `60` | How often the reconcile loop runs. |
| `limits.daily_budget_usd` | `5` | No new LLM jobs start once today's LLM cost passes this. |

## `channels/<slug>/channel.yaml`

The folder name is the channel's slug (`demo`). The first time the orchestrator sees a channel it copies `enabled` into the database; after that the database flag wins (`studio channel on/off <slug>`).

| Key | Default (demo) | Meaning |
|---|---|---|
| `name` | `Tiny Facts` | Display name. |
| `language` | `en` | Language of the script and narration. |
| `enabled` | `true` | Starting on/off state, used only when the channel is first seen. Later changes go through `studio channel on/off`. |
| `topics_file` | `topics.txt` | One topic per line, relative to the channel folder. The orchestrator starts the next unused one. |
| `stories_in_flight` | `1` | How many active stories the channel works on at once. |
| `voice.name` | `am_michael` | TTS voice id (Kokoro voice names, e.g. `af_heart`, `am_michael`). |
| `voice.speed` | `1.1` | Speech speed multiplier. |
| `video.width` | `1080` | Output width in pixels. |
| `video.height` | `1920` | Output height in pixels (9:16). |
| `video.fps` | `30` | Frames per second. |
| `video.max_seconds` | `45` | Target maximum length; the writer is asked to fit it. |
| `video.palette` | `["#0F172A", "#1E3A8A", "#7C3AED", "#0E7490", "#B45309"]` | Background colours for the scenes. |
| `video.accent` | `#FACC15` | Accent colour (hook scene and headline bar). |
| `video.text` | `#FFFFFF` | Text colour. |
| `review.max_rounds` | `2` | How many times a failed review sends the script back for a rewrite before the story is parked. |
| `pipeline` | see below | Ordered list of stages. |

### `pipeline` entries

```yaml
pipeline:
  - {stage: script, role: llm, prompt: prompts/writer.md,   model: write}
  - {stage: review, role: llm, prompt: prompts/reviewer.md, model: check, on_fail: script}
  - {stage: voice,  role: tts}
  - {stage: render, role: render}
```

| Field | Meaning |
|---|---|
| `stage` | Stage name; also decides the handler and the artifact kind. |
| `role` | Which worker pool runs it: `llm`, `tts` or `render`. |
| `prompt` | Prompt file, relative to the channel folder (LLM stages). |
| `model` | Key into `llm.models` (`write` or `check`). |
| `on_fail` | For a review stage: the stage to send the story back to when the review fails. |

A stage is done when its artifact exists and is newer than the previous stage's artifact.
