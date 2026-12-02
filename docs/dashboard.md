# Status dashboard

One page in the browser that shows the factory: each channel is a production line, each pipeline stage
is a station, and every video sits at the station it is at now. It shows what is being made right now,
what is ready, what goes live next and when, and what is stuck.

Open **http://localhost:4020** once the stack is up (`./setup.sh` or `./studio.sh up` start it with the rest).

> **The page has no login.** Anyone who can open it sees every video, script and schedule.
> It listens on `127.0.0.1` (this machine only) by default. Keep it that way unless you put your own
> login, VPN or tunnel in front of it.

It is view-only: you can pick a channel, a stage or a video, play a video and download it.
Nothing on the page changes anything.

## The layout

| Part | What it shows |
|---|---|
| **Top bar** | Autopilot on or off (how many lines are running), whether each worker role, Kokoro and Postiz is up, today's spend against `limits.daily_budget_usd`, and the clock. |
| **Factory floor** | A grid: one row per channel (its production line), five columns: Up next, Making, Ready, Scheduled and Posted (last 24 h). Making holds every video still in the pipeline, and its card says which step it is at (script, review, voice, render or publish) and whether it is working or queued. Each column header has its count; Making says "working now", with a moving stripe, when a job runs. A running card has a moving stripe; a stopped one or one with a failed post is red. Every card whose script is written has a "Read the script" button that opens the video with the script open. A stopped line with nothing on it is one banner with the command that turns it on. The row header shows the line running or stopped and made today against the pace. Up next shows the ideas left and the next one, or for a series the next episode of the season; click it for the whole list. Click a row to see only that line. Above the grid: on the line, ready, scheduled and needs-you counts, and the problems that belong to no video (a stalled queue, a channel out of topics). |
| **Factory log** (right) | Job events of the last 24 hours: a stage started, done and how long it took, or failed and why. |
| **Video panel** | Click a card or a log line: the player (or cover) and a timeline: when it started, how long each step waited for a free worker and how long it worked, its cost, and what it made: the script to read, the review notes, the voice to listen to (`/media/<id>/voice.mp3`), the render skill and the publish result. Then slot, platforms and caption, download buttons. Esc closes it. |

Links: `#/channel/<slug>` opens one channel, `#/video/<id>` one video.

## How it runs

- The `dashboard` service in `compose.yaml`: the same `reel-studio:local` image, command `studio dashboard`.
  No new image and no new database.
