# reel-studio

Self-hosted pipeline that turns a list of topics into narrated short videos (9:16, ready for Reels, Shorts and TikTok). An LLM writes and reviews the script, a TTS engine voices it, and a Pillow + ffmpeg renderer cuts the video with word-timed captions. Everything runs in Docker on your own machine, with Postgres as the only moving part between steps. You bring your own model keys; nothing is sent anywhere else.

**Status: v0.1.** It works end to end, including scheduling posts through Postiz. Interfaces may still change before 1.0. The database schema only ever grows ([upgrading](docs/upgrading.md)).

## How it works

```mermaid
flowchart LR
    T[topics.txt / studio story add] --> O[orchestrator]
    O -->|enqueue job| PG[(Postgres<br/>stories, jobs, artifacts, costs)]
    PG -->|SKIP LOCKED + LISTEN/NOTIFY| L[worker llm<br/>script, review]
    PG --> V[worker tts<br/>voice]
    PG --> R[worker render<br/>video]
    PG --> P[worker publish<br/>next free slot]
    L --> S[(storage<br/>local or S3)]
    V --> S
    R --> S
    S --> P
    L -.-> A[[LLM provider<br/>anthropic, claude-code or fake]]
    V -.-> K[[TTS provider<br/>kokoro, elevenlabs, openai or fake]]
    P -.-> Z[[publish provider<br/>none, postiz or fake]]
    L & V & R & P -.-> N[[notify<br/>telegram, email]]
    L & V & R & P -->|job done, advance story| PG
```

A story moves through the channel's pipeline (`script → review → voice → render → publish`). Each stage is a job in Postgres; a worker of the right role claims it, writes the artifact to storage and advances the story. Details: [docs/architecture.md](docs/architecture.md).

## Quick start

