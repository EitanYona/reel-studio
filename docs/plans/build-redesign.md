# Build plan: the redesigned reel-studio

Source design: the Claude Design canvas "Scheduler UX"
(https://claude.ai/artifact/Y9tun5WyQGCHyzkhx3iifW). Boards read for this plan: `Onboarding`, `Main`
(publishing calendar), `PostPanel`, `Floor`, `FloorTabs`, `Connections`, `ConnectFlow`, `Publishing`
(channel page), `Clicks`, `RoccoGuide`, `Phone`. Written 2026-12-05 against `main` at `451b8da`.

## As built (2026-12-05)

Built in one pass by five work packages ([build-contracts.md](build-contracts.md)), then joined. All
tested against fakes and mocked platform answers only; nothing ran against real YouTube, Meta, TikTok,
Telegram, Anthropic or the real `claude` binary yet.

- **Setup chat** (`studio/onboard/**`): the one-question-per-screen board, `?mode=channel` for another
  channel, "Finish later". Claude: opens a Terminal for `claude` sign-in; no token is read or stored.
- **Channel CLI and Claude**: `channel ending|website|parse|slots|posting`, `idea refine|chat`,
  `skills list`, `channel skill-check`, `auth key` checked with Anthropic before saving,
  `auth claude-code`. A host-side Claude bridge (`studio/claudehost.py`, started by `up`) runs the
  user's own `claude -p` for LLM jobs. `setup.sh` no longer captures `claude setup-token`.
- **Telegram**: `notify telegram link --start|--wait`, `unlink`, `events`, `status`, `test`; QR in pure
  Python; videos over 49 MB go as a smaller copy.
- **Dashboard**: read-write (local Host, per-run token + cookie + Origin on every POST), Floor, Needs
  you, calendar, post side peek (cover, captions), channel page, Connections, phone list.
  Commands: `needs list`, `video list`, `topics move`, `story approve|redo|stop`, `budget set`,
  `view save|list|delete`, `post frames|cover|caption`. Up next order feeds the orchestrator.
- **Direct Connect** (`publish.provider: direct`): `auth youtube-app|meta-app|tiktok-app`,
  `account list|connect|finish|pick|assign|unassign|pause|resume|reconnect|disconnect`; encrypted
  token store (stdlib); per-platform `post_targets`; hands off 6 h early, each platform posts at the
  slot. Per-platform captions from the post panel reach it.

Still open:
- Skill renders on agent workers still need `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` (the
  bridge carries LLM jobs only).
- `post retry` / `post skip` (Needs-you buttons say "no command yet").
- `budget set`, `channel slots|posting` from the dashboard: compose mounts `studio.yaml` and
  `channels/` read-only, so the page shows the terminal command instead.
- The old scheduler: covers and per-platform captions are stored locally, not pushed to the old scheduler.
- The schedule skill sits in `docs/plans/schedule-skill/`; move it to `.claude/skills/schedule/`.

Decisions this plan builds on (made while designing):

- **Audience: self-hosted, one creator running their own channels** (owner, 2026-12-05). No hosted
  reel-studio server: each user brings their own developer app on each platform and their own Telegram
  bot, set up once through guided `./studio.sh auth …` steps. This settles Open questions 1 and 15.

- The user's own Claude Code video skill comes first; built-in looks are the fallback.
- Narrator: free Kokoro, or a voice designed for the user with ElevenLabs (their own account).
- Publishing becomes our own: direct connections to YouTube, Instagram, Facebook and TikTok. The old scheduler goes.
- A channel is a series or standalone videos.
- Every video ends with a call to action set once per channel.
- A website can be added so Rocco learns what the channel promotes.
- A new channel reuses the accounts already connected.

Every rule in `AGENTS.md` still holds: each thing the new screens can do is a `./studio.sh` command
first (with `--json`), and the screens call those commands. Secrets never pass through a browser page
or a chat; OAuth sign-in happens on the platform's own page.

---

## 1. Build order

Smallest shippable slice first. Each phase ends in something a user can run, and nothing in a later
phase is needed to ship an earlier one.

| Phase | Ships | Depends on | Size |
|---|---|---|---|
| **0. Groundwork** | Migration `008`, dashboard write API with a per-run token, `post`/`account`/`view` CLI skeletons, design tokens (Geist, Newsreader, charcoal palette) shared by the setup chat and the dashboard | none | S |
| **1. Setup chat, redesigned** | One question per screen, stage rail (Claude, Channel, Video, Voice, Story, Go live), live phone preview, Rocco in motion and confetti, plan card, skill-first video step with skill check, API-key Terminal path with plain-language errors, "Finish later" | 0 (tokens only) | M |
| **2. Ending (CTA) and website** | `--ending*` and `--website` on `channel create`, `channel website`, writer/reviewer prompts get the ending and the site brief, end card in the render, link in captions; onboarding steps 03 (website field) and 4b | 1 for the screens; the CLI half can ship alone | M |
| **3. Channel description helpers** | `idea refine` (Rephrase: clearer, shorter, punchier, more detail, fix spelling, undo) and the "Work it out with Claude" side chat | 1 | S |
| **4. ElevenLabs narrator in the chat** | Steps 07 to 09: choose narrator, key in the Terminal, describe, three takes, three more, keep one. The CLI already has it all (`auth elevenlabs`, `voices design`, `voices save`) | 1 | S |
| **5. Story model sample** | Steps 10/10b/11/11b: series vs standalone first story, sample with each line's job (Hook, The picture, Who and how much, Rehook, How it worked, The turn, Cliffhanger / Payoff + Loop), timestamps and the checks panel | 1 | S |
| **5b. Updates on Telegram** | Step 12b: three switches (🎬 video made, ✅ posted, ⚠️ needs you), QR code + `t.me` deep link, the page waits for Start; `notify` commands; Telegram row in Settings. Uses the events that exist today (`produced`, `uploaded`, `problem`); ✅ moves to "really live" in phase 8 and ⚠️ to the Needs-you cases in phase 7 | 1 | S |
| **6. Dashboard reskin + Factory floor tabs (read-only)** | New shell (sidebar: Factory floor, Publishing calendar, Connections, Channels), Lines board, Needs you, Up next, Table, top figures, log, Rocco says, first-visit welcome and Getting started list | 0 | M |
| **7. Dashboard actions** | Every button on Floor/FloorTabs/Clicks that changes something: approve, redo, retry render, skip, stop, reorder ideas, add idea, find more, turn line on, raise budget | 6 | M |
| **8. Our own scheduler** | Post time and platforms become ours (`posts` + `post_targets`), a `poster` loop that posts at the slot, the old scheduler kept as one backend that is told "post now". Hold-for-me, Ready no slot, move, unschedule, post now, book, fill free slots. **Every one of these is a `./studio.sh post …` command with `--json` first, so the user's Claude Code can run the schedule by talking to the studio (§2.8)** | 0 | L |
| **9. Publishing calendar + post side peek** | Month/Week/Day, filters, saved views, drag to move, free slots, "+ N more", day card, post peek with player, caption per platform, cover picker | 8 | L |
| **10. Direct Connect: YouTube** | OAuth on Google's page, channel picker, upload, thumbnail, scheduled publish; Connections page and the 6-step connect flow | 8 | M |
| **11. Direct Connect: Facebook Pages + Instagram** | Meta OAuth, Page and IG account pickers, Reels publishing, covers, 60-day reconnect | 10 (shared connect flow) | L |
| **12. Direct Connect: TikTok** | Content Posting API, creator info, privacy rules, audit | 10 | M |
| **13. The old scheduler removal** | The old scheduler backend off by default, then deleted; migration of `publish.platforms` | 10 to 12 | S |
| **14. Adding another channel** | "+ New channel" opens the setup chat in channel mode: no Claude, keys or Docker steps; Go live shows the accounts already connected, ticked | 1, 10 | S |
| **15. Phone list view** | The calendar as a day list under 600 px | 9 | S |

Phases 1 to 5b need no new outside integration beyond the Telegram Bot API that `notify_telegram.py` already uses, and can ship as one release ("the new setup"). Phases
6 and 7 are the second release. Phase 8 is the hinge: once our database owns post times, the calendar
and every Direct Connect platform plug into it one at a time, and the old scheduler can stay as a backend until the
last platform lands.

---

## 2. Screen by screen

Legend: **Exists** = in the repo today. **New** = to build. **Backend/CLI** = what the screen needs
underneath.

### 2.1 Setup chat (`Onboarding.dc.html`)

Today: `studio/onboard/` serves a chat at :4019 (`server.py`, `static/chat.js`, `actions.py`). Rocco
asks one question at a time in a scrolling chat; the steps are `hello, connect, about, audience,
language, format, telling, length, pace, post, look, voice, ideas, bible, sample, done`. Every step
runs a real `./studio.sh` command through `actions.build()`. Secrets go through `key_in_terminal`
(AppleScript opens Terminal with `auth <which>`), and `claude_login` runs `claude setup-token` in a
pty.

| Screen | Exists | New | Backend/CLI |
|---|---|---|---|
| 01 Hello | Hello step, `detect` (Docker, Claude Code, disk) | One screen per stage with the rail; Rocco pops in, waves, hops every few seconds (3 nested CSS layers: enter, hop, sway; shadow follows the jump; still under `prefers-reduced-motion`); the three check marks under the button | none (`detect` already returns them) |
| 02 Connect Claude | `claude_login` (captures `claude setup-token`), `key_in_terminal which=anthropic` | Two cards: "Use my Claude Code" (the user's own login; if `claude` is not signed in, the page says to run `claude` in a Terminal and log in, then waits) and "Use an API key" | Remove `claude_login` and `auth claude`'s token path; new `auth claude-code --check --json` runs `claude -p` with a one-word prompt on the host and reports signed in or not, without reading any token; LLM jobs for this mode run on the host agent worker |
| 02b/02c API key | `auth key` hidden prompt | The page waits and moves on by itself; a bad key shows Anthropic's error verbatim (`invalid x-api-key`) and "Nothing was saved" | `auth check --json` must return the provider's error text and a `retry` hint; `auth key` re-prompts in the same Terminal on a refused key (today it saves first and checks after: change it to check, then save) |
| 03 Your channel | `about`, `audience`, `language` as separate questions | One free-text box (topic, audience, tone, avoid); "I read it as" summary chips with "Fix that"; Rephrase row; website field | `channel parse --text … --json` (new: Claude splits the box into niche, audience, tone, avoid, language); `idea refine` (phase 3); `channel website` (phase 2) |
| 03 side chat "Work it out with Claude" | none | A drawer chat with Claude that ends in "Use this" | `idea chat --json` (new): stateless, the page sends the turns, Claude replies with one question or a draft |
| 04 The plan | `format`, `pace`, `post`, `telling` steps | One card with defaults: Format (Series/Standalone), Episodes, Per day, Told by, Posts to | none (all are `channel create` flags) |
| 4b How every video ends | none | Four choices with the line the narrator would say; Voice + on screen / On screen only; Write your own line; Rocco's pick from the website | `--ending` flags (phase 2) |
| 05 Your video skill | `local_skills`, `skill_check`, looks | Skill first: found skills as cards, paste a folder or GitHub link, built-in looks under "No skill yet?" | `skills list --json` as a real CLI command (today `local_skills` is a host-side function in `actions.py`) |
| 06 Skill connected | `skill_check` only resolves the source | Four checks: SKILL.md readable, agent workers, format 9:16 under 60 s, "follows the folder" | `channel skill check <src> --format shorts --json` returns each check with `ok` and `fix`. **Conflict:** today `--skill` copies the skill into `channels/<slug>/skill/`; the design says edits to the folder reach the next video. Needs `--skill-link` (symlink or path reference) or a change in wording. See Open questions |
| 07 The voice | `voice` step with Kokoro samples | Two cards: ElevenLabs (paid, any language) and Kokoro (free, English only); the tip for non-English | none |
| 08 ElevenLabs key | `key_in_terminal which=elevenlabs` | Three numbered steps, "Bring it to front", auto-advance | `auth elevenlabs` already checks the key |
| 09 Make the narrator | `voices design`, `voices save` | Describe → three takes with players → "Three more takes" → keep one | `voices design --json` already returns previews; keep the generated text short to save credits |
| 10 First story (series) | `propose`, `season_draft` | Three cards from research + "Three others" + write your own | `topics propose --count 3` (exists) |
| 10b First videos (standalone) | `propose`, `topics_add` | Tick several, "More ideas", "Queued 3 videos, 1 day" | `topics propose`, `topics add` (exist) |
| 11/11b The sample | `topics sample` + `sample_rows` (beat, say, screen, time) | Each line tagged with its job, timeline bar, checks panel (hook under 4 s, rehooks, longest gap, ending type, story model) | `topics sample --json` returns `role` per line (`hook`, `picture`, `who`, `rehook`, `how`, `turn`, `cliffhanger`, `payoff`, `loop`) and a `checks` object computed in Python from the line timings, so the screen does no story logic |
| 12 Go live | The old scheduler steps | Account rows with Connect per platform (opens the connect flow, §2.7); "Skip for now" | `account connect <platform> --json` (phase 10+). Until then this step shows the old scheduler as today |
| 12b Updates on Telegram | `auth telegram` asks for a BotFather token **and** a chat id typed by hand; `notify.events` already has `produced`, `uploaded`, `problem`; `providers/notify_telegram.py` sends text and video | Optional screen after Go live: three On/Off switches, a QR code and an "Open Telegram" link, "Waiting for Start…", a preview of the three messages; Skip / Continue. No chat id to copy | `notify telegram link --start --json` → `{url, expires_at}` (the page draws the QR locally from `url`); `notify telegram link --wait --json` long-polls until the matching `/start` and saves the chat id; `notify events --made on --posted on --problem on --json`; `notify test --json`. The bot token question is open (§3.12, Open question 15) |
| 13 Congrats | `done` step | Confetti burst from behind Rocco every 5 s, "What you built", the next three moments (now, in ~12 min, first post) | `status --json` gives the first story's ETA and first slot |
| 14 First visit | none | Welcome banner once; episode one moving through Script, Voice, Video, Your review; Getting started (1 of 4); Coming up | dashboard (phase 6); first-visit flag in `ui_state` |
| Adding another channel | `channel create` works for a second channel | **Not drawn on the canvas.** Build it as the setup chat started with `?mode=channel`: skips hello checks, Claude and keys; Go live lists connected accounts with the new channel ticked | `account list --json`, `account assign <account> <slug>` |

Rocco poses: the redrawn PNGs are already in the working tree (`studio/onboard/static/rocco-*.png`,
`studio/dashboard/static/rocco-*.png`, uncommitted). The motion is CSS only.

### 2.2 Factory floor (`Floor.dc.html`, `FloorTabs.dc.html`, part of `Clicks.dc.html`)

Today: `studio/dashboard/` (port 4020) is a **view-only** page: top bar, the Lines grid (Up next,
Making, Ready, Scheduled, Posted 24 h), factory log, video drawer with the timeline, script and
player. Data comes from `status.overview()`.

| Part | Exists | New | Backend/CLI |
|---|---|---|---|
| Shell | Single page | Sidebar (Factory floor, Publishing calendar, Connections, Channels list with status flags, + New channel), ⌘K search, Notion-style tokens | `status --json` adds `channels[].flags` (signed out, off, out of ideas) |
| Top figures | Autopilot, spend, needs-you counts | Autopilot "2 of 3 lines on", Made today "5 of 6", Spend today "$3.40 of $10", Needs you; each opens its list | `status --json` adds `made_today`, `planned_today`, `spend_today`, `budget_today` |
| Rocco says | `roccoSays()` | Same idea, new voice rules from RoccoGuide (what happened + the one thing to do) | none |
| Lines board | Exists | Restyle; a channel that is off shows "Turn on" | `channel on` (exists) |
| Needs you tab | Issues box (counts only) | One card per case, each with its fix buttons: account signed out, post failed on one platform, held for review, season plan ready, render failed twice, spend limit, Claude limit, out of ideas; empty state | `needs list --json` (new): one source for all cases, each with `kind`, `what`, `actions[]` (an action is a CLI command). Commands behind the buttons: `account reconnect`, `post retry/skip`, `story approve/redo` (new review gate), `season approve` (exists), `story retry/skip/stop`, `budget set` (new), `auth key`, `topics generate` / `topics add` |
| Up next tab | `ideaRow()` in the drawer | Per-line queue, drag to reorder, add an idea, "Find more", series episodes keep order, Rocco/You source tag | `topics move <slug> <id> --to N`, `topics next <slug> <id>` (new); `topics add` with `source=user` |
| Table tab | none | Every video: title, channel, stage, post time, goes to, length, cost; filters and sort; row opens the side peek | `video list --json --stage --channel --since` (new; reads the same queries as `status`) |
| Card on click (Clicks board) | Drawer | Small card next to the item with Open; Read the script, Stop making it (says money spent), Book / Other time / Hold for a ready video | `story stop <id> --json` returns `spent_usd`; `post book` (phase 8) |
| Log | Exists | Each line opens its subject (video, post, account, budget) | events carry `ref_kind`, `ref_id` |
| Status dots | workers, Kokoro, the old scheduler | "The old scheduler" becomes "Publisher"; a red dot opens a card with the cause and `./studio.sh doctor` | `doctor --json` (exists) |

New pipeline gate for "Held for your review": a channel setting `review.human: true` adds an
`approve` stage after render. The stage waits (job status `waiting`) until `story approve <id>` or
`story redo <id> --notes …`.

### 2.3 Publishing calendar (`Main.dc.html`, `Clicks.dc.html`, `Phone.dc.html`)

Today: nothing. Slots are computed in `studio/slots.py`, a post row is written by the `publish` stage
(`stages.publish` → `_take_slot` → `Publisher.publish`), and the old scheduler holds the schedule.

| Part | New | Backend/CLI |
|---|---|---|
| Views | Calendar, By status, Table; Month/Week/Day; Today, ‹ › | `post list --from --to --json` returns posts **and** free slots (`kind: free`) for the range |
| Filters | Channel, Channel type (Shorts, Long, Series), Platform, Status (Scheduled, Live, Failed, Waiting for account, Ready no slot), When, More (series/episode, video skill, made by Rocco or you); chips with ×, "7 of 23 posts" | same command with `--channel --type --platform --status`; filters applied in SQL |
| Saved views | "Save as view"; Views menu (Problems only, This week, Instagram + Channel) | `view save <name> --filters JSON`, `view list`, `view delete` (new table `saved_views`) |
| Banners | Reconnect (account signed out, N posts waiting), Failed post | from `needs list` |
| Ready, no slot | Count chip; table of finished videos with no time | `post list --status ready` |
| Fill free slots | Books every ready video into the next free slots | `post fill [<slug>] --json` |
| Drag to move | Drops to the channel's first posting time that day, else the next free one; refuses days the channel doesn't post; toast with Undo | `post move <id> --day YYYY-MM-DD` / `--at ISO`; `publish.days` (new, e.g. `[mon,tue,…]`) |
| Move… dialog | Next three free times, or pick day/time | `post move <id> --next 3 --json` lists candidates without moving |
| Free slot card | Pick a ready video, Book it / Keep free | `post book <story_id> --at ISO` |
| "+ N more", day number | Day list with free times and "Fill" | `post list --day` |
| Live post card | Links per platform, Copy links, no Move | `post_targets.url` |
| Failed post card | Platform's error word for word, Retry (only if it can work), Skip; Reconnect when the account is signed out | `post retry <id> --platform ig`, `post skip <id> --platform ig` |
| Right-click menu | Open, Move to (M), Post now, Watch, Copy link, Unschedule | `post now <id>` (asks first in the UI), `post unschedule <id>` (back to Ready, video kept) |
| Phone | Day list view | same data |
| Sync line | "Synced with the old scheduler 1 min ago" → "Publisher · last post 10:30" | `publish status --json` |

### 2.4 Post side peek (`PostPanel.dc.html`)

| Part | Exists | New | Backend/CLI |
|---|---|---|---|
| Properties | Video drawer shows slot, platforms, caption | Status (e.g. "Failed on 1 of 3"), Channel, Season/episode, Post time with zone, Posts to with per-platform state, Video (length, size, Download), Made (time and stages) | `post show <id> --json` |
| Player | `/media/<id>/…` | Player with cover overlay, Replace video | `post video <id> --file PATH` (new; re-runs nothing, swaps `final.mp4`) |
| Cover picker | Render writes `cover.jpg` (`stages._cover_from_video`) | Strip of frames (0:03, 0:21, …), "+" to upload; used on YouTube, Instagram, Facebook; TikTok takes a frame time only | `post cover <id> --frame 3.0` or `--file PATH`; writes `cover.jpg` and `cover.json {source, frame_s}`; `post frames <id> --count 6 --json` extracts candidates with ffmpeg |
| Platform error | none | Error text verbatim + what Retry will do | `post_targets.error` |
| Caption | `post.txt` | One caption for all; open a platform to override (YouTube title and privacy, Instagram own caption and share to feed, Facebook Page) | `post caption <id> [--platform yt] --text … / --title … / --privacy public` stored in `post_targets.settings` |
| Footer | none | Move to…, Post now, Unschedule; "Edits save as you type"; event line (made, live, failed) | the `post` commands above |
| Keys | Esc closes | ↑/↓ step to the previous or next post; Open as full page (`#/post/<id>`) | none |

### 2.5 Channel page (`Publishing.dc.html`)

| Part | Exists | New | Backend/CLI |
|---|---|---|---|
| Header properties | `channel show` | Line state and pace, Posts to (accounts, with signed-out mark, + Add), Posting times with zone, Plans ahead, Finished videos: Schedule automatically / Hold for me | `channel show --json` adds accounts |
| Where it posts | `publish.platforms` | Per-account switch that stops posting there without disconnecting | `account assign/unassign <account> <slug>`, `channel_accounts.enabled` |
| Posting times | `publish.slots` | Chips with ×, + Add time | `channel slots <slug> --add 10:30 --remove 14:00 --json` (new; writes `channel.yaml`) |
| When finished | always schedules | Auto vs Hold | `channel posting <slug> --auto/--hold` → `publish.auto: true|false` |
| Footer | none | "Saved to channels/space-facts/channel.yaml as you edit" | every change goes through a CLI command that writes the file |

### 2.6 Settings · Connections (`Connections.dc.html`, part of `Clicks.dc.html`)

| Part | New | Backend/CLI |
|---|---|---|
| Settings tabs | General, Connections, Channels, Notifications, Budget, Engine, the old scheduler (goes in phase 13), Workers | read-only views of `studio.yaml` and `auth status` first; edits through the existing commands |
| Connected list | Avatar, handle, platform, "Posts for" channels, state tag, Reconnect, ⋯ | `account list --json` |
| ⋯ menu | Reconnect, Pause posting here, Choose channels…, Disconnect… | `account reconnect <id>`, `account pause <id>`, `account assign <id> <slug>…`, `account disconnect <id>` (UI confirms with the number of booked posts; the only red button) |
| Telegram row | "Telegram · @name · 3 kinds on", with Relink, the three switches, Send a test, Unlink. The Notifications settings tab shows the same switches | `notify status --json` (linked, chat name, events; never the token), `notify telegram link`, `notify events`, `notify test`, `notify telegram unlink` |
| Available | TikTok "Coming in a later release" until phase 12 | none |

### 2.7 Connect flow (`ConnectFlow.dc.html`)

| Step | New | Backend/CLI |
|---|---|---|
| 1 Pick a platform | Platform + "For which channel?" | `account connect <platform> [--channel slug]` |
| 2 Check before leaving (Instagram only) | Business/Creator account and linked Page checkboxes, "How to check" | none |
| 3 Sign in on the platform | New window on the platform's page; "Still waiting" after two minutes; Open again / Cancel | the dashboard's OAuth start and callback routes (§3.1); CLI equivalent prints the URL and waits on the loopback callback |
| 4 Choose the account | Lists channels (YouTube), Pages (Facebook), IG accounts; skipped when only one; "Already connected" | `account connect` returns `candidates[]`; `account pick <pending_id> <remote_id>` |
| 5 Decide what posts here | New videos from now on, also the N already scheduled, other channels too | `account assign <id> <slug>… [--include-booked]` |
| 6 Connected | First post here | `post list --account <id> --limit 1` |
| Errors | Cancelled, personal IG account, no Page, a permission unticked, already connected | each one is a typed error from `account connect` with `kind` and `hint` |
| Reconnect | Banner + sidebar mark → steps 3 and 6 only; "4 waiting posts are back in the queue" | `account reconnect` re-queues `post_targets` in `waiting_account` |

### 2.8 Claude Code runs the studio (owner, 2026-12-05)

The user can change anything in the schedule by asking their own Claude Code in plain words ("move
Friday's Venus video to Saturday", "hold Money Myths this week", "retry the Instagram post that
failed", "what's going out tomorrow?"). Claude Code does it through the studio's command line, **never
by clicking in a browser**.

How:

- **The CLI is the API.** Every calendar, post-panel and channel-page action in §2.3 to §2.6 is a
  `./studio.sh` command with `--json`, built before its button: `post list/show/move/book/fill/now/
  unschedule/retry/skip/cover/caption`, `channel slots/posting`, `account list/pause/assign`,
  `view save/list`. The dashboard buttons call the same code, so a change made by Claude and a change
  made by hand are the same change.
- **Ask before, then act.** Commands that change something take `--dry-run --json` and return what
  would change ("3 posts move, 1 slot freed"), so Claude can show the user and then run it for real.
  Commands that post or disconnect (`post now`, `account disconnect`) need `--yes`.
- **Names, not only ids.** `post move "A day on Venus" --to "sat 10:30"` resolves a title, a day word or
  a relative time and fails with candidates when it is ambiguous (`{"ok": false, "error": "2 posts
  match", "candidates": [...]}`), so Claude can ask instead of guessing.
- **A skill that teaches it.** A `studio` Claude Code skill (shipped in `.claude/skills/studio/`, linked
  from `AGENTS.md`) lists the commands, the dry-run-first rule and examples of common requests. It
  works from any folder by calling the repo's `studio.sh`.
- **Visible everywhere.** Each change writes a log line with `by: claude | you | auto` and an undo
  record (`post undo <change_id>`); the dashboard shows it within its 5-second refresh, and the Factory
  log says "Claude moved A day on Venus to Sat 10:30 · Undo".
- **Later, optional:** a small MCP server (`./studio.sh mcp`) exposing the same commands as tools, for
  Claude Desktop or clients without a shell. Not needed for Claude Code, which runs the CLI directly.

Backend needs: the resolver for titles and times, `--dry-run` on every write command, a `changes` table
(id, at, by, command, before, after) for the log and undo, and the skill file.

---

## 3. Integrations

Checked against the official docs on 2026-12-05. Items marked *unverified* weren't settled by an
official page; test them before building on them. Several facts changed in 2026, so re-check
before each phase.

### 3.1 How OAuth works in a localhost tool (all platforms)

- The **dashboard** (`127.0.0.1:4020`) owns the sign-in: `GET /oauth/<platform>/start` creates `state`
  and a PKCE verifier (`oauth_pending`), opens the platform's page in a new window, and
  `GET /oauth/<platform>/callback` exchanges the code **locally**, writes the tokens to the token store
  (§4.2) and moves the window to step 4. The page never sees a token.
- The CLI does the same without the dashboard: `account connect youtube` prints the URL, listens on a
  loopback port, and finishes when the callback comes in (scripts can pass `--no-browser`).
- Tokens are refreshed by the `poster` loop before each upload and by a daily job; an account whose
  refresh fails becomes `expired`, and its targets go to `waiting_account`.

### 3.2 YouTube (Data API v3): phase 10

| | |
|---|---|
| Auth | OAuth 2.0, **Desktop app** client, loopback redirect `http://127.0.0.1:<port>`, PKCE S256. A desktop client secret "cannot be kept confidential", so shipping a client id is technically allowed ([native apps](https://developers.google.com/identity/protocols/oauth2/native-app)) |
| Scopes | `https://www.googleapis.com/auth/youtube.upload` covers `videos.insert` **and** `thumbnails.set`. Add `youtube.readonly` for the channel picker (step 4: `channels.list?mine=true`) |
| Upload | Resumable upload (`uploadType=resumable`), `video/*`, up to 256 GiB. Set `snippet.title/description/tags`, `status.selfDeclaredMadeForKids`, `status.containsSyntheticMedia` (AI disclosure) |
| Scheduling | Native: `status.privacyStatus=private` + `status.publishAt` (ISO 8601) on a never-published video. **Use it:** upload hours before the slot so the post goes out even if the Mac sleeps. `post move` = `videos.update` with `private` sent again ([videos](https://developers.google.com/youtube/v3/docs/videos)) |
| Shorts | No flag: vertical or square and 3 minutes or less becomes a Short |
| Cover | `thumbnails.set`: JPEG/PNG up to 50 MiB, **Shorts supported since 2026-11-03**, center-cropped to 9:16. Call it only after `processingDetails.processingStatus=succeeded` ([thumbnails](https://developers.google.com/youtube/v3/docs/thumbnails), [revision history](https://developers.google.com/youtube/v3/revision_history)). Whether the channel must be phone-verified for custom thumbnails: *unverified*. Handle the 403 as "verify your channel at youtube.com/verify" |
| Quota | Since 2026-06-01 `videos.insert` has its own bucket of **100 calls/day per project at 1 unit**. `thumbnails.set` 50 units, `videos.update` 50, `videos.list` 1, all from 10,000/day ([quota costs](https://developers.google.com/youtube/v3/determine_quota_cost)). A shared project would pool every user into 100 uploads/day, which argues for one project per user or a quota increase |
| Private lock | The 2020 rule that locked unverified projects' uploads to private was **removed on 2026-11-02** (revision history) |
| Tokens | Access 1 h. Refresh tokens don't expire, **except 7 days while the consent screen is in "Testing"**; 100 refresh tokens per account per client ([OAuth 2.0](https://developers.google.com/identity/protocols/oauth2)). The user's own project must be set "In production" (unverified: a warning screen, capped at 100 users, fine for one person) |
| Review | A shared app must pass Google verification (sensitive scope, demo video, about 10 days). Whether `youtube.upload` is classed sensitive: *unverified* (likely) |

### 3.3 Facebook Pages (Reels): phase 11

| | |
|---|---|
| Auth | Facebook Login (web OAuth), then a long-lived user token (the exchange needs the **App Secret, server side**), then a Page token. The Page token from a long-lived user token **does not expire** unless invalidated ([long-lived tokens](https://developers.facebook.com/docs/facebook-login/guides/access-tokens/get-long-lived)) |
| Permissions | `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`; the user needs the CREATE_CONTENT task on the Page |
| Upload | `POST /{page-id}/video_reels upload_phase=start` → `video_id`; push the local file to `rupload.facebook.com/video-upload/{video_id}` (resumable, `offset`/`file_size` headers); `upload_phase=finish` ([Reels publishing](https://developers.facebook.com/docs/video-api/guides/reels-publishing)) |
| Scheduling | Native: `video_state=SCHEDULED` + `scheduled_publish_time`, 10 minutes to 29 days ahead. Use it like YouTube's `publishAt`. Also `is_ai_generated` |
| Limits | 9:16, at least 540×960, 24–60 fps, **3–90 s**, H.264/H.265; **30 API reels per Page per 24 h** |
| Cover | `POST /{video-id}/thumbnails` with `source` (image ≤ 10 MB, same aspect) and `is_preferred=true` ([thumbnails](https://developers.facebook.com/docs/graph-api/reference/video/thumbnails)). Whether it sets the Reel's cover: *unverified* |
| Review | Standard Access works without App Review for accounts the app's own admins and testers manage. Other people's Pages need Advanced Access (App Review + Business Verification) |
| Redirect | Meta wants HTTPS redirect URIs; whether `http://localhost` is accepted: *unverified*. Test first; fall back to a static HTTPS bounce page (§5, open question 10) |

### 3.4 Instagram (Reels): phase 11

| | |
|---|---|
| Which login | **Facebook Login**, not Instagram Login: only the Facebook Login path accepts a **pushed local file** (`upload_type=resumable` to `rupload.facebook.com/ig-api-upload/...`). Instagram Login takes only a public `video_url`, which a localhost tool doesn't have ([content publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing/)). One Meta connect then serves both Facebook and Instagram |
| Permissions | `instagram_basic`, `instagram_content_publish`, `pages_read_engagement` (+ `pages_show_list`; `ads_management`/`ads_read` when the Page role comes through Business Manager). Business or Creator account linked to a Page (connect step 2) |
| Flow | `POST /<IG_ID>/media media_type=REELS` (container), upload, poll `status_code` until `FINISHED` (about once a minute, 5 minutes at most; containers expire in 24 h), then `POST /<IG_ID>/media_publish` |
| Scheduling | **None.** The `poster` must publish at the slot. Build the container early (up to 24 h ahead) and only call `media_publish` at the slot |
| Limits | MP4/MOV, H.264/HEVC, 23–60 fps, width ≤ 1920, 3 s to 15 min, 300 MB. **100 API posts per 24 h** (one part of the page says 50; read `GET /<IG_ID>/content_publishing_limit` before each post) |
| Cover | `cover_url` (public JPEG ≤ 8 MB) **or** `thumb_offset` in ms ([IG media](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media)). A picked frame → `thumb_offset` (works locally). An uploaded custom cover needs a public URL: use the user's S3 storage (`storage_s3.py`, short-lived presigned URL) when set; otherwise say "Instagram uses the frame at 0:03" |
| Tokens | Long-lived user token about 60 days; the Page token derived from it doesn't expire, but plan for "Instagram asks every 60 days" as the canvas does (`expires_at`, banner a week before) |
| Review | As Facebook: Standard Access for the user's own accounts. Personal IG accounts can't publish (connect error "Personal Instagram account") |

### 3.5 TikTok (Content Posting API): phase 12

| | |
|---|---|
| Auth | Login Kit for desktop: `https://www.tiktok.com/v2/auth/authorize/`, redirect to `localhost`/`127.0.0.1` **with a port** (wildcard port allowed), **PKCE required**; the doc hex-encodes the SHA-256 challenge, unlike RFC 7636, so test both ([desktop](https://developers.tiktok.com/doc/login-kit-desktop)) |
| Scopes | `user.info.basic`, `video.publish` (Direct Post). `video.upload` only for the "send to inbox" fallback |
| Flow | `POST /v2/post/publish/creator_info/query/` first (nickname, `privacy_level_options`, `max_video_post_duration_sec`), then `POST /v2/post/publish/video/init/` with `source=FILE_UPLOAD`, PUT chunks of 5–64 MB (last ≤ 128 MB, in order, within an hour), poll status ([direct post](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post), [media transfer](https://developers.tiktok.com/doc/content-posting-api-media-transfer-guide)) |
| Scheduling | None: post at the slot |
| Limits | 4 GB, ≤ 10 min via the API (creator's own max applies), 23–60 fps; 6 requests/min per token; about **15 Direct Posts per creator per day** across all apps (`spam_risk_too_many_posts`) |
| Cover | `post_info.video_cover_timestamp_ms`: a frame only, **no custom image**. The cover picker says so for TikTok |
| Tokens | Access **2 h**, refresh **180 days**, rotated on each refresh (store the new one); **`client_secret` is required** for the exchange and refresh ([tokens](https://developers.tiktok.com/doc/oauth-user-access-token-management)) |
| Unaudited apps | Posts are `SELF_ONLY`, the account itself must be private, at most 5 users per 24 h. An audit lifts it and requires UX rules in the post panel: show the creator's nickname, a privacy choice **with no default**, Comment/Duet/Stitch unticked, commercial-content disclosure, music-use consent, preview, explicit consent before upload ([guidelines](https://developers.tiktok.com/doc/content-sharing-guidelines)). The Post panel's TikTok section must have these fields, which also breaks "posts by itself" for TikTok |

### 3.6 Whose app (summary of §3.2 to §3.5)

| Platform | Secret needed at runtime | Shared app possible without a server? | Own app per user works without review? |
|---|---|---|---|
| YouTube | No (desktop + PKCE) | Yes, but needs Google verification and pools 100 uploads/day | Yes ("In production", unverified, one user) |
| Facebook + Instagram | Yes (long-lived exchange) | No | Yes (Standard Access, own accounts) |
| TikTok | Yes (every refresh) | No | Only private posts until the user's app is audited |

So without a hosted broker, each user registers their own app on each platform. That is the main
product decision in Open question 1.

### 3.7 Claude: phase 1

| | |
|---|---|
| API key | `Authorization: Bearer <key>` is now the primary header (`x-api-key` is called the legacy fallback); `anthropic-version` required ([API overview](https://platform.claude.com/docs/en/api/overview)). Check a key for free with `GET /v1/models?limit=1` ([models](https://platform.claude.com/docs/en/api/models/list)). Use it in `auth key` **before** saving (today `cli_setup.cmd_auth` saves without checking) and return the API's error text for screen 02c. `providers/llm_anthropic.py` should move to the Bearer header |
| Rate limits | Tiers are now Evaluation → Start → Build → Scale → Custom; a 429 carries `retry-after` (not on the spend-cap 429) ([rate limits](https://platform.claude.com/docs/en/api/rate-limits)). Map the spend-cap 429 to the "Claude limit reached" Needs-you card |
| Sign in with Claude | Anthropic's terms: OAuth is for plan holders' ordinary use of Claude Code; third-party apps may not offer Claude.ai login or "collect, store, or intermediate" Claude.ai credentials, but a user may sign in to the **unmodified Claude Code binary** with their own plan ([legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)). `claude setup-token` is documented for CI and scripts ([authentication](https://code.claude.com/docs/en/authentication)). **Today `claude_login` captures the setup-token and `auth claude` stores it in `.env`.** That is close to "store credentials". **Decided: the user signs in to `claude` themselves and reel-studio only runs `claude -p` on the host, never reading the token.** |

### 3.8 ElevenLabs: phase 4

| | |
|---|---|
| Auth | `xi-api-key`, set with `./studio.sh auth elevenlabs` (exists). Keys are **restricted by default**: TTS needs `text_to_speech` and Voices read; **voice design needs `voice_generation`** (since 2026-11-17), or the API answers 401 `missing_permissions` ([auth](https://elevenlabs.io/docs/api-reference/authentication), [changelog](https://elevenlabs.io/docs/changelog/2026/11/17)). Screen 08's step 2 must name all three; `auth elevenlabs` should test design permission too and say which one is missing |
| Design | `POST /v1/text-to-voice/design`: `voice_description` 20–1000 chars, optional `text` 100–1000 chars or `auto_generate_text`, `model_id` `eleven_multilingual_ttv_v2` or `eleven_ttv_v3`; returns **three previews** (`generated_voice_id`, `audio_base_64`), which matches "three takes". Keep with `POST /v1/text-to-voice` ([design](https://elevenlabs.io/docs/api-reference/text-to-voice/design), [create](https://elevenlabs.io/docs/api-reference/text-to-voice/create)). `tts_elevenlabs.design/save_design` already do this; check the model ids |
| Cost | Only the preview text is charged, once per batch of three; a kept voice uses a voice slot. Per-character rate *unverified* |
| Models | `eleven_multilingual_v2` (29 languages, 10k chars per request), `eleven_v3` (5k), `eleven_flash_v2_5` (32 languages, 40k), `eleven_v4` (90+ languages, 100k) ([models](https://elevenlabs.io/docs/overview/models)) |

### 3.9 Website reading: phase 2

- `./studio.sh channel website <slug> <url> [--pages 6] --json` (and `--website` on `channel create`).
- Find pages from `sitemap.xml` (or the `Sitemap:` line in `robots.txt`) before following links; obey
  `robots.txt` per [RFC 9309](https://www.rfc-editor.org/rfc/rfc9309) and cache it for up to 24 h; an
  honest generic User-Agent (`reel-studio`), one request at a time, HTML only, size cap per page.
- Fetch in Python on the host or the stack (no LLM tool needed), strip to text, then one Claude call
  writes `channels/<slug>/website.md`: what it promotes, the links worth sending people to, tone, what
  not to say. Returns the "I read it as" summary and the suggested ending for screen 4b.
- Only `http(s)`, no private-network addresses (SSRF guard: refuse 10/8, 172.16/12, 192.168/16,
  127/8, link-local, after DNS resolution).

### 3.10 Cover and thumbnail upload, by platform

| Platform | Custom image | Frame pick | How |
|---|---|---|---|
| YouTube | Yes (Shorts too, since 2026-11-03) | via image | `thumbnails.set` after processing |
| Instagram | Only from a public URL | Yes | `cover_url` (needs S3) or `thumb_offset` |
| Facebook | Yes (*unverified for Reels*) | via image | `POST /{video-id}/thumbnails` |
| TikTok | No | Yes | `video_cover_timestamp_ms` |

The cover picker stores both `cover.jpg` and `frame_s`, so each platform gets what it accepts, and the
panel says what each one will show.

### 3.11 The old scheduler (until phase 13)

The old scheduler's backend stays as one backend behind the new scheduler: at the slot the
`poster` calls it with "post now", so the calendar, moves and covers work the same while the old scheduler still
holds the platform connections.

### 3.12 Telegram (Bot API): phase 5b

From the official docs ([Bot API](https://core.telegram.org/bots/api),
[features: deep linking](https://core.telegram.org/bots/features), [FAQ](https://core.telegram.org/bots/faq)):

| | |
|---|---|
| Auth | A bot is one token, given by @BotFather when the bot is made. Whoever holds the token *is* the bot: it can read every update and send as the bot. So it is a secret, entered only through `./studio.sh auth telegram` |
| Receiving the Start | Two ways, and they are "mutually exclusive": `getUpdates` (long polling) or a webhook. A webhook needs an HTTPS URL with a valid certificate on port 443, 80, 88 or 8443, which a localhost tool doesn't have. **Use long polling**: `deleteWebhook`, then `getUpdates?timeout=50&offset=<last+1>`; an update counts as confirmed once a call uses a higher offset; unconfirmed updates are kept no longer than 24 hours. Poll only while a link is waiting (the setup page or `link --wait`), not all the time |
| Deep link | `https://t.me/<bot_username>?start=<payload>`; the payload is `A-Z a-z 0-9 _ -`, up to 64 characters; it arrives as the message text `/start <payload>`. We send a random one-time code (32 chars, base64url), keep only its hash and a 15-minute expiry, and save the `chat.id` of the `/start` that matches. The bot answers "Linked to reel-studio" so the user sees it worked. (`?startgroup=` exists for linking a group; not in the design) |
| QR code | Not a Telegram feature: the page draws a QR of the same `t.me` URL locally (a small vendored JS QR library, or `segno` in Python). Telegram's camera opens `t.me` links |
| Sending video | `sendVideo` multipart upload: **50 MB max** (by URL 20 MB; download via `getFile` 20 MB). A local Bot API server raises uploads to 2000 MB but is a separate service, not worth it here. A Short is usually well under 50 MB; a long video often isn't: send a smaller copy (ffmpeg, 720p, to fit 49 MB) and fall back to the cover + a text line if it still doesn't fit. `supports_streaming=true`; the `thumbnail` must be a JPEG under 200 kB, at most 320 px a side, uploaded in the same multipart request (scale down `cover.jpg`) |
| Limits | No more than about one message per second to one chat (429 with `retry_after` otherwise); about 30 per second across all chats. With three kinds of message this is only a problem in bursts (several failures at once): queue and space them |
| Blocked bot | If the user blocks the bot, sends fail and a `my_chat_member` update says so. Mark Telegram "unlinked" in `notify status` and show it in Settings; don't retry forever |

**Whose bot?** The design says "No token to copy", which only a shared reel-studio bot can give.
But a shared bot's token can't ship in an open-source repo, and a shared bot can't be long-polled by
thousands of installs (each `getUpdates` call confirms, and so takes away, the others' updates). A
shared bot therefore needs a small hosted relay that owns the token, receives `/start` by webhook,
hands the chat id back to the install that made the code, **and sends every message for it**, so every
user's videos would pass through our server. Options:

- **A. The user's own bot (works today, no server).** One extra screen before the QR: "Make a bot in
  @BotFather, paste its token in the Terminal" (`auth telegram`, hidden prompt, like the other keys).
  After that the page is exactly the design: QR, Start, linked, and no chat id to copy (today
  `auth telegram` asks for it by hand; the deep link removes that).
- **B. A shared @reel_studio bot behind the hosted broker** from Open question 1. Matches the canvas
  exactly; costs hosting and makes us carry users' videos.
- **Decided: A** (self-hosted, one creator). The setup screen adds the BotFather step before the QR.

---

## 4. Data model changes

### 4.1 Database (Postgres, new migrations)

**`008_publishing.sql`** (phase 8)

```sql
-- One post = one video at one time. Today's posts table, extended.
alter table posts
  add column status    text not null default 'scheduled',  -- ready | scheduled | posting | live | partial | failed | unscheduled
  add column hold      boolean not null default false,      -- "Hold for me": no automatic slot
  add column cover_key text,                                -- chosen cover in storage, null = render's cover.jpg
  add column caption   text,                                -- shared caption, null = post.txt
  add column moved_by  text;                                -- 'auto' | 'user', for the Undo toast and the log
alter table posts alter column slot_at drop not null;      -- Ready, no slot
-- unique (channel, slot_at) stays: two posts can't share a time; nulls don't collide.

-- One row per platform the post goes to.
create table post_targets (
  id          bigserial primary key,
  post_id     bigint not null references posts(id) on delete cascade,
  account_id  bigint not null references accounts(id),
  platform    text not null,                    -- youtube | instagram | facebook | tiktok
  status      text not null default 'queued',   -- queued | waiting_account | uploading | processing | live | failed | skipped
  remote_id   text,                             -- video id / media id / publish_id
  url         text,                             -- public link once live
  settings    jsonb not null default '{}',      -- title, privacy, own caption, share_to_feed, page
  error       text,                             -- the platform's words, verbatim
  retryable   boolean,
  attempts    int not null default 0,
  run_after   timestamptz,                      -- when the poster may try next
  posted_at   timestamptz,
  unique (post_id, account_id)
);
create index post_targets_due on post_targets (run_after) where status in ('queued', 'uploading', 'processing');
```

**`009_accounts.sql`** (phase 10)

```sql
create table accounts (
  id            bigserial primary key,
  platform      text not null,
  remote_id     text not null,           -- YouTube channel id, FB Page id, IG user id, TikTok open_id
  handle        text not null,           -- @spacefacts, channel title
  avatar_url    text,
  kind          text,                    -- creator | business | page | channel
  status        text not null default 'connected',  -- connected | expired | paused | disconnected
  scopes        text[] not null default '{}',
  token_ref     text not null,           -- key into the token store, never the token
  expires_at    timestamptz,             -- when the user must sign in again (IG/FB 60 days, TikTok refresh 365 days)
  connected_at  timestamptz not null default now(),
  last_error    text,
  unique (platform, remote_id)
);

create table channel_accounts (           -- which channel posts where ("Posts for")
  channel     text not null references channels(slug),
  account_id  bigint not null references accounts(id) on delete cascade,
  enabled     boolean not null default true,  -- the switch on the channel page
  primary key (channel, account_id)
);

create table oauth_pending (              -- one sign-in in progress (state + PKCE verifier hash)
  state       text primary key,
  platform    text not null,
  channel     text,
  verifier    text not null,              -- PKCE code_verifier, deleted on callback
  created_at  timestamptz not null default now()
);
```

**`010_ui.sql`** (phases 6 and 9)

```sql
create table changes (id bigserial primary key, at timestamptz not null default now(),
                      by text not null,            -- claude | you | auto
                      command text not null, before jsonb, after jsonb, undone boolean not null default false);
create table saved_views (name text primary key, page text not null, filters jsonb not null,
                          created_at timestamptz not null default now());
create table ui_state (key text primary key, value jsonb not null);   -- first_visit_done, getting_started steps
alter table stories add column source   text not null default 'rocco';  -- rocco | user (Up next tag)
alter table stories add column position int;                            -- Up next order (null = bank order)
-- jobs.status gains 'waiting' for the human review gate (story approve/redo)
```

Topics that are still ideas live in `topics.txt` and the refill table today; Up next ordering
(`topics move`) needs one ordered list. Put the order on the refill rows and keep `topics.txt` lines
first, or move the whole bank into the database with `topics.txt` as an import file. Pick one in
phase 7 (see Open questions).

### 4.2 Token store

OAuth access and refresh tokens are secrets, so they don't go in Postgres rows or `.env` lines the CLI
prints. New `secrets/accounts/<token_ref>.json`, mode `0600`, encrypted with a key from `.env`
(`ACCOUNTS_KEY`, generated by `init`) using Fernet. `accounts.token_ref` points at it. Only the
`poster` process and the OAuth callback read or write it. `auth status --json` reports accounts as
booleans, like the other secrets. `backup.md` must say the folder and the key go together.

### 4.3 `channel.yaml`

```yaml
ending:                         # phase 2
  kind: link                    # follow | link | product | none
  line: "The whole story is in my newsletter."   # what the narrator says (or shows)
  mode: voice+screen            # voice+screen | screen
  url: https://strangehistory.co/newsletter      # link | product: goes in captions and the end card
website:                        # phase 2
  url: https://strangehistory.co
  brief: website.md             # written by `channel website`, read by writer prompts
  promote: true                 # "Don't promote" turns it off but keeps the brief
publish:
  auto: true                    # phase 8: false = Hold for me
  days: [mon, tue, wed, thu, fri, sat]   # phase 9: days the channel posts (absent = every day)
  slots: ["10:30", "14:00", "17:00"]
  # platforms: replaced by channel_accounts in phase 10; still read for the old scheduler backend until 13
review:
  human: false                  # phase 7: hold each video for "Watch and approve"
look:
  skill: …
  link: true                    # phase 1, if the owner picks "follows the folder"
```

`{ending}` and `{website}` become prompt variables like `{telling}`: empty for channels without them,
so old prompts render exactly as before; prompts without the placeholder get the block appended (the
same trick `telling` uses).

### 4.4 `studio.yaml` / `.env`

Telegram (phase 5b), all written by `notify` / `auth telegram`, never by hand:

- `.env`: `TELEGRAM_BOT_TOKEN` (exists, secret), `TELEGRAM_CHAT_ID` (exists; now filled by the deep-link
  match instead of typed), `NOTIFY_PROVIDERS` gains `telegram` on link and loses it on unlink.
- `studio.yaml` `notify.events`: the three switches map to `produced` (🎬), `uploaded` (✅) and
  `problem` (⚠️), which exist today. Rename `uploaded` to `posted` with an alias, because in phase 8 it
  fires when a post is really live (from `post_targets`), not when it is scheduled as today.
- Pending link: `.studio/telegram-link.json` (mode 0600): code hash, expiry, last `update_id`. A file,
  not the database, because the setup chat runs this before the stack may be up. Deleted on match or
  expiry.
- No new table. The ⚠️ message text comes from the same `needs list` cases as the dashboard (phase 7),
  so the phone and the Needs-you tab always say the same thing.


- `publish.provider`: `direct` | `none` (phase 8; `direct` default from phase 13).
- `.env`: `ACCOUNTS_KEY`; per-platform app credentials if users bring their own app
  (`YOUTUBE_CLIENT_ID/SECRET`, `META_APP_ID/SECRET`, `TIKTOK_CLIENT_KEY/SECRET`), all set through
  `./studio.sh auth youtube-app` and friends, never by hand.
- `dashboard.public_url` (optional): the HTTPS address Meta and TikTok redirect to, when the user runs
  behind a tunnel (see Risks).

---

## 5. Risks and open questions

### 5.1 Risks

The owner accepted these risks on 2026-12-05.

| Risk | Why it matters | Mitigation |
|---|---|---|
| **The machine must be awake at post time** | The old scheduler runs its own schedule. With Direct Connect, Instagram, Facebook Reels and TikTok have no "post later" for our uploads, so our `poster` loop must be running at the slot. A sleeping laptop misses posts | YouTube: upload hours early as private with `publishAt`, so it goes out even if the Mac sleeps. Others: post late on wake (status "posted 2 h late"), `caffeinate`-style keep-awake while posts are due in the next hour, and a clear line in `doctor`. Long term: an optional tiny always-on poster (VPS/NAS) — `docs/multi-machine.md` already has the pattern |
| **App review and audits** | Shared apps need Google verification, Meta App Review + Business Verification, and a TikTok audit, and Meta and TikTok also need a server that holds the app secret (§3.6). Unaudited TikTok apps post private-only | Decide the app model first (Open question 1). YouTube first (no lock to private since 2026-11-02); keep the old scheduler as the fallback per platform until its Direct Connect works |
| **Claude sign-in and Anthropic's terms** | Anthropic's terms say apps must not "collect, store, or intermediate" Claude.ai credentials; signing in to the unmodified `claude` binary is allowed. Today `claude_login` captures the `setup-token` and `.env` stores it | **Decided:** phase 1 removes the token capture. The user signs in to Claude Code on the host themselves; the stack runs `claude -p` there through the agent worker and never reads a token. The API key path stays |
| **OAuth redirects to localhost** | Google and TikTok allow loopback redirects; Meta may require HTTPS (*unverified*) | Loopback for Google and TikTok. For Meta, test `http://localhost` first; if refused, a hosted redirect page that only bounces `code` + `state` back to `http://127.0.0.1:<port>/oauth/callback` (it never sees tokens if the exchange happens locally with PKCE). Details per platform in §3 |
| **Client secrets in an open-source repo** | A shipped secret is public the moment it is pushed | Bring-your-own app, or a broker that holds the secret (Open question 1). Never commit a secret; gitleaks already runs |
| **Dashboard goes from view-only to read-write** | Today the page has no login and does nothing; buttons that post or disconnect make it a target (DNS rebinding, CSRF from another tab) | Copy the setup server's guard: listen on 127.0.0.1, refuse non-localhost `Host`, a per-run token on every POST, `SameSite=Strict`. Update `docs/dashboard.md` |
| **Token expiry** | Meta user tokens last about 60 days; TikTok access tokens 2 h and refresh tokens 180 days, rotated on each use; Google refresh tokens die in 7 days while the app is in "Testing" | `accounts.expires_at`, a refresh job, a yellow banner a week before, posts wait in `waiting_account` instead of failing |
| **The old scheduler users** | Existing installs post through the old scheduler today | Keep the old scheduler backend through phase 12; `migrate` maps `publish.platforms` to a "connect these accounts" checklist; remove in 13 |
| **The "follows the folder" promise** | Skills are copied today; linking means a broken edit in the user's folder breaks the next render | Link + a pre-render `skill check`; on failure, render with the last good copy and say so in Needs you |
| **Cost surprises** | ElevenLabs voice design and narration bill the user's ElevenLabs account; Claude spend shows in "Spend today" but ElevenLabs credits don't | Show "uses ElevenLabs credits" on every button that spends them; log character counts in `costs` with `provider='elevenlabs'` |
| **Scope** | Phases 8 to 12 are most of the work, and each platform has its own edge cases (IG personal accounts, FB Page roles, TikTok privacy options) | Ship phases 1 to 7 first; they don't touch publishing |

### 5.2 Open questions for the owner

1. ~~Whose developer apps?~~ **Decided: each user's own app on each platform** (self-hosted, one
   creator). Each connect flow gets a guided "make your app" screen before step 1: Google Cloud project
   set to "In production"; Meta app in Standard Access with the user as admin; TikTok app.
   **TikTok (owner, 2026-12-05): fine as it is.** Until the user's own app passes TikTok's audit, posts
   are private-only (or sent to the TikTok app as a draft for the user to post). The connect screen
   says so plainly.
2. **Keep the old scheduler as a fallback after phase 13, or delete it?** Recommendation: keep the backend one
   release behind a flag, then delete.
3. **Skill updates: link or copy?** The design says edits to the skill folder reach the next video;
   the code copies. Link (`--skill-link`), or change the wording to "Update with one click"?
4. **"Adding another channel" has no board.** Build it as the setup chat in channel mode (§2.1), or
   draw it first?
5. **Human review gate** ("Held for your review"): per channel opt-in, default off?
6. **TikTok on the Go live screen**: the canvas shows it connectable in onboarding but "Coming in a
   later release" in Connections. Hide it in onboarding until phase 12?
7. **Topic bank storage**: move the whole bank (incl. `topics.txt`) into the database so Up next can be
   reordered, or keep the file and store the order only for refill ideas?
8. **Where does a mobile view stop?** The Phone board shows the calendar list only. Is the Factory floor
   needed on a phone?
9. **Website reading limits**: how many pages (the design shows 6), and refresh how often (on demand, or
   weekly)?
10. **Hosted redirect domain**: if Meta needs HTTPS redirects, which domain do we own for it
    (e.g. a GitHub Pages page on the project)?

11. ~~Sign in with Claude~~ **Decided (owner, 2026-12-05): reel-studio never signs in to Claude.** The
    user uses their own Claude Code, signed in by themselves; reel-studio only runs the `claude` command.
    `claude_login` (capturing `claude setup-token`) and storing `CLAUDE_CODE_OAUTH_TOKEN` are removed.
12. **ElevenLabs**: your own global rule says never to use ElevenLabs in your studio work. This plan
    treats ElevenLabs as a reel-studio feature for users with their own account (decided on the canvas,
    already in commit `11e1671`). Confirm that this exception holds.
13. **Instagram custom covers** need a public image URL. Accept "frame only unless S3 storage is set",
    or host covers somewhere?
14. **TikTok's audit UX** (privacy with no default, explicit consent per post) means TikTok posts can't
    go out with no clicks. Is a per-post "Approve for TikTok" acceptable?
15. ~~Telegram bot: own or shared?~~ **Decided: the user's own bot** (one BotFather token in the Terminal, then QR + Start).
16. **Telegram ✅ timing**: today the "uploaded" message goes out when a video is *scheduled*. The
    design says "A video was posted". Switch it to when it is live on the first platform, or on all of
    them (one message per post, listing the platforms)?
17. **Long videos on Telegram** are often over the 50 MB bot limit. Send a smaller 720p copy, or only
    the cover and a link to the dashboard?
