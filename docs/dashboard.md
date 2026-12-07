# Dashboard

One page in the browser that shows the factory: each channel is a production line, each pipeline stage
is a station, and every video sits at the station it is at now. It shows what is being made right now,
what is ready, what goes live next and when, and what is stuck.

Open **http://localhost:4020** once the stack is up (`./setup.sh` or `./studio.sh up` start it with the rest).

> **You sign in with your studio account**, on this computer too. A sign-in lasts 24 hours (see
> [Signing in](#signing-in)). The page listens on `127.0.0.1` (this machine only) by default.

**First visit.** A studio that was never set up (no account, and no channel of its own) sends every page
to `/setup`, which starts the setup chat with Rocco on this computer (through the channel helper, port
`SETUP_PORT`, 4019) and opens it: account, Claude and the first channel, in order. Without the helper
(a plain `docker compose up`), or once a channel exists, a studio with no account goes to
**Create your account** (`/login`) instead. Creating it signs you in.
`./setup.sh` makes the account in its chat; when the stack already runs, the chat saves it at once.
The dashboard's *New channel* links go through `/setup?mode=channel` the same way.

**The demo channel.** The shipped sample channel (`channels/demo`, *Tiny Facts*) is not listed while it
is off and has made no videos, so a new studio shows only the channels you made. Turn it on with
`./studio.sh channel on demo` to try it; from then on it is listed like any other.

The page is read-write. Everything it changes, it changes through the same functions and `./studio.sh`
commands as the command line, so the page and the CLI always agree. Schedule changes made on the page are
logged with `by='you'` and can be undone (`./studio.sh post changes`, `post undo`).

## Signing in

Once the studio has an account, every page, API call and video needs a session, on `localhost` and on your
own domain alike. Without one, pages show the sign-in screen and the API answers 401.

- A session lasts **24 hours from sign-in** (not from your last visit). It survives page refreshes, browser
  restarts and stack restarts. **Sign out** (bottom of the sidebar) ends it at once.
- The cookie (`rs_session`) holds a random token; only its sha256 is stored. It is `HttpOnly` and
  `SameSite=Lax`, and `Secure` on your own domain.
- After 5 wrong tries in 15 minutes from one address or for one email, logins wait 15 minutes. Tries on your
  domain and on this computer are counted apart.
- The setup chat (`./setup.sh`) uses the same account and the same cookie, so one sign-in covers both.
  `localhost` and `127.0.0.1` are different names to a browser: each has its own sign-in. While the stack is
  stopped the chat remembers sessions it has seen; to sign in anew, start it first (`./studio.sh up`).
- Forgot the password: `./studio.sh users password <email>` (hidden prompt), which also signs that person
  out everywhere. Before the first `./studio.sh up` the account is only a file on this computer: remove it
  (`rm .studio-account .studio-signin`) and create it again in the setup chat.
- The platforms' sign-in callbacks (`/oauth/<app>/callback`) answer without a session; each is guarded by
  its one-time `state`.

## Security

Besides the sign-in, the page protects its writes:

- **This machine only.** Compose publishes it on `127.0.0.1`. Every request must name a local Host
  (`localhost`, `127.0.0.1`, `[::1]` or `*.localhost`), which keeps out DNS rebinding. `DASHBOARD_HOSTS`
  (comma-separated) adds names, for example the one your own tunnel uses.
- **A token on every write.** The server makes a new token each time it starts. The page reads it from
  `/api/hello` (no CORS, so other sites can't) and sends it as `X-Studio-Token` on every POST, together with
  a `SameSite=Strict`, `HttpOnly` cookie holding the same token. A POST from another Origin is refused.
- **Only listed commands.** `/api/run` runs one command from a fixed list (`RUNNABLE` in
  `studio/dashboard/server.py`) in the page's own process; anything else is refused.
- PUT and DELETE are refused. The Content-Security-Policy allows scripts and forms from the page only.

## On your own domain (login with email and password)

To open the dashboard from anywhere, put it on the address of your Cloudflare tunnel (the one sign-ins
already use, say `https://studio.yourdomain.com`). There it asks for an email and password, like Postiz;
`http://localhost:4020` on this computer asks for the same sign-in. In Claude Code, `/dashboard-domain`
walks you through all of it.

1. Make your account. The setup chat (`./setup.sh`) asks for it first, before anything else: it keeps only the
   email and a hash (`.studio-account`) until `./studio.sh up` saves it in the database. Later, or without the
   chat: `http://localhost:4020/login` on this computer (offers **Create your account** while there is none),
   or `./studio.sh users add you@example.com` (the password is typed in a hidden prompt).
2. Connect your address: `./studio.sh tunnel auto --tool cloudflare --hostname studio.yourdomain.com`. The
   tunnel sends `/oauth/...` (the platforms' sign-in callbacks) to port 4021 and every other page to the
   dashboard: one address for both (`--no-dashboard` leaves the dashboard out). A tunnel made before this
   feature: `./studio.sh tunnel dashboard`.
3. Keep the tunnel running: `./studio.sh tunnel start`. Open `https://studio.yourdomain.com` and sign in.
   Register `https://studio.yourdomain.com/oauth/<app>/callback` in each platform's developer app
   (`./studio.sh connect check <app>` prints it).

More people: `./studio.sh users add <email>`; `users list`, `users password <email>` (signs them out
everywhere), `users remove <email> --yes`. `./studio.sh tunnel dashboard --off` takes the dashboard off
the address again.

How it is kept safe: passwords are stored as scrypt hashes, sessions and the login limit work as in
[Signing in](#signing-in), and the first account can only be made on this computer. Tables:
`studio/migrations/011_dashboard_users.sql`, code: `studio/dashboard/auth.py`.

## The screens

| Screen | What it does |
|---|---|
| **Sidebar** | Factory floor (with the needs-you count), Publishing calendar, Connections, Settings, and one link per channel with its state (off, review, few ideas). |
| **Top bar** | Each worker role, Kokoro and the publisher, up or down, and the clock. |
| **Factory floor** | Top figures: lines on, made today against the plan, spend today against the daily limit, needs you. "Rocco says" sums up the floor in one line. Four tabs. **Lines**: one row per channel, Up next, Making, Ready, Scheduled, Posted (24 h); turn a line on or off, stop a video (`story stop`, shows what was spent first), book a ready video. **Needs you**: every case that waits for a person (below), each with its buttons. **Up next**: the idea queue of every line in the order they get made; drag to reorder (`topics move`), add, cancel, bring back, write the script first. **Table**: every video with filters. |
| **Publishing calendar** | Month, Week and Day; By status; Table; Ready, no slot. Filters (channel, type, platform, status, when, search) and saved views (`view save`). Free posting times show as free slots. Drag a post to another day or slot to move it (`post move`), with Undo in the toast; the menu on each post has Open, Move… (a dialog with the next free times), Post now, Unschedule and Copy links; press M on a focused post to move it. **Fill free slots** books Ready videos into free times (`post fill`, dry run first). Banners say when publishing is off or a platform is signed out. |
| **Side peek** | Click a post or a video. Properties, the player, the timeline of each step, the script. For a post: pick a cover from frames of the video or upload one (`post frames`, `post cover`), write the caption, one for every platform or one each (`post caption`), and Move, Post now, Unschedule. Esc closes it, ↑/↓ steps to the next one, "Open as full page" gives it its own link. |
| **Channel page** | `#/channel/<slug>`: on or off, the accounts it posts to, posting times (`channel slots`), auto or hold (`channel posting`), review, daily limit. Controls whose command is missing in this build are disabled with a note. |
| **Settings** | General, Connections (connect, pause, reconnect or disconnect accounts; Postiz; Telegram), Channels, Notifications, Budget, Workers. |
| **Phone** | Under 600 px the calendar is a list by day and the sidebar becomes a top bar. |

The first visit shows a short welcome and a Getting started list (turn a line on, watch your first video,
book a post, connect an account). The page remembers it in the `ui_state` table.

Links: `#/floor`, `#/calendar`, `#/channel/<slug>`, `#/video/<id>`, `#/post/<id>`, `#/settings/<tab>`.

## Needs you

`./studio.sh needs list --json` gives the same list as the page (`studio/needs.py`).

| Case | Buttons |
|---|---|
| Held for your review (channel `review.human: true`) | Watch and approve (`story approve <id>`), Redo it with a note (`story redo <id> --notes "..."`) |
| A video failed or gave up (last 7 days) | Try again (`story retry`) or Redo it, Skip this video (`story stop`), See the error |
| A post failed on a platform | Retry, Skip (`post retry` / `post skip`, when the build has them), Open the post |
| An account is signed out | Reconnect, Post without it (`account pause`) |
| A season plan waits | Read the plan, Approve (`season approve <slug> <n>`) |
| Spend reached the daily limit | Raise the limit (`budget set --daily N [--channel slug]`), Wait for tomorrow |
| Claude hit its usage limit | Use an API key (`auth key`), Wait |
| A line is low on ideas | Find 20 more, Add my own |

### The review gate

With `review.human: true` in a channel, a finished video is not published until a person approves it:
the publish step waits (it checks again every day) and the video shows under Needs you. `story approve`
lets it go on. `story redo --notes` throws away the script and everything after it and writes the script
again with your notes added to the review notes.

## Add video

**Add video** on the Factory floor and the Publishing calendar adds a video you made yourself. Drop the
file, pick the channel (and the format, if the channel makes both), write the title and caption, and say
when: the next free time, now, a time, or keep it Ready. It becomes a finished video of that channel and
is booked like any other, but it never counts toward the channel's pace. A wrong shape or length is a
warning, not a refusal. The file goes to `POST /api/videos/upload` (the file is the body; channel, title,
caption, format, when and name in the query; 1 GB at most). The same from the terminal: `video add`.

## An uploaded post that is not live yet

A post handed to the publisher stays changeable until it is live. Its side peek shows an "Uploaded, not
live yet" note that lists what each platform can still change. Caption, settings, removing a platform
and delete go to every platform that has it; adding a platform is refused (copy the post instead) and
the cover is fixed. What each platform allows:

| Platform | After the upload |
|---|---|
| Not sent yet | everything: the next step sends the new text |
| YouTube | title, description, tags, privacy, made for kids; delete removes the video |
| Facebook | description and title; delete removes the Reel |
| Instagram | caption (a new container is made); delete drops the container |
| TikTok | nothing once sent: change it in the TikTok app |
| Postiz | caption and settings are sent again; delete removes the whole Postiz post |

`post show --json` gives the same under `release` (`studio/release.py`).

## How it runs

- The `dashboard` service in `compose.yaml`: the same `reel-studio:local` image, command `studio dashboard`.
  No new image. Migration `010_ui.sql` adds `saved_views`, `ui_state`, `topic_order` and `stories.source`.
- It uses the same `DATABASE_URL`, storage, `studio.yaml` and `channels/` as the other services.
- Writes that change a yaml file (`budget set`, `channel slots`, `channel posting`) need write access to
  `studio.yaml` and `channels/`. Compose mounts them read-only, so in the stack the page answers with the
  command to run in a terminal instead.
- Covers, frames and videos come from storage (the `studio-data` volume, or the bucket when `STORAGE_PROVIDER=s3`).
  Picked covers are saved as `cover.jpg` (the rendered one stays as `cover.render.jpg`), captions as
  `post.txt` or, one per platform, `captions.json`, next to the video.
- Same healthcheck (`studio health`) and limits (0.5 CPU, 512 MB) as the other light services.
- The page refreshes itself every 15 seconds while the tab is visible (the calendar reloads after each change).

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
| `DASHBOARD_HOSTS` | (none) | More Host names the page answers to, comma-separated (your own tunnel or proxy). |
| `DASHBOARD_PUBLIC_URL` | (none) | The dashboard's public address (`tunnel dashboard`). Every page there asks for the login. |
| `DASHBOARD_POSTIZ_REFRESH` | `300` | Seconds between Postiz checks (at least 60). |

Run `docker compose up -d dashboard` after a change. Outside Docker: `studio dashboard [--host 0.0.0.0] [--port 4020]`.

## Decisions

Made 2026-12-02:

1. Phase 1 was view-only. Since the redesign (2026-12) the page is read-write, behind the sign-in, the local Host check and a per-run token (see Security).
2. No users and no passwords in phase 1. It binds to `127.0.0.1:4020`; anything wider is the user's own choice and risk.
3. The real post state comes from Postiz in phase 1, within its rate limit.
4. Up next is shown, using the orchestrator's own rules, so the first rows are what starts next.
