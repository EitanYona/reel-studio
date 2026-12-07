# Build contracts (shared by the five work packages)

Read with [build-redesign.md](build-redesign.md) (the what and why) and
[scheduler-build.md](scheduler-build.md) (already built: `studio/scheduler.py`, `studio/cli_posts.py`,
migration 008). Five work packages (WP) build at the same time **in the same checkout**. They own
separate files; this page fixes everything they share. Written 2026-12-05.

## Ground rules for every WP

- **Don't commit, push, stash, reset or switch branches.** Other agents are editing the same checkout.
- **Edit only your own files** (listed per WP). Shared files you may touch, only with small `Edit`
  insertions (never rewrite or reformat them): `studio/cli.py` (one import + one `add_parsers` line),
  `studio/cli_common.py` (`TRANSPORTS` entries), `studio/stages.py` (WP2 and WP4 only, small isolated
  insertions), `AGENTS.md` (rows in the "Common tasks" table), `docs/configuration.md` (rows for
  your keys). `docs/cli.md` is regenerated at the end by the integrator; your tests may fail
  `tests/test_cli_transport.py` until then; that's expected, don't fix it by hand.
- **CLI first** (AGENTS.md): every action is a `./studio.sh` command with `--json`
  (`{"ok": true, ...}` or `{"ok": false, "error", "hint"}`); screens call the commands or the same
  Python functions. Writes that change the schedule or post something take `--dry-run` and `--by`.
- **Secrets**: never read, print or edit `.env` by hand. Secrets go in through hidden prompts
  (`auth …`, using `studio/envfile.py` like `cli_setup.cmd_auth`), never through a page or JSON.
- **Save tokens**: `python3 ~/.claude/tools/codemap.py <file>` or `grep -n` before reading a large
  file; read only the lines you need.