Needs macOS or Linux and about 4 GB of disk. Setup installs Docker (with Compose v2) and Claude Code when they are missing, with their own installers and without asking ([what happens on your system](docs/install.md#what-setup-installs)). Full walkthrough: [docs/install.md](docs/install.md).

### With Claude Code: `/onboard`

```sh
git clone <this repo> reel-studio && cd reel-studio
claude
```

Claude opens the setup chat with Rocco in your browser right away (the same chat as `./setup.sh`,
below). To do it in the Claude conversation instead, type `/onboard`: Claude asks five short questions (what the channel is about and for whom, Shorts or
long videos or both, how often, which look, preview first or post right away), sets everything up through
`./studio.sh` and makes your first real video, unposted, so you can watch it before anything goes live.
Your Claude token never goes in the chat: Claude asks you to run `./studio.sh auth claude` in your own
terminal, which reads it from a hidden prompt. Publishing is set up only after you like the preview.

Everything `/onboard` does is a plain command you can run yourself: see [docs/cli.md](docs/cli.md), and
[AGENTS.md](AGENTS.md) for how Claude or an advanced user operates reel-studio from the command line.

### Without Claude Code

```sh
git clone <this repo> reel-studio && cd reel-studio
./setup.sh
```

`./setup.sh` opens a chat with Rocco the raccoon in your browser at http://localhost:4019 (`SETUP_PORT` changes the port). It checks this machine, connects Claude, asks about your first channel, shows trending ideas and a sample script, then starts the stack and sends you to the dashboard at http://localhost:4020. It needs Python 3.9 or newer: setup finds one on this computer even when the first `python3` is older (Anaconda, for example), and offers to install Python 3.12 in your home folder when there is none. To try it without installing anything: `python3 -m studio.onboard --fake`. What it asks, in order: [docs/onboarding.md](docs/onboarding.md).

`./setup.sh --terminal` keeps the menus in the terminal, described below; any other option (`--yes`, `--llm`, `--services`, ...) also uses the terminal.

**On a new install, always start with `./setup.sh`.** It is the onboarding: the channel questions come before the stack starts. `./studio.sh up` refuses to start a fresh install until setup has run once (or a channel other than the shipped `demo` exists), and says so. `docker compose up` does not check this, so use it only after setup. To start without onboarding on purpose, run `./studio.sh up --onboarded`.

`setup.sh --terminal` asks four things with arrow-key menus (Esc goes back one question; the narrator's language, which Claude you use, which voice, bundled or your own Postgres), generates every password and connection string and writes `.env` (readable only by you). With a Claude subscription and Claude Code on this machine you sign in through the browser and setup picks up the token by itself, then clears the screen so the token is not left there; otherwise you paste the token or API key once (for ElevenLabs, setup opens its key page and picks the key up when you click Copy there; an OpenAI-compatible voice asks for its key). Kokoro, the free bundled voice, speaks English only; for Hebrew or another language setup offers ElevenLabs (your own account and key) or an OpenAI-compatible voice, and every script, caption and topic is written in that language. Then come optional questions (all default to no): publishing through Postiz, an S3 bucket, Telegram messages.

When you start reel-studio, the stack starts in the background (with `studio doctor`) while setup asks about your first channel: what it is about, your idea for it in your own words (how the videos should feel, what a viewer gets, videos you like), who it is for, whether it is a series made season by season told by a narrator, by the characters talking to each other in their own voices, or both (Claude writes each season's bible: cast, places, rules, every episode's beats, optionally built on a bible you already have, and you approve it before anything is made) or standalone Reels, what it makes and how often, and how it looks (a built-in look, with a sample of each in `previews/looks/`, or a Claude skill). The time zone comes from your computer. Setup then creates the channel, and Claude searches the web for what is trending in the niche now: news, Shorts and TikTok trends, searches and Reddit threads from the last thirty days. It proposes 3 first topics, most of them riding a current trend, each with a reason, and you keep them, swap one or ask for 3 others. Setup adds 7 more, and from then on the stack keeps 10 unused topics in the bank by itself, researching the trends again when it refills. Claude writes a sample script for one of them, in the structure every video follows: a hook that opens on a problem, the turn, a payoff that loops back, and no call to action. Then setup asks *Start making videos now?* (default yes). The first video starts right away. Without Postiz, finished videos are kept and you fetch them with `./studio.sh export`. If you already have channels, setup asks whether to add another. Run it again any time to change your choices, or `./setup.sh --services` to change only the optional ones. Questions and answers: [docs/install.md](docs/install.md#setup).

The first start builds the image and pulls Kokoro (TTS), which takes a minute or two to load its model. After pulling an update, run `docker compose up -d --build` again so the image is rebuilt ([docs/upgrading.md](docs/upgrading.md)).

```sh
# check config, database, providers, ffmpeg and font
docker compose run --rm orchestrator doctor

# or, without a channel from setup: turn on the demo channel and give it a topic
docker compose run --rm orchestrator channel on demo
docker compose run --rm orchestrator story add demo "Why octopuses have three hearts"

# watch it move (or open http://localhost:4020)
docker compose run --rm orchestrator status
docker compose logs -f worker-llm worker-tts worker-render worker-publish
```

Finished videos land in the `studio-data` volume under `stories/<id>/video/<version>/final.mp4` (with `cover.jpg`). Copy them out:

```sh
docker compose cp orchestrator:/data/stories ./out
```

## Which Claude: API key or subscription

| `LLM_PROVIDER` | Needs | Notes |
|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` | Calls the Anthropic API directly. Fastest; billed per token. |
| `claude-code` | `CLAUDE_CODE_OAUTH_TOKEN` | Runs `claude -p` (Claude Code, bundled in the image) on your Claude plan. Sign in once with `./studio.sh auth claude --create` (setup does it; no copy and paste). The `$` in `studio status` is then a usage gauge, not money. |
| `fake` | nothing | Canned script, for a first run. |

Details, cost table and how the `claude -p` call is locked down: [docs/providers/llm.md](docs/providers/llm.md).

## Run without any key

```sh
./setup.sh --llm fake --yes
```

Canned scripts, but a real voice from the bundled Kokoro server and a real video. Run `./setup.sh` again later to add your Claude token.

`run-once` pushes one story through every stage in a single process, which is also the fastest way to check the renderer.

## Publishing

Each channel posts at fixed local times (`publish.slots` in `channel.yaml`, e.g. 10:30, 14:00, 17:00). The `publish` stage gives a finished video the channel's next free slot within `days_ahead` days and schedules it on the channel's platforms. When every slot is taken, the job waits until one opens.

`PUBLISH_PROVIDER` picks the service:

| `PUBLISH_PROVIDER` | What happens |
|---|---|
| `none` (default) | Nothing is posted; videos stay in storage. |
| `postiz` | Schedules the post in your own [Postiz](https://docs.postiz.com). Setup: [docs/providers/postiz.md](docs/providers/postiz.md). |
| `fake` | Takes a slot and logs it, posts nothing. For tests. |

`studio status` lists the next posts.

## Dashboard

A read-only status page at **http://localhost:4020**: for every channel, what is up next, in production, ready,
scheduled and live, what needs attention, and whether each post really went out in Postiz. It starts with the stack.
You sign in with your studio account (a sign-in lasts 24 hours), and it listens on this machine only (`127.0.0.1`).
Details: [docs/dashboard.md](docs/dashboard.md#signing-in).

## Notifications

Optional messages on Telegram, email or both when a video is produced (with the video), scheduled, or has a problem. A failed message never fails a job. Setup: [docs/providers/notifications.md](docs/providers/notifications.md).

## Anonymous usage counts

Reel Studio sends anonymous counts to PostHog (installs, setup steps, pages and clicks, pipeline stages, videos made) with a random install id and nothing about you or your content. Turn it off with `STUDIO_TELEMETRY=0` in `.env`. What is sent: [docs/telemetry.md](docs/telemetry.md).

## Configuration

- `.env`: secrets and per-machine values only (`ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN`, `DATABASE_URL`, `POSTGRES_PASSWORD`, and optional Postiz, S3, Telegram and SMTP values). See [.env.example](.env.example).
- `studio.yaml`: providers, models, worker timing, publishing, notifications, daily budget. `${VAR}` and `${VAR:-default}` are expanded from the environment.
- `channels/<slug>/channel.yaml`: one folder per channel, with its voice, look, topics, posting slots, budget and pipeline.

`studio.yaml` and `channels/` are mounted read-only, so config changes need no rebuild, only a restart. Every key with its default: [docs/configuration.md](docs/configuration.md).

## Make your own channel

`./setup.sh` makes your first channel for you. To add more by hand, use `channel create` (`./studio.sh channel create <slug> --niche "..." --format shorts|long|both|series`; a series also takes `--episodes N --per-day N`) or start from a template. A channel is config, not code:

| Template | Makes |
|---|---|
| `facts` | 9:16 short facts, like the demo |
| `serial` | 9:16 multi-episode mini-series: the first story plans the series, one story per episode, episodes are posted in order |
| `longform` | 16:9 explainer of 3-4 minutes for YouTube |

```sh
./studio.sh channel templates
./studio.sh channel new space-facts --from facts
# edit channels/space-facts/channel.yaml (name, voice, look, publish slots, budget),
# its prompts/ and topics.txt (one topic per line)
docker compose restart
./studio.sh channel on space-facts
```

`./studio.sh` runs any `studio` command in the image (`./studio.sh status`); for `channel new` it can write to `./channels`, which the stack mounts read-only. Each channel's `pipeline:` lists its stages with their worker role, prompt, model and gates ([docs/configuration.md](docs/configuration.md#pipeline-entries)).

The orchestrator picks the next unused topic whenever the channel has fewer than `stories_in_flight` active stories.

## Scaling

Workers on several machines: [docs/multi-machine.md](docs/multi-machine.md).

- **More render workers** (rendering is the slow, CPU-heavy step; each worker is limited to 2 CPUs and 2 GB in `compose.yaml`):
  ```sh
  docker compose up -d --scale worker-render=3
  ```
  Workers claim jobs with `SELECT ... FOR UPDATE SKIP LOCKED`, so any number of them can share one queue, on one machine or several.
- **Several machines**: every machine needs the same `DATABASE_URL` and S3 storage (`STORAGE_PROVIDER=s3`), because local storage is one machine's disk. Run only the workers you want on each. S3 setup: [docs/providers/s3.md](docs/providers/s3.md).
- **One-shot mode**: `studio orchestrator --once` and `studio worker --role render --once` do one pass and exit, for cron or CI.
- **External Postgres**: clear `COMPOSE_PROFILES` in `.env` (the bundled `postgres` service then stays off) and set `DATABASE_URL` to your server.
  > Use a **direct or session-mode** connection. Workers rely on `LISTEN/NOTIFY`, which transaction-mode poolers break: Supabase's pooler on port **6543**, Neon's `-pooler` hostnames and PgBouncer in transaction mode. On Supabase use the direct connection (port 5432) or the session pooler.
- **Without Docker**: `pip install .`, install `ffmpeg` and a bold font, then run the same `studio ...` commands.

## CLI

| Command | What it does |
|---|---|
| `studio migrate` | Create or update the database schema |
| `studio doctor` | Check config, database, providers (storage, LLM, TTS, publish, notify), ffmpeg and font |
| `studio health` | Docker healthcheck: passes while this container's heartbeat is under 90s old |
| `studio status` | Stories, stages, open and failed jobs, next posts, today's cost |
| `studio channel list \| on \| off <slug>` | List channels, turn one on or off |
| `studio channel templates` / `channel new <slug> --from <template>` | List templates, create a channel from one (starts off) |
| `studio story add <channel> "<topic>"` | Queue a topic now |
| `studio orchestrator [--once]` | Reconcile loop: start stories, reclaim stale jobs, guard the budgets |
| `studio worker --role llm\|tts\|render\|publish [--once]` | Process jobs of one role |
| `studio run-once <channel> "<topic>"` | Run one story through every stage in-process |
| `studio dashboard [--host] [--port]` | Serve the read-only status page (the `dashboard` service, port 4020) |

In Docker, prefix with `docker compose run --rm orchestrator` (the image's entrypoint is `studio`).

## Docs

| Guide | For |
|---|---|
| [Install](docs/install.md) | Requirements, `./setup.sh` step by step, first video, troubleshooting |
| [Upgrading](docs/upgrading.md) | `git pull`, migrations, rolling back, image pins |
| [Backup and restore](docs/backup.md) | Postgres, the video volume, secrets |
| [Providers](docs/providers/README.md) | LLM, TTS, storage, publishing, notifications |
| [Configuration](docs/configuration.md) | Every setting with its default |
| [Dashboard](docs/dashboard.md) | The status page: buckets, the Postiz check, settings |
| [Architecture](docs/architecture.md) | Queue, stages, slots, budgets, agent workspace, health |
| [Several machines](docs/multi-machine.md) | Workers on more than one host |
| [Usage counts](docs/telemetry.md) | The anonymous events sent to PostHog, and how to turn them off |

There are no prebuilt images: build from the `Dockerfile` (`docker compose up -d --build`). The image bundles the Claude Code CLI, whose terms need checking before an image is published.

## What's next

More providers behind the existing interfaces (`studio/contracts.py`): more publishers next to Postiz, more TTS engines. Suggest one in an issue ([CONTRIBUTING.md](CONTRIBUTING.md)).

## Licence

[GNU AGPL-3.0](LICENSE). You can use, change and self-host reel-studio. If you run a modified version as a service for others, you must publish your changes under the same licence.

Bundled third-party tools keep their own terms: Kokoro-FastAPI (Apache-2.0) runs as a separate container, and the Docker image installs the Claude Code CLI at build time under Anthropic's terms.

Postiz (AGPL-3.0) is separate software that you run yourself. reel-studio only calls its public HTTP API. The optional `compose.postiz.yml` only pulls its official, unmodified image (and the databases it needs).
