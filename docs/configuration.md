# Configuration

Three places, each with one job:

| File | Holds | Committed? |
|---|---|---|
| `.env` | Secrets and per-machine values | No. Copy from `.env.example`. |
| `studio.yaml` | Settings for the whole install | Yes |
| `channels/<slug>/channel.yaml` (+ prompts, topics) | One channel's voice, look, slots, budget and pipeline | Yes |

In Docker, `studio.yaml` and `channels/` are mounted read-only at `/app`, so edit them on the host. Channel and topic edits need no restart: the orchestrator reloads `channels/` on every tick and workers reload it before every job. When an edited `channel.yaml` fails to load, the error is logged and that channel keeps its last good config until you fix it. Changes to `studio.yaml` or `.env` still need `docker compose up -d` (or `docker compose restart`). No rebuild needed.

Defaults below are the values shipped in the repo files. "When absent" is what the code uses when a key is left out. Keys marked *(not in the file)* are read by the code but not listed in the shipped file; add them to change the default.

## Environment (`.env`)

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | with `llm.provider: anthropic` | none | Anthropic API key. |
| `ANTHROPIC_AUTH_TOKEN` | alternative to the key | none | Bearer token instead of an API key. |
| `CLAUDE_CODE_OAUTH_TOKEN` | for skill channels | none | Claude subscription token. The setup chat makes it once at the Claude step: `./studio.sh auth claude --create` runs your own `claude setup-token` (one approval in the browser) and saves the token without a paste. The agent workers of a channel whose videos a skill makes need it; with it set, every Claude job uses it and `up` runs no bridge. Without it, `llm.provider: claude-code` uses your own `claude` login on this computer through the bridge. |
| `CLAUDE_BRIDGE_URL` / `CLAUDE_BRIDGE_TOKEN` | *(not in the file)* | set by `studio.sh` | With `claude-code` and no token, `up` (or, before it, the first command that asks Claude, like the setup chat's) starts the Claude bridge on this computer (`studio/claudehost.py`, `.claude-bridge/`, port `STUDIO_CLAUDE_PORT`, default 4032): the stack's Claude jobs run there as `claude -p` with the user's own login (no tools; WebSearch/WebFetch for research). Skill renders on agent workers still need a token or an API key. |
| `LLM_PROVIDER` / `TTS_PROVIDER` | no | `anthropic` / `kokoro` | Pick providers without editing `studio.yaml`. |
| `DATABASE_URL` | yes | `postgresql://studio:change-me@postgres:5432/studio` | Postgres connection. Must be a direct or session-mode connection (see below). |
| `POSTGRES_PASSWORD` | with the bundled Postgres | `change-me` | Password for the bundled `postgres` service. Must match the one in `DATABASE_URL`. |
| `COMPOSE_PROFILES` | no | `db` | `db` starts the bundled Postgres. Empty = use your own. |
| `KOKORO_URL` | no | `http://kokoro:8880` | Kokoro-FastAPI server. |
| `OPENAI_API_KEY` | with `TTS_PROVIDER=openai` | none | Key for the OpenAI-compatible speech API (and `TTS_ALIGN=openai`). |
| `OPENAI_BASE_URL` | no | `https://api.openai.com/v1` | Any OpenAI-compatible server. |
| `OPENAI_TTS_MODEL` | no | `gpt-4o-mini-tts` | Speech model. The voice is the channel's `voice.name` (e.g. `alloy`). |
| `TTS_ALIGN` | no | `auto` | Word timings for `openai` TTS: `auto` (local Whisper if the image has it, else `even`), `whisper`, `openai` (transcription API), `even`. |
| `WHISPER_MODEL` | no | `base` / `whisper-1` | Model for `whisper` / `openai` alignment. |
| `WHISPER_DIR` | no | `<STORAGE_PATH>/models/whisper` | Where local Whisper models are downloaded on first use. |
| `STORAGE_PROVIDER` | no | `local` | `local` or `s3`. Use `s3` when workers run on several machines. |
| `STORAGE_PATH` | no | `/data` | Root folder for the `local` storage provider. |
| `S3_ENDPOINT` | no | empty (AWS) | S3-compatible service URL, e.g. `https://<account_id>.r2.cloudflarestorage.com`. |
| `S3_BUCKET` | with `s3` | none | Bucket name. Create it first. |
| `S3_REGION` | no | `auto` with an endpoint, else `us-east-1` | Bucket region. |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | no | none | Access key. Empty = the standard AWS chain (`AWS_*` variables, `~/.aws`, instance role). |
| `S3_PREFIX` | no | empty | Folder inside the bucket, e.g. `reel-studio/`. |
| `S3_ADDRESSING_STYLE` | no | `path` | `path` (works everywhere) or `virtual`. |
| `PUBLISH_PROVIDER` | no | `direct` | `direct` ([Direct Connect](providers/direct.md); until a channel has an account connected its videos stay in storage), `none` (videos stay in storage) or `fake` (takes a slot, logs, posts nothing). |
| `ACCOUNTS_KEY` | with `direct` | none | Encrypts the Direct Connect token store (`secrets/accounts/` on the data volume). Created by the first `./studio.sh auth youtube-app` (or `meta-app`, `tiktok-app`); back it up with that folder. |
| `YOUTUBE_CLIENT_ID` / `YOUTUBE_CLIENT_SECRET` | for YouTube with `direct` | none | Your own Google OAuth Desktop client, set with `./studio.sh auth youtube-app` ([direct.md](providers/direct.md#youtube)). |
| `META_APP_ID` / `META_APP_SECRET` | for Facebook and Instagram with `direct` | none | Your own Meta app, set with `./studio.sh auth meta-app` ([direct.md](providers/direct.md#meta)). |
| `TIKTOK_CLIENT_KEY` / `TIKTOK_CLIENT_SECRET` | for TikTok with `direct` | none | Your own TikTok app, set with `./studio.sh auth tiktok-app` ([direct.md](providers/direct.md#tiktok)). |
| `SIGNIN_PUBLIC_URL` | to connect accounts with `direct` | none | The tunnel's https address that reaches the sign-in port 4021 (`DASHBOARD_SIGNIN_PORT`); the platforms send the browser back to `<url>/oauth/<app>/callback`. Set with `./studio.sh tunnel set` ([direct.md](providers/direct.md#tunnel)). |
| `DASHBOARD_PUBLIC_URL` | no | none | An https address for the whole dashboard; used for sign-ins when `SIGNIN_PUBLIC_URL` is not set. Prefer the tunnel to port 4021, which keeps the dashboard off the internet. |
| `NOTIFY_PROVIDERS` | no | empty (no messages) | Comma list: `telegram`, `email`. `notify telegram link` adds `telegram`, `unlink` removes it. |
| `TELEGRAM_BOT_TOKEN` | with `telegram` | none | Your own bot's token from @BotFather, set with `./studio.sh auth telegram` (hidden prompt). |
| `TELEGRAM_CHAT_ID` | with `telegram` | none | Chat that gets the messages. Saved by `./studio.sh notify telegram link --start` then `--wait` (open the link, press Start); no id to copy. The pending link is `.studio/telegram-link.json` (mode 600, code hash only, 15 minutes). |
| `SMTP_HOST` | with `email` | none | Mail server. |
| `SMTP_PORT` | no | `587` | Mail server port. |
| `SMTP_USER` / `SMTP_PASSWORD` | no | none | Login. Empty for a server without login. |
| `SMTP_FROM` | no | `SMTP_USER` | Sender address. |
| `SMTP_TLS` | no | `starttls` | `starttls`, `ssl` or `none`. |
| `NOTIFY_EMAIL_TO` | with `email` | none | Recipients, comma-separated. |
| `RENDER_FONT` | no | `/usr/share/fonts/opentype/inter/Inter-Bold.otf` (image) | Bold font for on-screen text. `/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf` is also installed. |
| `STUDIO_CONFIG` | no | `studio.yaml` in the working directory | Path to the settings file. |

An empty value counts as unset, so the default applies. Compose's `${VAR:-default}` and the `${VAR:-default}` expansion in `studio.yaml` both work this way. There are three exceptions. An empty `COMPOSE_PROFILES` means no bundled Postgres. An empty `DATABASE_URL` or `POSTGRES_PASSWORD` stops Compose with an error.

Setup guides: [Direct Connect](providers/direct.md), [S3](providers/s3.md), [notifications](providers/notifications.md).

**Poolers.** Workers use `LISTEN/NOTIFY`, which needs a session that stays open. Transaction-mode poolers break it: Supabase's pooler on port 6543, Neon hostnames with `-pooler`, PgBouncer in `pool_mode = transaction`. Use the direct connection (Supabase port 5432) or a session-mode pooler.

### Not set in `.env`

These are not in `.env.example`. Except for `COMPOSE_PROJECT_NAME`, Compose does not pass them from `.env` to the containers:

| Name | Kind | Default | Meaning |
|---|---|---|---|
| `WITH_WHISPER` | Dockerfile build argument | `0` | `1` adds local Whisper (`faster-whisper`) for word alignment: `docker build --build-arg WITH_WHISPER=1 -t reel-studio:local .` |
| `CLAUDE_CODE_VERSION` | Dockerfile build argument | `2.1.323` | Claude Code CLI version installed in the image. Change the `ARG` line in the `Dockerfile`, or run `docker compose build --build-arg CLAUDE_CODE_VERSION=...` ([upgrading.md](upgrading.md#bumping-the-claude-code-cli)). |
| `STUDIO_HEARTBEAT` | process environment | `/tmp/studio-heartbeat` | File the heartbeat thread touches and `studio health` reads ([architecture.md](architecture.md#health-and-limits)). |
| `LOG_LEVEL` | process environment | `INFO` | Python log level of the `studio` command. To use it in Docker, add it to the `environment:` block in `compose.yaml`. |
| `ANTHROPIC_BASE_URL` | process environment | unset | API base URL for the Anthropic SDK and the `claude` CLI. It is on the CLI's environment allowlist. |
| `STUDIO_LLM_TOKEN` | `setup.sh` input | none | The token or key for `./setup.sh --yes` in scripts. Setup writes it to `.env` as `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`. |
| `COMPOSE_PROJECT_NAME` | Compose | name of the repo folder | Prefix of the volume names, e.g. `reel-studio_studio-data` ([backup.md](backup.md#studio-data-volume)). |

## `studio.yaml`

`${VAR}` and `${VAR:-default}` are expanded from the environment. Never put secrets in this file.

| Key | Default | Meaning |
|---|---|---|
| `database_url` | `${DATABASE_URL}` | Postgres connection. |
| `channels_dir` | `channels` | Folder that holds one sub-folder per channel. |
| `templates_dir` | `templates` | Channel templates for `studio channel new`. |
| `storage.provider` | `${STORAGE_PROVIDER:-local}` | `local` or `s3`. |
| `storage.path` | `${STORAGE_PATH:-/data}` | Root folder for `local` storage. |
| `storage.s3.endpoint` / `bucket` / `region` / `access_key_id` / `secret_access_key` / `prefix` | `${S3_ENDPOINT:-}` and so on | S3 settings, from the `S3_*` variables above. |
| `storage.s3.addressing_style` | `${S3_ADDRESSING_STYLE:-path}` | `path` or `virtual`. |
| `llm.provider` | `anthropic` | `anthropic` (API key), `claude-code` (Claude subscription via `claude -p`; tools and MCP servers off) or `fake` (no key, canned output). |
| `llm.models.write` | `claude-opus-5-5` | Model used by stages with `model: write`. |
| `llm.models.check` | `claude-sonnet-5-5` | Model used by stages with `model: check`. |
| `llm.effort.write` | `high` | Effort level for `write` calls. |
| `llm.effort.check` | `medium` | Effort level for `check` calls. When absent for a model key, effort is `medium`. |
| `llm.prices_usd_per_mtok.<model>` | opus `{input: 4.0, output: 20.0}`, sonnet `{input: 2.0, output: 10.0}` | USD per million tokens, used only for the cost table and budget. Update when prices change; unknown models count as 0. |
| `llm.claude_binary` | `claude` *(not in the file)* | `claude-code` only: the CLI to run, looked up on `PATH`. |
| `llm.timeout_seconds` | `900` *(not in the file)* | `claude-code` only: seconds before a `claude -p` call is killed and retried. |
| `tts.provider` | `kokoro` | `kokoro`, `openai` (any OpenAI-compatible speech API) or `fake` (silent audio with even word timings). |
| `tts.openai.base_url` / `api_key` / `model` | from `OPENAI_*` | Speech API, see [providers/tts.md](providers/tts.md). |
| `tts.openai.instructions` | `""` | Optional speaking-style instructions, sent only when set. |
| `tts.openai.align.provider` / `model` / `download_root` | from `TTS_ALIGN`, `WHISPER_MODEL`, `WHISPER_DIR` | Word-timing alignment. |
| `tts.url` | `${KOKORO_URL:-http://kokoro:8880}` | Kokoro-FastAPI server. |
| `publish.provider` | `${PUBLISH_PROVIDER:-direct}` | `direct`, `none` or `fake`. Slots and platforms are set per channel. |
| `publish.max_attempts` | `8` | Attempts for publish jobs (about an hour of retries), so an outage of the posting service does not lose a video. |
| `publish.provider: direct` | | Direct Connect: posts through the accounts connected with `./studio.sh account connect` ([direct.md](providers/direct.md)). |
| `publish.direct.handoff_minutes` | `360` *(not in the file)* | With `direct`, a post is handed over this long before its time (YouTube and Facebook upload then and publish themselves; Instagram builds its container then and posts at the slot; TikTok uploads at the slot). A channel's own `publish.handoff_minutes` wins. |
| `publish.fake.fail_times` | `0` *(not in the file)* | `fake` publisher only: fail this many times before it succeeds. For tests. |
| `notify.providers` | `${NOTIFY_PROVIDERS:-}` | Comma list: `telegram`, `email`. Empty = no messages. |
| `notify.events` | `[produced, uploaded, problem]` | Which messages are sent: `produced` 🎬 a video is made (sent as the video; over 49 MB a 720p copy, else the cover and a line), `posted` ✅ (`uploaded` is the old name, still accepted), `problem` ⚠️ something needs you. Set with `./studio.sh notify events --made on --posted off --problem on`; a running stack picks it up without a restart. |
| `notify.telegram.bot_token` / `chat_id` | `${TELEGRAM_BOT_TOKEN:-}` / `${TELEGRAM_CHAT_ID:-}` | Telegram bot and chat. |
| `notify.email.host` / `port` / `user` / `password` / `from` / `to` / `tls` | `${SMTP_HOST:-}`, `${SMTP_PORT:-587}`, `${SMTP_USER:-}`, `${SMTP_PASSWORD:-}`, `${SMTP_FROM:-}`, `${NOTIFY_EMAIL_TO:-}`, `${SMTP_TLS:-starttls}` | SMTP settings. |
| `agent.render.gpu` | `false` | `true` only where the agent worker's Chromium has a GPU (not in Docker on a Mac). With `false` the skill is told the browser draws WebGL in software and to render small and scale up. See [Rendering speed](#rendering-speed). |
| `agent.render.browsers` | `1` (`2` with `gpu: true`) | Browsers a skill's renderer may run at once. On the CPU more of them only fight for it: four at 1080x1920 timed out on the first frame. |
| `agent.render.long_side` | `1920` | CPU only: frames are drawn with their long side at most this many pixels (`1280`: 1080x1920 becomes 720x1280), then scaled up to the channel's size with ffmpeg. Measured, smaller frames are not faster in software, so the default draws at full size. |
| `workers.poll_seconds` | `5` | Fallback poll interval. `NOTIFY` usually wakes workers sooner. |
| `workers.job_timeout_minutes` | `30` | A `running` job older than this is reclaimed by the orchestrator. |
| `orchestrator.tick_seconds` | `60` | How often the reconcile loop runs. |
| `limits.daily_budget_usd` | `100` | API key only: no new Claude jobs start once today's API cost, across all channels, reaches this. Subscription use never counts. Channels can add their own limit (`budget.daily_usd`). `./studio.sh budget set --daily N [--channel slug]`, `off` removes it. |
| `limits.plan_usage_percent` | empty (no limit) | Claude subscription only: no new Claude jobs start once this much of the plan is used (any window the CLI reports: 5-hour or weekly), until that window resets. It counts all your use of the account, not only the studio's. `./studio.sh budget set --plan-percent 40`, `off` removes it. |
| `topics.bank_size` | `10` *(not in the file)* | The orchestrator keeps every enabled channel at this many unused topics (the fewest across its formats; a series counts premises). When a channel has fewer, a background refill researches the niche (research younger than three days is reused) and adds just enough ideas. They are stored in the database (`./channels` is read-only in the stack), not in `topics.txt`. A failed refill is retried after an hour; a channel with no unused topic left after a failure sends one `problem` notice a day. `0` turns the refill off. Channels can override it with `topic_bank`. |
| `limits.max_videos_per_day` | none *(not in the file)* | At most this many stories start per day (since local midnight of the server) across all channels and formats. Previews do not count. None = no limit. |

## `channels/<slug>/channel.yaml`

The folder name is the channel's slug (`demo`). The first time the orchestrator sees a channel it copies `enabled` into the database; after that the database flag wins (`studio channel on/off <slug>`).

| Key | Default (demo) | Meaning |
|---|---|---|
| `name` | `Tiny Facts` | Display name. |
| `language` | `en` (same when absent) | The narrator's language. Everything the channel makes follows it, and the voice must speak it. |
| `niche` | none *(not in the file)* | Optional text: what the channel is about. Prompts get it as `{niche}`. |
| `audience` | none *(not in the file)* | Optional text: who the channel is for. Prompts get it as `{audience}`. |
| `look` | none *(not in the file)* | Optional built-in colour set: `midnight`, `ocean`, `ember`, `forest` or `paper`. Fills `video.palette`, `video.accent` and `video.text` where they are not set. See [Looks](#looks). A channel made by its own skill has `look: {colors, skill, source}` instead: see [Videos made by your own skill](#videos-made-by-your-own-skill). |
| `enabled` | `false` (same when absent) | Starting on/off state, used only when the channel is first seen. Later changes go through `studio channel on/off`. |
| `topics_file` | `topics.txt` | One topic per line, relative to the channel folder. The orchestrator starts the next unused one, and once the file runs out, the ideas its refill added (see `topic_bank`). |
| `topic_bank` | `topics.bank_size` (10) *(not in the file)* | Unused topics the stack keeps for this channel. The bank is `topics_file` first, then the ideas the stack's refill added (in the database; `studio topics list` and `studio channel show` show them). `0` = no automatic refill for this channel. A whole number of at least 0. |
| `stories_in_flight` | `1` (same when absent) | How many active stories the channel works on at once (per format with `formats:`). Previews do not count. |
| `max_per_day` | none *(not in the file)* | Channels without `formats:`: at most this many stories start per day, counted from midnight in `publish.timezone`. A whole number of at least 1. None = no limit. |
| `max_per_week` | none *(not in the file)* | Channels without `formats:`: at most this many stories start in any 7 days (rolling). |
| `formats` | none *(not in the file)* | Optional: one channel making `shorts`, `long` or both. See [Formats](#formats). |
| `voice.name` | `am_michael` | TTS voice id (Kokoro voice names, e.g. `af_heart`, `am_michael`). |
| `voice.speed` | `1.1` | Speech speed multiplier. |
| `video.width` | `1080` | Output width in pixels. |
| `video.height` | `1920` | Output height in pixels (9:16). |
| `video.fps` | `30` | Frames per second. |
| `video.max_seconds` | `45` (`60` when absent) | Target maximum length. The writer is asked to fit it, and a longer narration is cut. |
| `video.target_seconds` | absent (about 85% of `max_seconds`) | The length the writer aims for. Prompts get it as `{target_seconds}`; a prompt without that placeholder gets a one-line length target appended when it is set. |
| `video.palette` | `["#0F172A", "#1E3A8A", "#7C3AED", "#0E7490", "#B45309"]` | Background colours for the scenes. |
| `video.accent` | `#FACC15` | Accent colour (hook scene and headline bar). |
| `video.text` | `#FFFFFF` | Text colour. |
| `budget.daily_usd` | none | API key only: this channel's Claude spend per day. Reaching it holds the channel's Claude jobs until tomorrow or until you raise it; `limits.daily_budget_usd` still applies to the whole install. |
| `publish.timezone` | `Europe/London` (`UTC` when absent) | Time zone of the slot times. Must be a known zone name. |
| `publish.slots` | `["10:30", "14:00", "17:00"]` (same when absent) | Local times a video may go out. |
| `publish.days_ahead` | `7` (same when absent) | How many days ahead a video may be scheduled. When every slot in that window is taken, the job waits until one opens. |
| `publish.lead_minutes` | `15` when absent | A slot must be at least this far in the future to be taken. |
| `publish.auto` | `true` when absent | `true`: a finished video is booked into the next free slot. `false` ("Hold for me"): it waits as `ready`, with no time, until `./studio.sh post book` or `post fill`. |
| `publish.days` | every day when absent | The days the channel posts, e.g. `[mon, tue, wed, thu, fri]`; slots on other days are never booked. Set with `channel posting <slug> --days mon,tue,...` (all seven: the key is left out). `channel posting --auto/--hold` sets `publish.auto`; `channel slots` changes `publish.slots` (of a format with `formats:`). `channel create --update` keeps all three (the slots while the pace stays the same). |
| `ending` | none *(not in the file)* | How every video ends: `{kind, line, mode, url}`. `kind`: `follow`, `link`, `product` or `none`; `line`: what the narrator says last (or the card shows), under 140 characters; `mode`: `voice+screen` (said, and shown on an end card) or `screen` (the card only); `url`: for `link`/`product`, added to the post caption and the card. Prompts get it as `{ending}` (empty without one; appended to a prompt that lacks the placeholder). Set with `channel create --ending ... --ending-line ... --ending-mode ... --ending-url ...` or `channel ending <slug>`. Skill-made videos get the card burned in with the captions (captions off: `brief.json` `end_card` asks the skill to draw it). |
| `website` | none *(not in the file)* | `{url, brief, promote}`: the creator's site. `channel website <slug> <url>` reads it (robots.txt and the sitemap first, at most `--pages` pages, public http(s) only) and writes `brief` (`website.md` in the channel folder). With `promote: true` the writers get the brief as `{website}` (appended when a prompt lacks it); `--no-promote` keeps the brief but stops that. `channel create --website URL` only notes the address. |
| `publish.handoff_minutes` | `10` when absent | A booked post stays reel-studio's (`post move`, `unschedule` and the rest can change it) until this long before its time; then it is handed to the publisher, which posts it at the slot. |
| `publish.late_minutes` | `120` when absent | A booked post whose time passed by more than this while the stack was down is given the next free slot instead of going out late. |
| `publish.platforms` | youtube, tiktok, instagram (empty when absent) | List of `{platform, account?, settings?}`. Empty = nothing is posted. |
| `publish.platforms[].platform` | | Platform id: `youtube`, `tiktok`, `instagram`, `facebook`. |
| `publish.platforms[].account` | | Optional: which account to use, when you have several for one platform. |
| `publish.platforms[].settings` | | Optional: per-platform post settings. |
| `review.human` | `false` (same when absent) | A person approves each finished video before it posts. The publish step waits (it checks again daily) and the video shows under Needs you on the dashboard; `./studio.sh story approve <id>` lets it go on, `story redo <id> --notes "..."` writes it again. |
| `review.max_rounds` | `2` (same when absent) | How many times a failed review sends the script back for a rewrite before the story is parked. |
| `series.episodes` | none in demo; `10` from `channel create --format series` (`3` when absent) | Serial channels only, 2 to 60: with `series.bible: true` the episodes per season, else how many episodes the `outline` stage plans for each premise. See [Serial channels](#serial-channels). |
| `telling` | none (`narrator`) | How the videos are told, for every channel: `narrator` (one voice tells it), `dialogue` (the characters talk to each other, each in their own voice, no narrator) or `both` (a narrator sets the scene, the characters speak the key moments). Also allowed in a `formats.<fmt>` block. Order: the format block, the top level, `series.telling`, else `narrator`. Set with `channel create --telling` (`--update` keeps it unless given) or change only this with `channel telling <slug> <style>`. See [How the videos are told](#how-the-videos-are-told). |
| `series.telling` | `narrator` from `channel create --format series` (`narrator` when absent) | Serial channels: how the series is told (same values as `telling`, which wins when both are set). `channel create --format series --telling` and `channel telling` write it here. |
| `series.bible` | `true` from `channel create --format series` (`false` when absent) | Serial channels only: make the channel season by season from approved season bibles. See [Seasons and bibles](#seasons-and-bibles). |
| `pipeline` | see below | Ordered list of stages. |

Quote slot times (`"10:30"`). YAML reads an unquoted `10:30` as the number 630; reel-studio converts it back, but quoting is clearer.

### `pipeline` entries

The pipeline is config: stages run in the order listed, each by a worker of its `role`.

```yaml
pipeline:
  - {stage: script, role: llm, prompt: prompts/writer.md,   model: write}
  - {stage: review, role: llm, prompt: prompts/reviewer.md, model: check, on_fail: script}
  - {stage: voice,  role: tts}
  - {stage: render, role: render}
  - {stage: publish, role: publish}
```

| Field | Meaning |
|---|---|
| `stage` | Stage name, unique in the pipeline. Also the artifact kind (`render` saves `video`). |
| `handler` | What the stage does: `outline`, `script`, `review`, `voice`, `render` or `publish`. Default: the stage name. Lets one handler run twice, e.g. a second gate `{stage: hook_check, handler: review, ...}`. |
| `role` | Which worker pool runs it: `llm`, `tts`, `render` or `publish`; `agent` for a `render` stage with `skill:`. |
| `skill` | `render` only, with `role: agent`: the folder (in the channel folder, holding a `SKILL.md`) of the Claude Code skill that makes the video. See [Videos made by your own skill](#videos-made-by-your-own-skill). |
| `timeout_minutes` | With `skill:`: how long the agent may work on one video. Default 60. |
| `prompt` | Prompt file, relative to the channel folder. Required for `outline`, `script` and `review`. |
| `model` | Key into `llm.models` (`write`, `check`) or a literal model id. Default `write`; `sonnet` for a `render` with `skill:` (any `claude --model` value, e.g. `opus`). |
| `effort` | Optional effort for this stage; default `llm.effort.<model key>`. |
| `on_fail` | Makes the stage a gate: when its result has `passed: false`, the story goes back to this earlier stage, whose prompt gets the gate's notes in `{notes}`. |
| `max_rounds` | For a gate: rewrites before the story is parked. Default `review.max_rounds`. |
| `input` | Artifact kind a `review`, `voice`, `render` or `publish` stage reads the script from. Default `script`. |
| `lines` | For `script`: `[min, max]` lines asked for (`{min_lines}`, `{max_lines}` in the prompt). Default `[4, 8]`. |
| `max_attempts` | Optional: attempts for this stage's jobs. Default 3, or `publish.max_attempts` for `role: publish`. |
| `artifact` | Optional: the artifact kind this stage saves. Default: the stage name (`render` saves `video`). |

A stage is done when its artifact exists and is newer than the previous stage's artifact.

**Prompt placeholders** (`{name}` is replaced; other braces are left alone): `{topic}`, `{max_seconds}`, `{target_seconds}`, `{notes}`, `{script_json}` (the previous draft on a rewrite, or the script for a review), `{min_lines}`, `{max_lines}`, `{niche}`, `{audience}` (empty when not set) and `{format}` (`shorts`, `long`, or empty for a channel without formats). Serial channels also get `{series_title}`, `{premise}`, `{episode}`, `{episodes}`, `{episode_title}`, `{episode_summary}`, `{previously}` (earlier episodes' titles and summaries).

### Formats

One channel can make short vertical videos and long landscape videos from the same topics. Each
block under `formats:` (`shorts`, `long`) is laid over the top-level keys for the stories of that
format:

```yaml
niche: "surprising space facts"
audience: "curious teens and adults"
look: midnight
publish: {timezone: Europe/London}      # shared
formats:
  shorts:
    per_day: 3
    publish: {slots: ["10:00", "14:00", "18:00"], platforms: [{platform: youtube}, {platform: tiktok}]}
    pipeline:
      - {stage: script, role: llm, prompt: prompts/shorts/writer.md, model: write}
      ...
  long:
    per_week: 2
    publish: {slots: ["16:30"], platforms: [{platform: youtube}]}
    pipeline:
      - {stage: script, role: llm, prompt: prompts/long/writer.md, model: write}
      ...
```

| Key in a format block | Meaning |
|---|---|
| `video`, `publish`, `voice`, `budget`, `review` | Merged key by key over the top-level block of the same name. |
| `pipeline` | Replaces the top-level `pipeline` (each format usually has its own prompts). Without one, the top-level `pipeline` is used. |
| `stories_in_flight` | Active stories of this format at once. Default: the top-level value. |
| `per_day` | At most this many stories of this format start per day, counted from midnight in the format's `publish.timezone`. |
| `per_week` | At most this many start in any 7 days (rolling). |

Other keys are an error. Defaults by format, unless the format's own `video:` sets them (the
top-level `video:` size is not used, only its colours):

| Format | Size | fps | `max_seconds` | Script `lines` when a stage sets none |
|---|---|---|---|---|
| `shorts` | 1080x1920 | 30 | 55 | `[4, 7]` |
| `long` | 1920x1080 | 24 | 600 (about 6 to 10 minutes) | `[35, 60]` |

Rules:
- Posting times may not be shared between formats of one channel (each slot holds one post), also
  across time zones. Two formats without `publish.slots` both get the default slots and fail.
- The topic bank is shared. A topic counts as used per format, so one topic can become a short and
  a long video. `stories_in_flight`, `per_day` and `per_week` are counted per format too.
- `max_per_day` / `max_per_week` are for channels without formats; with `formats:` use `per_day` /
  `per_week` in the blocks.
- `planner: serial` channels cannot have formats.
- Limits only hold back new stories in the orchestrator; stories already started finish. With no
  limits set, a channel starts stories as before. Previews (`studio preview`) never count.

`studio channel create <slug> --niche ... --audience ... --look ...` writes such a channel for you
from `templates/niche/` (generic prompts that use `{niche}` and `{audience}`). The new channel
starts disabled. Running it again with the same answers changes nothing; other answers need
`--update`, which rewrites `channel.yaml` (and adds the prompts of a newly added format) but keeps
your prompts and `topics.txt`.

### Looks

`look:` picks a built-in colour set. Explicit `video.palette`, `video.accent` and `video.text` win.
`studio looks preview` draws a sample title card for each.

| Look | Colours |
|---|---|
| `midnight` | deep blues with a yellow accent |
| `ocean` | teal and sea blues with a mint accent |
| `ember` | warm browns and reds with an orange accent |
| `forest` | dark greens with a lime accent |
| `paper` | light paper tones with dark text and a rust accent |

### Videos made by your own skill

Instead of a built-in look, a channel's videos can be made by any [Claude Code skill](https://docs.claude.com/en/docs/claude-code/skills)
you bring: your own folder with a `SKILL.md`, or one from GitHub. reel-studio ships and downloads none
by itself; it only uses the one you give.

```bash
./studio.sh channel create space --niche "space facts" --audience "curious teens" --skill ~/skills/my-look
./studio.sh channel create space ... --skill https://github.com/<owner>/<repo>            # a repo of one skill
./studio.sh channel create space ... --skill 'https://github.com/<owner>/<repo>#skills/neon' --update
./studio.sh channel create space ... --skill https://github.com/<owner>/<repo>/tree/main/skills/neon
./studio.sh channel create space ... --skill https://<owner>.github.io/<repo>/styles/neon/  # a GitHub Pages page
./studio.sh channel create space ... --skill-style neon --update                            # use one style of the skill
./studio.sh channel create space ... --no-skill --update                                    # back to the built-in look
```

A GitHub Pages address (`https://<owner>.github.io/<repo>/...`) means its repo,
`https://github.com/<owner>/<repo>`; the page's last folder (`neon` above) becomes the channel's
`look.style`, which every render tells the skill to use (`--skill-style` sets or changes it).

`./studio.sh` fetches the skill on your computer (it copies the folder, or runs `git clone --depth 1`),
then copies the skill's folder to `channels/<slug>/skill/` (replaced with `--update`; `--update` without
`--skill` keeps it). A folder with `SKILL.md` at its root is used as is; a repo or plugin whose `SKILL.md`
files are in subfolders works when it has exactly one; with several, the error lists them and you pick
one with `URL#subdir` or the path to that subfolder (from a git URL, the one skill named after the
repo is picked without asking). Anything without a `SKILL.md` is refused.

Change it later, on its own, with `channel look` (the channel page's **Visual → Change** runs the same):

```bash
./studio.sh channel look space --look ocean                      # a built-in look (drops the skill)
./studio.sh channel look space --skill ~/skills/neon --skill-style glow
./studio.sh channel look space --skill-style "" --colors paper   # tune the skill's style and caption colours
./studio.sh channel look space --no-skill                        # back to the built-in look
```

Videos already rendering finish in the old look; every video that has not reached its render step yet
uses the new one. The dashboard can't write `channels/` itself (the stack mounts it read-only), so
`./studio.sh up` starts the **channel helper** on your computer (`studio/channelhost.py`, 127.0.0.1:4033,
a token on every request; `STUDIO_CHANNEL_HOST=0` turns it off). It runs only `channel look`, `channel slots`,
`channel posting` and `skills list` for the page.

The channel.yaml then has:

```yaml
look:
  colors: midnight          # the built-in colours still fill video.palette/accent/text (captions, covers)
  skill: skill              # channels/<slug>/skill/
  source: https://github.com/<owner>/<repo>#skills/neon    # what you gave
formats:
  shorts:
    pipeline:
      - ...
      - {stage: render, role: agent, skill: skill}           # optional: model: opus, timeout_minutes: 90
      - {stage: publish, role: publish}
```

The render job runs on an agent worker (`compose.agent.yaml`, the `reel-studio-agent:local` image with
Node, Chromium, ffmpeg and git). `./studio.sh up` and `down` add that file by themselves when a channel
uses a skill, and build the agent image if it is missing. When a channel gets its skill while the stack
already runs (`channel create --skill`, `channel look --skill`, the setup chat or the dashboard's Visual
row), the agent workers start right away, in the background (`.agent-up.log`). `doctor` fails with
"channel X uses a skill but no agent worker is running" until one is up.

One `claude -p` agent gets a fresh work folder with `script.json`, `voice.mp3`, `words.json` (word
times), `brief.json` (channel name, niche, audience, title, width, height, fps, length) and the skill in
`.claude/skills/<name>/`, and is told to make one video exactly as long as the voice, with `voice.mp3`
as its audio, written to `out/final.mp4` and `out/cover.jpg`, asking nothing. ffprobe then checks the
file (it exists, the size, an audio track, length within 0.5 s of the voice). A failed check goes back
to the same agent once with what is wrong; a second failure fails the job with that message. The job
saves `final.mp4`, `cover.jpg` and `post.txt` and sends the same "ready" message as a built-in render.
Its tokens count in costs and against `budget.daily_usd` like other agent jobs. A skill that needs
programs or packages the agent image lacks can install them in its own steps, or you extend
`Dockerfile.agent`.

#### Rendering speed

The agent container has no GPU (Docker on a Mac can't pass one through), so a skill that draws in a
browser with WebGL/3D draws on the CPU, in software (SwiftShader). That works on every computer but
is slow, and too much at once fails: several browsers at full size each wait over 30 s for a frame and
the renderer gives up. So the agent is told how to render here (`agent.render` in `studio.yaml`):
at most `browsers` browsers (default one), frames at most `long_side` px. On an Apple M-series Mac
one browser draws about 1.85 frames a second at 1080x1920, the same as at 720x1280; a second browser
adds about 15%, and three or four at 1080x1920 time out on the first frame. A 50 s video at 30 fps
takes about 14 minutes. A skill that draws in 2D is not affected.

Every browser in the image is the system Chromium (`$CHROME`, `$PLAYWRIGHT_CHROME`,
`$PUPPETEER_EXECUTABLE_PATH`), so no job downloads one. The agent is also told to run a long render in
the background with a log and an exit file and wait for that file, never for the command's name with
`pgrep` (which finds the waiting command itself and never ends).

#### The GPU render helper

A skill whose renderer reel-studio knows (today: `lemo-opuscar`, list in
`studio/gpuhost/renderers.py`) draws its frames on the computer's graphics chip instead: the same 50 s
video takes under a minute on an M-series Mac. `./studio.sh up` does it by itself when a channel uses
such a skill:

1. It checks for `python3` and `curl`, and for what the renderer needs (`git`, `node`, `npm`, `npx`,
   `ffmpeg`), then clones the renderer into `.gpu-render/renderers/<name>` (sparse, shallow) and
   installs its packages and browser.
2. It launches that renderer's browser the way it renders and reads which GPU WebGL got. SwiftShader,
   llvmpipe or any other software renderer means no: skill videos stay on the CPU.
3. It starts the helper (`python3 -m studio.gpuhost serve`, standard library only, listening on
   127.0.0.1:4031 with a token in `.gpu-render/token`) and gives the agent workers its address
   (`GPU_RENDER_URL`, `GPU_RENDER_TOKEN`). Docker Desktop forwards `host.docker.internal` to it.
4. After the stack is up it checks that the agent workers reach it (`gpu-render check`). If they
   don't, the workers are recreated without it.

Each line it prints says which way it went (`GPU helper: on ...` or `GPU helper: not used (...)`).
When it is on, the agent is told to write the film as usual and render it with
`gpu-render <skill> <film folder> --fps --size --workers 2 --out <file> --repo <its checkout>` (and to
render on the CPU if that fails). `gpu-render` sends the film folder (web pages, without `out/`,
`node_modules/` and `.git/`) to the helper, which unpacks it into a fresh folder (files and folders
only, nothing outside it), switches its checkout to the agent's commit of the renderer, runs the
renderer's own fixed command on it, one render at a time, and sends back the video. Claude itself
never runs on your computer: the only thing from the agent that runs here is the film, inside the
browser, which keeps its own sandbox. `./studio.sh down` stops the helper.

Where it works:

| Computer | Docker | How the helper is reached | GPU backend the probe tries |
|---|---|---|---|
| Mac (Apple Silicon or Intel) | Docker Desktop | `host.docker.internal` -> the Mac's 127.0.0.1 | Metal (tested on an Apple M6) |
| Windows, with reel-studio in WSL2 | Docker Desktop | `host.docker.internal` -> Windows' 127.0.0.1 -> WSL2's localhost forwarding | the browser's default, Vulkan, then desktop GL: in WSL2 these run on Mesa's D3D12 driver, i.e. the Windows GPU |
| Linux desktop | Docker Engine | `host.docker.internal` (`host-gateway`) -> the default bridge's gateway, where the helper listens (only this computer and its containers have that address) | the browser's default, Vulkan, desktop GL, then GLES |
| Linux | Docker Desktop | as on the Mac | as on Linux |
| A server without a graphics chip | any | | none: the probe reports SwiftShader or llvmpipe, so the CPU |

Only the Mac row has been tried. On the others every step is checked as it happens: the probe
must report a hardware GPU for some backend, and the agent workers must reach the helper, or
skill videos render on the CPU and `up` says why. If a firewall blocks the containers (on Linux,
`ufw` drops traffic from Docker networks to the host by default), allow the port from them, for
example `sudo ufw allow from 172.16.0.0/12 to any port 4031 proto tcp`. In WSL2 without localhost
forwarding, turn on `networkingMode=mirrored` in `.wslconfig`. `STUDIO_GPU_BIND` overrides the
address the helper listens on.
`STUDIO_GPU_HELPER=0 ./studio.sh up` turns it off; `STUDIO_GPU_PORT` moves it. Its log is
`.gpu-render/server.log`.

### Captions

Every video has word-by-word captions unless the channel switches them off (owner decision
2026-12-02):

```yaml
captions: true            # the default; false: no captions (top level, or in a formats.<format> block)
```

- Built-in look: the renderer draws them as before (2-4 words, the spoken word in the accent colour,
  the speaker's name above dialogue lines). `captions: false` leaves them out.
- Videos made by your own skill: the skill is told not to draw captions or subtitles and to keep the
  bottom of the frame free (`brief.json` `captions.keep_clear_from_y`). After its `out/final.mp4`
  passes the check, reel-studio burns the captions in with ffmpeg + libass from `words.json`
  (`studio/render/captions.py`): same chunks, highlight and speaker name, the font of the channel's
  `language` (Hebrew and Arabic read right to left), colours from `video.text`, `accent` and
  `palette`. 9:16: the text's bottom edge sits at 1480 of 1920 px, 120 px in from each side, clear of
  the Reels/Shorts/TikTok buttons and caption; 16:9: a lower third 9 % above the bottom. The cover
  and the audio are left as they are; the video is re-encoded to H.264. If the burn fails, the video
  fails (no video goes out without captions); a timeout is retried, other errors are not. With `captions: false` the skill hears nothing about
  captions and nothing is burned.

### Serial channels

```yaml
series:
  episodes: 4          # how many episodes the outline plans
  telling: narrator    # narrator | dialogue | both
pipeline:
  - {stage: outline, role: llm, prompt: prompts/outline.md, model: write}
  - {stage: script,  role: llm, prompt: prompts/writer.md,  model: write, lines: [5, 8]}
  ...
```

`studio channel create <slug> --niche "..." --audience "..." --format series --episodes 4` writes such a channel (prompts from `templates/niche/prompts/series/`, `--per-day` episodes a day); `topics generate` then asks for series premises.

Each topic is a series premise. The `outline` stage of the first story asks for `{series_title, logline, episodes: [{title, summary}]}`, then queues one story per later episode (they skip the LLM call and reuse the plan). Episode *n* is posted only after episode *n-1* has its slot; if an earlier episode failed or was parked, later ones fail with a note saying so.

### Seasons and bibles

A channel made with `channel create --format series` has `series.bible: true`: it is made season by season, and `series.episodes` (2 to 60, default 10) is the episodes per season. Each season has a bible in `channels/<slug>/seasons/<NN>/`: `bible.json` (the source) and `bible.md` (the same for people to read). A bible holds the premise, a small cast (each with a name, a look that is drawn the same way every time, and a want), the places, the season's rules, and arcs of about five episodes with every episode's beats and cliffhanger. Claude writes it from `prompts/series/bible.md`, the research brief and the topic bank; a person reads it and approves it before any episode of that season is made.

```sh
./studio.sh season draft <slug> [--premise "..."] [--episodes N]   # write the next season
./studio.sh season draft <slug> --continue                     # the story goes on, same cast
./studio.sh season draft <slug> --reference channels/<slug>/seasons/other-bible.md
./studio.sh season revise <slug> --notes "..."                 # rewrite it while it is not approved
./studio.sh season approve <slug>                              # then its episodes are made, in order
./studio.sh season show <slug> [N]  /  ./studio.sh season list <slug>
```

Without `--premise` Claude picks the strongest premise from the research and the topic bank. A `--reference` file (`.md`, `.json` or `.txt`) must be inside the repo; copy an outside file into `channels/<slug>/seasons/` first. Seasons are approved in order, and an approved bible is never rewritten: draft the next season instead.

### How the videos are told

Every channel picks its narration style (`telling`; a series keeps it as `series.telling`). In a Reel or long video told in `dialogue` or `both` there is no bible: the writer invents two or three named characters for that one video, keeps their names the same in every line and puts one in each line's `speaker` (`Narrator` too, with `both`). Each character gets a voice of the TTS provider picked from their name, the same one every time and never the narrator's. The writer and reviewer prompts of every template (Reels, long videos, the `facts`, `longform` and `serial` templates) carry `{telling}{cast_voices}` at the end of one line: for a narrator channel both are empty, so its prompts are exactly as before; for `dialogue` or `both` they add how the video is told and the voices the characters are given. A prompt copied before this (no `{telling}`) gets the same block appended. Change a channel's style without re-answering anything:

```sh
./studio.sh channel telling space dialogue     # or narrator, both; without a style it prints the current one
```

It edits only that key of `channels/<slug>/channel.yaml` (a series: `series.telling`), runs on your machine (the stack mounts `channels/` read-only), and new scripts follow it.

#### A series

`series.telling` is part of a series' style. With `narrator` (the default) one narrator, the channel's `voice.name`, reads every line, as before. With `dialogue` or `both` every script line has a `speaker`: a cast member's name from the season bible, or `Narrator` (only with `both`). Each cast member in the bible has a `voice`, a Kokoro voice picked by the bible writer to fit their age, sex and character, different for everyone and never the narrator's; an unknown, missing or repeated voice is swapped for a free one when the bible is written. A narrated series writes `""` for every voice, and bibles written before voices still load. The series prompts get `{telling}` (how the series is told) and `{cast_voices}` (the speakers a line may use); `prompts/series/bible.md` also gets `{voices}` (the voices to pick from). The reviewer fails a line whose speaker is not allowed, a narrator line in a dialogue episode, and names or stage directions inside `say`.

```sh
./studio.sh channel create tales --niche "..." --audience "..." --format series --telling dialogue
```

### Language

`language` in `channel.yaml` (a code such as `en` or `he`, or `he-IL`; `studio channel create --language he`) is the language of everything the viewer hears or reads. Every prompt is told it:

- The writer, reviewer, outline and bible prompts in `templates/` write `say`, `screen`, the title, caption, hashtags and the bible in that language, the way native speakers talk (Hebrew: modern spoken Israeli Hebrew, not translated English). Numbers in `say` are written as words in that language. The word counts in the prompts are for English; for another language the model keeps the same seconds at that language's pace (Hebrew about 2.3 words per second, so about 0.85 to 0.9 times the English counts).
- Topic research searches in that language too and looks at what is trending for its audience (Israel for Hebrew); topics, reasons and the brief come back in that language.
- The built-in renderer draws right-to-left languages (Hebrew, Arabic, Persian, Urdu) right to left: headlines laid out by libraqm (bundled with Pillow), caption words running from right to left with the highlight on the spoken word, and the progress bar filling from the right. Hebrew uses the bundled Heebo Bold (OFL, `studio/render/assets/`); Arabic-script languages use DejaVu Sans Bold. A script written in Hebrew or Arabic letters is drawn this way even when `language` is not set.
- `RENDER_FONT_<CODE>` (for example `RENDER_FONT_HE=/path/Font-Bold.ttf`) overrides the font of one language; `RENDER_FONT` stays the font of everything else. Code that draws text (such as the caption burner) gets the font with `studio.render.fonts.font_for(language)`.
- The voice has to speak it. Kokoro, the free voice, speaks English only, so `channel create`, `channel edit` and `channel on` refuse it (and its voice ids) for any other language, and `doctor` fails for such a channel that is switched on (it warns for one that is off). Setup asks "What language should the narrator speak?" before topics and the sample; `channel create --voice-later` lets it save the channel before the voice step.
- Changing `language` with `channel edit` also needs a voice that speaks it, moves a default ending line to the new language and drops the old topic research.

### Templates

`templates/<name>/` holds channel folders to copy: `studio channel new <slug> --from <name>` (or `./studio.sh channel new ...` on the host) copies one to `channels/<slug>`, switched off. `templates_dir` in `studio.yaml` (default `templates`) sets where they are.