- **Tests**: Python 3.12 is not on the host. Run tests in the image with your own throwaway Postgres
  (pick your WP's port below):
  ```sh
  docker run -d --rm --name rs-pg-<wp> -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=studio_test -p 127.0.0.1:<port>:5432 postgres:16
  docker run --rm --user 0 --network host -v "$PWD":/src -w /src -e PYTHONDONTWRITEBYTECODE=1 \
    -e TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:<port>/studio_test -e STUDIO_TELEMETRY=0 \
    --entrypoint sh reel-studio:local -c "pip install -q pytest 'moto[s3]' >/dev/null 2>&1; python -m pytest -q -p no:cacheprovider tests/<yours>"
  docker stop rs-pg-<wp>
  ```
  Ports: WP1 55441, WP2 55442, WP3 55443, WP4 55444, WP5 55445. Run your own tests plus any existing
  test file that covers code you changed. Don't touch the user's running stack
  (`reel-studio-*` containers, Postiz) and don't run `./studio.sh up/down`.
- **No live calls** to YouTube, Meta, TikTok, Telegram, Anthropic or ElevenLabs in tests: use
  `httpx.MockTransport` or the existing fakes.
- **Migrations** are add-only, `if not exists` (see `tests/test_migrations.py`). Numbers: 009 = WP5,
  010 = WP4. Nobody else adds one.
- **Copy**: short, plain, dry (RoccoGuide voice): say what happened and the one thing to do.
- Finish with a report: files added/changed, commands added, tests run and their result, what is not
  done or not verified.

## WP1: setup chat redesign (`studio/onboard/**`)

Owns: `studio/onboard/**` (server.py, actions.py, fake.py, static/*), `tests/test_onboard*.py`,
`docs/onboarding.md`. Builds the `Onboarding` board (steps 01–14, 02b/02c, 10b/11b, 12b, Rocco in
motion, confetti, phone preview, "Finish later") plus "Adding another channel" (`?mode=channel`).
Calls the commands below; until they exist, its fake mode (`python3 -m studio.onboard --fake`)
returns the documented JSON so the UI can be built and tested.

## WP2: channel CLI and Claude (`studio/channelgen.py`, `studio/cli_channels.py`, `studio/cli_setup.py`, …)

Owns: `studio/channelgen.py`, `studio/cli_channels.py`, `studio/cli_setup.py`, `studio/topics.py`,
`studio/skills.py`, new `studio/website.py`, new `studio/cli_idea.py`, `studio/providers/llm_*.py`,
`templates/**` (prompts), `studio/render/**` (end card), `studio/config.py`, tests for these.

| Command | JSON |
|---|---|
| `channel create … --ending follow\|link\|product\|none --ending-line TEXT --ending-mode voice+screen\|screen --ending-url URL --website URL --no-promote` | as today |
| `channel ending <slug> [same --ending* flags]` | `{ending: {kind, line, mode, url}}` |
| `channel website <slug> <url> [--pages 6] [--no-promote]` | `{pages_read, brief_file, summary: {topic, audience, tone, avoid, promote: [..], links: [..]}, suggested_ending: {kind, line, url}}` |
| `channel parse --text TEXT` | `{niche, audience, tone, avoid, language, idea, read_as: "true history stories · for grown-ups · …"}` |
| `idea refine --text TEXT --style clearer\|shorter\|punchier\|detail\|spelling` | `{text}` |
| `idea chat --turns JSON` (list of `{role: user\|claude, text}`) | `{reply, draft, suggestions}` (`draft` null until Claude proposes one; `suggestions`: 0 or 2-4 short answers) |
| `channel slots <slug> [--add HH:MM]… [--remove HH:MM]… [--set "10:30,14:00"]` | `{slots, timezone}` |
| `channel posting <slug> (--auto\|--hold) [--days mon,tue,…]` | `{auto, days}` (writes `publish.auto`, `publish.days`; `scheduler`/`slots` must honour `days`) |
| `skills list` | `{skills: [{name, path, description}]}` |
| `channel skill-check <src> [--format shorts]` | `{ok, checks: [{name, ok, detail, fix}]}` |
| `topics sample …` (existing) | adds `rows[].role` (`hook, picture, who, rehook, how, turn, cliffhanger, payoff, loop`) and `checks: {hook_s, rehooks: [s], longest_gap_s, ending: cliffhanger\|payoff_loop\|none, ok}` |
| `auth key` (existing) | checks the key with `GET /v1/models?limit=1` (Bearer) **before** saving; a refused key → error with Anthropic's text, nothing saved |
| `auth claude-code` (new, replaces capturing `claude setup-token`) | `{signed_in, detail}`: is the user's own `claude` login usable; reel-studio never reads or stores a Claude token (owner decision 2026-12-05) |

`channel.yaml` keys: `ending: {kind, line, mode, url}`, `website: {url, brief, promote}`,
`publish.auto`, `publish.days`. Prompts get `{ending}` and `{website}` (empty when unset; appended to
prompts that lack the placeholder, like `{telling}`). The render adds the end card for `mode` with
screen; the caption gets the link.

## WP3: Telegram (`studio/cli_notify.py`, `studio/notify.py`, `studio/providers/notify_telegram.py`)

Owns those plus a new `studio/telegram_link.py` and `tests/test_notify*.py`.

| Command | JSON |
|---|---|
| `auth telegram` (existing) | bot token only now; `--chat-id` optional |
| `notify telegram link --start` | `{url, qr_svg, bot, expires_at}` (one-time code, hashed in `.studio/telegram-link.json`, 15 min) |
| `notify telegram link --wait [--timeout 600]` | `{linked: true, chat}` once the matching `/start` arrives (long polling `getUpdates`, `deleteWebhook` first) |
| `notify telegram unlink` | `{linked: false}` |
| `notify events [--made on\|off] [--posted on\|off] [--problem on\|off]` | `{events: {made, posted, problem}}` (maps to `produced`, `uploaded`/`posted`, `problem`) |
| `notify status` | `{telegram: {linked, chat, bot}, events}` (never the token) |
| `notify test` | `{sent: true}` |

Videos over 49 MB: send a 720p copy that fits, else the cover and a line.

## WP4: dashboard (`studio/dashboard/**`)

Owns: `studio/dashboard/**`, new `studio/needs.py`, new `studio/cli_floor.py`, migration
`010_ui.sql`, `studio/cli_posts.py` (to add post commands below), `tests/test_dashboard*.py`,
`tests/test_needs.py`, `docs/dashboard.md`. Builds Floor, FloorTabs (Needs you, Up next, Table), Main
(calendar Month/Week/Day, filters, saved views, drag to move, free slots), PostPanel (side peek,
player, cover picker, captions), Publishing (channel page), Connections (settings shell; account rows
come from WP5's commands), Clicks (cards and menus), Phone (list view under 600 px), RoccoGuide
rules, first-visit welcome + Getting started, in the Notion-like minimalist style (canvas note:
warm charcoal monochrome, colour only in small pastel tags, Geist + Newsreader for page titles, 1px
borders, no shadows).

| Command | JSON |
|---|---|
| `needs list` | `{needs: [{kind, title, what, channel, post_id?, story_id?, actions: [{label, command}]}]}` |
| `video list [--stage] [--channel] [--since]` | `{videos: [{id, title, channel, stage, post_time, goes_to, length_s, cost}]}` |
| `topics move <slug> <idea> --to N` | `{order}` |
| `story approve <id>` / `story redo <id> --notes` / `story stop <id>` | `{…, spent_usd}` for stop |
| `budget set --daily USD [--channel slug]` | `{daily_usd}` |
| `post frames <post> [--count 6]`, `post cover <post> (--frame S \| --file PATH)`, `post caption <post> [--platform] --text` | as named |
| `view save <name> --filters JSON`, `view list`, `view delete <name>` | |

The page becomes read-write: keep 127.0.0.1, refuse non-localhost `Host`, per-run token on every
write (`X-Studio-Token`, like `studio/onboard/server.py`). The server mounts WP5's routes: any request
under `/oauth/` or `/api/accounts` goes to `studio.connect.web.handle(method, path, query, body,
token_ok) -> (status, headers, body)` when `studio.connect.web` imports; otherwise 404.

## WP5: Direct Connect (`studio/connect/**`)

Owns: `studio/connect/**` (accounts, encrypted token store, OAuth with PKCE, `youtube.py`,
`meta.py` (Facebook Pages + Instagram via Facebook Login), `tiktok.py`, `web.py`),
`studio/providers/publish_direct.py`, `studio/providers/__init__.py` (register `direct`),
migration `009_accounts.sql` (accounts, channel_accounts, oauth_pending, post_targets),
new `studio/cli_accounts.py`, `tests/test_connect*.py`, `docs/providers/direct.md`.
Self-hosted, one creator: **each user brings their own developer app per platform** (owner
2026-12-05); no hosted server. TikTok stays private-only until the user's own app is audited (owner:
fine).

| Command | JSON |
|---|---|
| `auth youtube-app` / `auth meta-app` / `auth tiktok-app` | hidden prompts for client id/secret → `.env`; `{saved}` |
| `account list` | `{accounts: [{id, platform, handle, kind, status, expires_at, channels: [..]}]}` |
| `account connect <platform> [--channel slug] [--no-browser]` | `{url, pending}` then, when finished, `{candidates: [..]}` or `{account}` |
| `account pick <pending> <remote_id>` | `{account}` |
| `account assign <id> <slug>… [--include-booked]`, `account unassign <id> <slug>` | `{channels}` |
| `account pause <id>` / `account resume <id>` / `account reconnect <id>` / `account disconnect <id> --yes` | `{account}` (disconnect reports how many booked posts stop going there) |

`publish.provider: direct` publishes through the connected accounts: YouTube upload as private +
`publishAt` and `thumbnails.set`; Facebook Reels with `scheduled_publish_time` and `/thumbnails`;
Instagram Reels via resumable upload, container built early, `media_publish` at the slot, cover by
`thumb_offset` (or `cover_url` when S3 storage gives a public URL); TikTok Direct Post via
`creator_info` + FILE_UPLOAD, `video_cover_timestamp_ms`. Per-platform results go in `post_targets`.
Postiz stays selectable (`publish.provider: postiz`) until the owner removes it.