- It uses the same `DATABASE_URL`, storage, `studio.yaml` and `channels/` as the other services, and opens
  the database **read-only** for everything it shows. Its writes are all in the Up next list: **Cancel** on an idea
  (it is never made and the refill won't suggest it again) and **Bring back** under Cancelled, the same as
  `./studio.sh topics cancel` / `topics restore` (table `cancelled_topics`); and **Write the script**, which
  writes that idea's script now (one Claude call, after an inline "Write it?") so someone can read and check
  it before the video is made. It is a preview story (`meta.script_only`) that runs only the pipeline's
  leading writing steps (script, review) on the stack's workers, is never posted and counts for no limit.
  When it is done the idea shows **Read the script**; when the idea later goes on the line, its video starts
  from that same script and review (`pipeline.adopt_script`), so what was checked is what gets made. Those POSTs are refused unless they
  come from the page itself (same Origin, an `X-Studio` header, a localhost or IP Host).
- Covers and videos come from storage (the `studio-data` volume, or the bucket when `STORAGE_PROVIDER=s3`).
- Same healthcheck (`studio health`) and limits (0.5 CPU, 512 MB) as the other light services.
- The page refreshes itself every 5 seconds while the tab is visible; no reload needed.
  `channels/*/topics.txt` is re-read on each refresh, so topic edits show without a restart.

## The buckets

Worked out from the tables on every refresh, the same way the pipeline does it. Preview stories (`studio preview`) are left out.

| Bucket | Rule |
|---|---|
| **Up next** | Topics in the channel's `topics.txt`, then the ones the stack added itself, in order, that have no story yet (per format, like the orchestrator). The first 10 per channel, how many are left, and why nothing is starting right now: channel off, out of topics, "2 of 2 already in production", the day's limit, or "daily budget reached, starts tomorrow". Series made from season bibles are not listed: topics never start their episodes. |
| **In production** | Story `active` with no video yet. Shows the stage (e.g. script → review → voice → render), whether the job is running, queued, retrying or waiting and why, and the review round. |
| **Ready** | The video exists but has no Postiz post yet: waiting for a free slot, or publishing is off (`PUBLISH_PROVIDER=none`). |
| **Scheduled** | Posted to Postiz and not published yet (Postiz still shows it queued). Countdown and platforms. |
| **Live** | At least one platform is published in Postiz. Posts of the last 24 hours. |
| **Needs attention** | A story `parked` or `failed` (with its note); a platform Postiz marked as failed (with Postiz's error); a post Postiz no longer has; a post still queued more than 15 minutes after its slot; a channel with less than about 2 days of topics left, or none; jobs of one role ready for more than 10 minutes with no worker taking them. |

Parked, failed and unposted stories drop off after 7 days without a change.

Each video shows its cover, title (from the script, else the topic), channel, series and episode, stage,
time in the stage, go-live time and countdown, platforms, cost and any error. A click opens the video with its script and player.

The top of the page shows today's LLM spend against `limits.daily_budget_usd`, and whether the workers,
Kokoro and Postiz are up, with the queue of each worker role.

## The Postiz check

`posts.ref` holds the Postiz post ids, one per platform. The dashboard asks Postiz for those posts and shows each
platform on its own: queued, published (with the link when Postiz has it) or failed (with Postiz's error).

- **Read-only.** One `GET /public/v1/posts` with the same `POSTIZ_URL` and `POSTIZ_API_KEY` as the publish worker. Nothing is ever sent.
- **Rate limit.** Postiz's public API allows few requests an hour (30 by default). So it is one request for the whole
  date range, never one per post, cached and repeated at most every `DASHBOARD_POSTIZ_REFRESH` seconds (default 300),
  however often the page refreshes. The page shows when Postiz was last checked.
- **When Postiz is down** or the key is wrong, the page keeps working and shows "status unavailable" next to the
  times. A post whose slot has passed then counts as Live.
- With `PUBLISH_PROVIDER=none` or `fake` the check is skipped.

## Settings (`.env`)

| Variable | Default | What it does |
|---|---|---|
| `DASHBOARD_BIND` | `127.0.0.1` | Host address the port is published on. `0.0.0.0` opens it to your network: only behind your own login. |
| `DASHBOARD_PORT` | `4020` | Port on the host. |
| `DASHBOARD_POSTIZ_REFRESH` | `300` | Seconds between Postiz checks (at least 60). |

Run `docker compose up -d dashboard` after a change. Outside Docker: `studio dashboard [--host 0.0.0.0] [--port 4020]`.

## Phase 2 (not built yet)

Buttons, after a login is added: start a video from Up next, retry a failed job, un-park a story, run a waiting
job now, remake from a stage, cancel a video, move or remove a slot (removing needs a Postiz delete), and pause
or resume a channel. They will live in one module (`studio/actions.py`) used by both the page and new CLI
commands, write only through the functions the CLI and workers already use, and ask "are you sure?" before
anything that cannot be undone.

## Decisions

Made 2026-12-02:

1. Phase 1 is view-only. Buttons wait for phase 2, which needs a login first.
2. No users and no passwords in phase 1. It binds to `127.0.0.1:4020`; anything wider is the user's own choice and risk.
3. The real post state comes from Postiz in phase 1, within its rate limit.
4. Up next is shown, using the orchestrator's own rules, so the first rows are what starts next.
