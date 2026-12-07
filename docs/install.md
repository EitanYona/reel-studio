# Install

reel-studio runs as a Docker Compose stack on one machine. `./setup.sh` (or `./studio.sh init`, `auth`, `up`) writes the config, builds the image and starts everything.

## No prebuilt images

There are no prebuilt images to pull. You build the image yourself from the `Dockerfile` with `docker compose up -d --build`. `./setup.sh` runs that command for you.

The reason is that the image bundles the Claude Code CLI, which is installed at build time under Anthropic's terms. Those terms must be checked before anyone publishes an image to a registry.

## Requirements

| Need | Details |
|---|---|
| Docker | Docker Engine 20.10 or newer, running. The classic builder works too. [Setup installs and starts it](#what-setup-installs). |
| Compose v2 | The `docker compose` command, not the old `docker-compose`. Setup installs it too. |
| Disk | About 4 GB for the image and Kokoro's voice model, plus room for your videos. |
| CPU | A normal CPU. No GPU is needed: Kokoro and ffmpeg run on the CPU. |
| Memory | The memory caps in `compose.yaml` add up to about 10 GB. They are ceilings, not reservations. Kokoro alone may use up to 3 GB. |
| A Claude login (optional) | A Claude Pro or Max subscription token, or an Anthropic API key. To try the stack without either, use `--llm fake`. |

## What setup installs

`./setup.sh` (the browser chat and `--terminal` alike) first runs `scripts/install-deps.sh`: what is missing is installed and started, without a yes/no question, and only with the vendor's own installer.

| | Linux (and WSL) | macOS |
|---|---|---|
| Docker + Compose v2 | `https://get.docker.com`, then the service is started | Docker Desktop's `.dmg` from `desktop.docker.com`, copied to Applications and opened |
| Claude Code | `https://claude.ai/install.sh` | `https://claude.ai/install.sh` |

A few steps are yours, and setup says when:

- **sudo password** (Linux, not as root): asked once in the terminal.
- **Docker Desktop's first launch** (Mac): accept Docker's terms in its window, and give your Mac password if it asks. Setup waits up to 10 minutes (`STUDIO_DOCKER_WAIT`). Docker Desktop is free for personal use and small companies; check [Docker's terms](https://docs.docker.com/subscription/desktop-license/) for yours.
- **WSL with Docker Desktop on Windows**: turn on *Settings › Resources › WSL integration* for your distro. Setup does not install a second Docker next to it.

On Linux, a user who is not root is added to the `docker` group (which gives root-level access to the machine). Setup carries on by itself; log out and in once so that other terminals can use Docker.

If an install fails, setup prints the command to run by hand. Without a terminal (an agent starting `./setup.sh --gui`) no password can be asked, so the chat shows that command instead. `STUDIO_SKIP_INSTALL=1` only checks and installs nothing.

## Setup

```sh
git clone <this repo> reel-studio && cd reel-studio
./setup.sh
```

`setup.sh` is a guided wrapper over `./studio.sh`. It [installs what is missing](#what-setup-installs), asks the questions below, then runs `./studio.sh init` (which generates every password and URL) and `./studio.sh auth ...` for each secret. At the end it starts the stack and sets up your first channel, so the first video starts during setup. Choose with the arrow keys and Enter, or press an option's number. The first option is the default. Long steps show a spinner; their full output goes to `.setup-logs/`.

**Connecting Claude.** With a Claude subscription and Claude Code installed on this machine, pick *Use my Claude Code*: setup runs `./studio.sh auth claude --create` in the Terminal, which runs your own `claude setup-token`. You approve once in the browser, and the token is saved in `.env` without a copy or paste (the terminal shows it as `sk-ant-oat01-…`). That one sign-in covers every channel, including channels whose videos your own skill makes. Without Claude Code here (or if you prefer), run `claude setup-token` wherever you use Claude Code and paste the token into `./studio.sh auth claude`. The prompt shows a dot for each character so you can see the paste arrived. Press Enter once to finish. A token wrapped over two lines is fine, and a value with the wrong prefix (an API key where a token belongs) is refused and asked again.

Esc (or the left arrow) goes back one question, in the menus and in the typed answers; the screen is redrawn from there. Ctrl-C quits.

| # | Question | Answers | What it runs |
|---|---|---|---|
| 0 | `reel-studio is already set up here` (asked only when there is a `.env`) | keep it and add only what is missing; add publishing, storage or alerts only; change Claude, voice or database (passwords and keys are kept) | `init`, the optional questions, or `init --force` |
| 0b | What language should the narrator speak? | English (default), Hebrew, another language (type its code: `es`, `de`, `pt-BR`) | `channel create --language ...`; topics, scripts, captions and the voice choices below follow it. When the channel's description is written in Hebrew, it is asked again with Hebrew preselected |
| 1 | Which Claude | subscription (default), Anthropic API key, skip for now (canned scripts) | `init --llm ...` |
| 2 | Voice | English: Kokoro, bundled and free (default), ElevenLabs, or OpenAI-compatible TTS. Any other language: ElevenLabs (default) or OpenAI-compatible TTS, because Kokoro speaks English only. ElevenLabs connects like Claude: setup opens the ElevenLabs key page in your browser, you sign in, create a key and click Copy, and setup picks it up from the clipboard by itself, saves it and clears the clipboard (Enter lets you paste it instead; ElevenLabs bills the voice minutes to your account). OpenAI-compatible asks for a base URL and a key | `init --tts kokoro\|elevenlabs\|openai`, then `auth elevenlabs` or `auth openai` (through `--from-env`). See [providers/tts.md](providers/tts.md). |
| 3 | Database | bundled Postgres (default), your own | `init` (or `init --database-url URL`) |
| 4 | Connect Claude | sign in with the browser (automatic) or paste a token; for an API key, paste it | `auth claude` or `auth key` (through `--from-env`, never on the command line) |
| 5 | Post videos through Postiz? | If yes: run Postiz on this machine too? Then the Postiz API key, which you can add later. | `publish connect [--bundled]`, then `auth postiz` |
| 6 | Store videos in an S3 bucket? | If yes: endpoint, bucket, region, access key id, secret key | `auth s3` |
| 7 | Telegram message when a video is ready? | If yes: chat id, bot token | `auth telegram --chat-id ID` |
| 8 | Start reel-studio now? | yes (default), no | `./studio.sh up` in the background (builds, starts, waits for `doctor`) |
| 9 | Add another channel? (asked only when you already have channels besides `demo`) | add a new channel, keep what you have | |
| 10 | In a few words, what is the channel about? | free text, e.g. "surprising space facts" | `channel create --niche ...` |
| 11 | Your idea | in your own words: how the videos should feel, what a viewer should get, channels or videos you like (Enter skips it). Topic ideas, the research and every script follow it | `channel create --idea ...` |
| 12 | Who is it for? | free text (default "curious adults") | `--audience ...` |
| 13 | A series, or standalone Reels? | standalone Reels (default): each video stands on its own. A series: one story told over episodes, posted in order | `--format series` |
| 14 | Which videos? How often? | Reels / Shorts (default), Reels and long videos, long videos only; Reels a day 1, 2, 3 (default), 5; long videos a week 1, 2 (default), 3. A series: episodes in a season 6, 10 (default), 20, 30, episodes a day 1 (default), 2, 3. Then, for every channel, how each video (or the story) is told: a narrator (default), the characters talking to each other (each with their own voice, no narrator; Reels invent two or three characters per video), or both. Change it later with `./studio.sh channel telling <slug> <style>` | `--format shorts\|both\|long`, `--per-day N`, `--per-week N`, `--episodes N`, `--telling narrator\|dialogue\|both` |
| 14b | Which narrator voice? | up to 12 voices of your voice provider (for ElevenLabs: the voices in your account), or the default | `voices list`, then `channel create --voice ID` |
| 15 | How should the videos look? | a built-in look (setup draws a sample of each into `previews/looks/` and opens them on macOS) or a Claude skill you pick | `channel create --look ...` or `--skill ...` |
| 16 | Your first 3 topics: keep these, swap one, or show 3 others | after the research (below); each idea comes with one line on why it works | `topics propose`, then `topics add` |
| 16b | A series only: which idea is season 1, write it from an existing bible?, then *Approve it*, *Change something* or *Write another one* | the 3 ideas; no reference, a season bible of one of your channels, or a bible file on this computer (Tab completes); your notes in your own words | `season draft --premise ... [--reference FILE]`, `season revise --notes ...`, `season approve` |
| 17 | Which topic should Claude write a sample script for? | one of the 3 (a series skips it: the sample is episode one of the season) | `topics sample` |
| 18 | Start making videos now? | yes (default), no | `channel on <name>` |

Questions 5 to 7 are optional, and `--yes` skips them.

Questions 9 to 15 are asked while the stack starts in the background, so you don't wait for it. The time zone comes from this computer, and the channel's ID (its folder, `channels/<id>/`) is made from question 10. When the stack is up, setup creates the channel (`channel create`) and Claude searches the web for what is trending in the niche now (`topics research`, usually a few minutes): news and stories from the last thirty days, what is taking off on YouTube Shorts, TikTok and Reels, rising searches, busy Reddit threads, coming anniversaries, each with its date and link. It also notes what gets watched and what is overdone. Setup shows the top three trends. It writes `channels/<id>/research.md`. With a Claude subscription the research uses Claude Code's WebSearch and WebFetch tools; with an API key, Anthropic's web search tool. If it fails or takes longer than four minutes, the brief is written from Claude's own knowledge. From that research Claude proposes 3 topics, at least two of them riding a current trend, each with one line on why it works (question 16; `topics propose`). You keep them, swap one, or ask for 3 others. Then setup adds 7 more from the same research, so the channel starts with 10 topics. From then on the stack keeps 10 unused topics in the bank: when it runs low, Claude looks up what is trending again (research less than three days old is reused) and adds new ideas ([configuration.md](configuration.md), `topic_bank`). Then Claude writes a sample script for one of them (`topics sample`, saved as `channels/<id>/sample-script.md`) with the channel's own writer prompt. Every video is written that way: a hook that opens on a problem or a surprise, one concrete picture, the turn, and a payoff that loops back to the start, with no call to action. A series is made season by season, and each season has a bible first: the premise, the cast (names, looks, what each wants), the places, the season's rules, and arcs of about five episodes with every episode's beats and cliffhanger. When the characters talk, the bible also gives each of them a voice of their own, different from the narrator's, and every line of an episode says who speaks it. Claude writes it from the idea you pick, the research and, if you choose one, a reference bible: one of your seasons, or any bible file, whose cast, world, tone and structure it builds on. The bible opens in another window (`channels/<id>/seasons/01/bible.md`). You approve it, tell Claude what to change, or ask for another one. No episode is made before it is approved, and the episodes then follow it in order. When a season ends you get a message, and `./studio.sh season draft <id> --continue` writes the next season from the last one. Question 18 follows. On yes it runs `channel on` and the first video starts right away. Without Postiz, finished videos are kept and you fetch them with `./studio.sh export`. `--yes` skips the channel questions; make a channel by hand as in [First video](#first-video). Email notifications are not asked about: set the `SMTP_*` values in `.env` by hand ([providers/notifications.md](providers/notifications.md)).

You can also skip `setup.sh` and run the same steps yourself:

```sh
./studio.sh init                 # writes .env (mode 600), tells you which secrets are missing
./studio.sh auth claude --create # sign in once in the browser; the token is saved for you
./studio.sh up                   # build, start, wait for doctor
```

`init` never changes or prints a value that is already in `.env`; it only adds missing keys (unless `--force`). Every command takes `--json`; the full list is in [cli.md](cli.md).

Pasting a secret: `./studio.sh auth ...` reads it through a hidden prompt. You may paste a token that has been wrapped over several lines. Press Enter once to finish. Spaces, quotes and a leading `#` are removed. `auth claude` refuses anything that is not a whole subscription token (`sk-ant-oat01-...`), such as an API key or a token that lost its first line, and asks again; nothing is saved until it is right. A channel whose videos a skill makes needs this token even when you signed in with the browser: the skill runs `claude` inside the agent workers, which your own login can't reach. Setup asks for it on the skill screen, and it stays in `.env` across restarts. It refuses to read from a pipe; scripts use `--from-env VAR`.

To create a subscription token, run this on any machine where you are logged in to Claude Code:

```sh
claude setup-token
```

### What is generated and what you paste

| Generated by `./studio.sh init` / `publish connect --bundled` | Pasted by you (`./studio.sh auth ...`) |
|---|---|
| `POSTGRES_PASSWORD` (48 random hex characters) | `CLAUDE_CODE_OAUTH_TOKEN` (`auth claude`) or `ANTHROPIC_API_KEY` (`auth key`) |
| `DATABASE_URL` for the bundled Postgres | `DATABASE_URL`, if you use your own Postgres (`init --database-url`) |
| `COMPOSE_PROFILES`, `LLM_PROVIDER`, `TTS_PROVIDER`, `PUBLISH_PROVIDER` | The OpenAI-compatible TTS key and base URL (`auth openai`) |
| `postiz.env`: `POSTIZ_JWT_SECRET`, `POSTIZ_DB_PASSWORD`, `POSTIZ_PUBLIC_URL` | `POSTIZ_API_KEY`, and `POSTIZ_URL` when Postiz runs somewhere else (`auth postiz`) |
| `POSTIZ_URL=http://host.docker.internal:4007/api` when Postiz runs on this machine | `S3_*` (`auth s3`) and `TELEGRAM_*` (`auth telegram`) |

`.env` and `postiz.env` are written with mode `600`, so only you can read them. Neither file is committed to git. `./studio.sh auth status` shows which secrets are set (never their values).

### Options

| Option | Effect |
|---|---|
| `--llm claude-code\|anthropic\|fake` | Skips the Claude question. |
| `--tts kokoro\|elevenlabs\|openai\|fake` | Skips the voice question. |
| `--language CODE` | The videos' language (`en`, `he`, ...); skips the language question. With `--yes` the default is `en`. |
| `--publish none\|fake\|postiz` | Sets `PUBLISH_PROVIDER`. The default is `none`. |
| `--database-url URL` | Uses your own Postgres and skips the database question. |
| `--yes`, `-y` | Accepts every default and skips the optional questions. Without `--llm`, the default is `claude-code`, so it still needs a token from `STUDIO_LLM_TOKEN` or from a paste. |
| `--services` | Asks only the optional questions (Postiz, S3, Telegram) and keeps the rest of `.env`. |
| `--no-start` | Writes `.env` without starting the stack. |
| `--force` | Replaces the provider choices in an existing `.env` (the database password and pasted keys are kept). |

For scripts and CI, set `STUDIO_LLM_TOKEN` (the token or the key) and, for `--tts openai` or `--tts elevenlabs`, `STUDIO_TTS_KEY` in the environment:

```sh
./setup.sh --llm fake --yes                                   # no key: canned scripts, real voice and video
STUDIO_LLM_TOKEN=sk-ant-oat... ./setup.sh --llm claude-code --yes
STUDIO_LLM_TOKEN=... STUDIO_TTS_KEY=... ./setup.sh --llm claude-code --tts elevenlabs --language he --yes
```

Run `./setup.sh` again at any time to change your choices, or use `./studio.sh auth ...` for a single secret. After a secret changes, `./studio.sh auth` recreates the running containers for you (`docker compose up -d`).

## First start

The first start builds the image and pulls Kokoro, which takes a few minutes. Kokoro then needs a minute or two to load its model. Its healthcheck allows up to 120 seconds before it counts failures. `worker-tts` waits until Kokoro is healthy.

`./studio.sh up` runs `studio doctor` every 5 seconds for up to 5 minutes, then prints the `OK` and `FAIL` lines (each FAIL with a `fix:` line). Run it again yourself at any time:

```sh
./studio.sh doctor
```

## First video

If you answered the channel questions in `./setup.sh` and said yes to *Start making videos now?*, the first video is already being made: `./studio.sh status` shows it.

Otherwise nothing is made until you switch a channel on. The demo channel (`channels/demo`) ships with `enabled: false`. To make a channel by hand, give it topics, look at one video, then switch it on:

```sh
./studio.sh looks list                                   # pick a look (./studio.sh looks preview renders samples)
./studio.sh channel create space --niche "surprising space facts" --audience "curious teens and adults"
# a series instead: add --format series --episodes 4 --per-day 1 (each topic is a story told in 4 episodes, posted in order)
./studio.sh topics propose space --add                    # find what is trending, then 3 ideas with a reason each
./studio.sh topics sample space "Why Saturn has rings"   # how a script for one would sound
./studio.sh topics generate space --count 20             # or: ./studio.sh topics add space "Why Saturn has rings"
./studio.sh preview space                                # one video, never posted: previews/space-<id>.mp4
./studio.sh channel on space
./studio.sh status
```

Channel and topic changes need no restart. To try the demo instead: `./studio.sh channel on demo`. To start one topic right away: `./studio.sh story add demo "Why octopuses have three hearts"`. Worker logs: `docker compose logs -f worker-llm worker-tts worker-render worker-publish`.

## Where files land

| What | Where |
|---|---|
| Videos, audio and scripts | The `studio-data` volume, under `stories/<id>/<kind>/<version>/`. A finished video is `stories/<id>/video/<version>/final.mp4`, with `cover.jpg` next to it. With `STORAGE_PROVIDER=s3` the same keys are in the bucket, under `S3_PREFIX`. |
| Stories, jobs, posts, costs | Postgres (the `postgres-data` volume when you use the bundled database) |
| Secrets | `.env`, and `postiz.env` if you use it |
| Settings | `studio.yaml`, `channels/` and `templates/`, mounted read-only |

To copy the finished videos to the host:

```sh
docker compose cp orchestrator:/data/stories ./out
```

## `./studio.sh`

`./studio.sh <command>` runs any `studio` command in the reel-studio image; [cli.md](cli.md) lists them all. Commands that need no database (`init`, `auth`, `help`, `looks`, `channel create|new|templates|show`, `topics add|list`, `publish connect`) run with a plain `docker run` as your user, with the repo mounted, so they work before `.env` exists and write files on the host. `topics generate|research|propose|sample` and `export` run in the stack's environment as your user, with `channels/` and `previews/` writable. Everything else runs like `docker compose run --rm orchestrator <command>`. `up`, `down` and `detect` run on the host. The image is built first if it is missing.

```sh
./studio.sh status
./studio.sh detect --json
```

## Troubleshooting

### `doctor` FAIL lines

| Line | Fix |
|---|---|
| `FAIL  settings: settings file not found: ...` | Run the command from the repo folder, or fix `STUDIO_CONFIG`. |
| `FAIL  database: database_url is empty: set DATABASE_URL` | Run `./studio.sh init`. |
| `FAIL  database: ... connection refused` / `... password authentication failed` | Bundled Postgres: check `docker compose ps postgres`. The password in `DATABASE_URL` must match `POSTGRES_PASSWORD`. Postgres sets that password only when its volume is first created, so changing it later in `.env` does not change the database. |
| ``FAIL  llm: set CLAUDE_CODE_OAUTH_TOKEN in .env (create it with `claude setup-token`)`` | `./studio.sh auth claude`. |
| `FAIL  llm: no ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN in the environment` | `./studio.sh auth key`. |
| `FAIL  llm: 'claude' not found on PATH (install Claude Code)` | This happens only outside Docker. Install Claude Code, or set `llm.claude_binary`. |
| `FAIL  tts: kokoro unreachable at http://kokoro:8880: ...` | Kokoro is still loading. Wait until `docker compose ps kokoro` shows `healthy`. See also [providers/tts.md](providers/tts.md). |
| `WARN  memory: 0.6 GB free of 7.7 GB in Docker`, or a story fails with `voice: kokoro unreachable at http://kokoro:8880: Server disconnected without sending a response.` | Docker ran out of memory and the kernel killed Kokoro in the middle of a line (`docker inspect` shows a restart, `OOMKilled` stays false because the whole Docker VM was short). Each stack runs its own Kokoro of about 1 GB, plus about 0.6 GB while it speaks. Stop stacks you do not need (`docker compose ls`) or give Docker more memory, then retry the story. |
| `FAIL  storage: ...` (`bucket ... does not exist`, `access denied`, `no S3 credentials`) | See [providers/s3.md](providers/s3.md). |
| `FAIL  publish: postiz url is not set` / `postiz api key is not set` / `postiz unreachable at ...` | See [providers/postiz.md](providers/postiz.md). |
| `FAIL  notify: telegram not configured: ...` / `email not configured: ...` | See [providers/notifications.md](providers/notifications.md). |
| `FAIL  font: RENDER_FONT points to a missing file: ...` | Remove `RENDER_FONT` from `.env` to use the font in the image. |
| `FAIL  ffmpeg: ffmpeg/ffprobe not on PATH` | This happens only outside Docker. Install ffmpeg. |

After you edit `.env`, run `docker compose up -d`. That recreates the containers with the new values. `docker compose restart` keeps the old environment. `./studio.sh doctor` starts a fresh container that reads the current `.env`, so it can pass while the running services still use the old values.

### Kokoro is slow on the first start

Pulling the image and loading the model takes a few minutes the first time. Until Kokoro is ready, `worker-tts` does not start, and `doctor` reports `tts` as FAIL. Check its progress with:

```sh
docker compose ps kokoro
docker compose logs -f kokoro
```

### Transaction pooler warning

```
! this looks like a transaction pooler; workers need a DIRECT/session connection (LISTEN/NOTIFY)
```

`./studio.sh init` prints this when your `DATABASE_URL` contains `:6543/`, `-pooler.` or `pgbouncer`. Workers use `LISTEN/NOTIFY`, which needs a session that stays open. Use the direct connection (for Supabase, port 5432) or a session-mode pooler.

### Health

`docker compose ps` shows each service as `healthy` or `unhealthy`. A studio service is unhealthy when its heartbeat is older than 90 seconds, which usually means it cannot reach the database. Docker only marks the service: it does not restart it. Details are in [architecture.md](architecture.md#health-and-limits).

## Next

- [upgrading.md](upgrading.md): updating to a new version
- [backup.md](backup.md): what to back up and how to restore it
- [configuration.md](configuration.md): every setting and its default
- [providers/](providers/README.md): LLM, TTS, storage, publishing and notification guides

## The studio image

Setup downloads a ready-made image (`ghcr.io/eitanyona/reel-studio`, built by GitHub for every commit on `main`) instead of building it, and starts the download as soon as it opens. It builds on your computer when there is no image for your code (you changed it, or you are not on `main`), when you use a Claude token (the published image has no Claude Code in it), or with `STUDIO_BUILD=1`.
