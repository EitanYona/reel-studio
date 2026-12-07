# Direct Connect: posting to YouTube, Facebook, Instagram and TikTok

`publish.provider: direct` (`PUBLISH_PROVIDER=direct`, the default) posts through accounts reel-studio
connects itself. A channel with no account connected finishes its videos unposted; they wait in Ready.

reel-studio runs on your machine and has no server of its own, so **you register your own developer
app on each platform** and give reel-studio its id and secret. That takes about ten minutes per
platform, once. Your app only ever posts to your own accounts, so none of them needs app review
(TikTok is the exception: see below).

## In short

```sh
./studio.sh auth youtube-app        # client id, then the secret in a hidden prompt; prints the redirect URI
./studio.sh up                      # the stack picks up the new keys
./studio.sh account connect youtube --channel space-facts
./studio.sh account list
```

`account connect` prints a sign-in address. Open it, sign in, allow. The platform sends the browser
back to your tunnel address (`https://<your-address>/oauth/<app>/callback`), which reaches this
computer's sign-in port and finishes the sign-in; the command waits for it. When several accounts are
offered (YouTube channels, Facebook Pages, Instagram accounts), it lists them:
`./studio.sh account pick <pending> <id>`.

If the tunnel isn't running, the browser ends on a page that doesn't load. Copy its address:
`./studio.sh account finish <pending> --url '<that address>'`.

## Tunnel

None of the platforms accept `http://localhost` as the address they send you back to after you sign
in, so this computer needs a public https address first. You set it up once; it only has to be
running while you connect or reconnect an account (Meta asks again about every 60 days). Posting
doesn't use it.

The tunnel goes to port **4021**, the sign-in port. It answers only the platforms' sign-in callbacks
(`/oauth/<app>/callback`) and `/oauth/ping`; the dashboard (4020), its files and its API are not
reachable through it.

**The quick way:** in Claude Code, type `/connect` and it does this whole page with you. Or run
`./setup.sh --connect`: the setup chat opens on its Go live step and walks you through the address and
the app with buttons (keys still go into a hidden Terminal prompt). Or let the
studio make the tunnel (it installs the tool with Homebrew if needed):

```sh
./studio.sh tunnel auto --tool ngrok --domain <your-domain>.ngrok-free.app      # asks for the authtoken, hidden
./studio.sh tunnel auto --tool cloudflare --hostname studio.yourdomain.com     # opens the Cloudflare login once
./studio.sh tunnel start        # while you sign in; ./studio.sh tunnel stop after
./studio.sh connect check meta  # tunnel, app keys and the redirect URI to register, with a fix per failure
```

By hand:

1. Get an address that never changes. Either:
   - **Cloudflare** (free, needs a domain on Cloudflare): Zero Trust → Networks → Tunnels → Create a
     tunnel, install `cloudflared` as it shows, then add a public hostname such as
     `studio.yourdomain.com` → `http://localhost:4021`.
   - **ngrok** (no domain needed): sign up, claim your free static domain, then
     `ngrok http --url=<your-domain>.ngrok-free.app 4021`.

   Don't use a `trycloudflare.com` quick tunnel: its address changes every time it starts, and the
   address you register with the platforms would stop working.
2. Save it and test it:
   ```sh
   ./studio.sh tunnel set https://studio.yourdomain.com
   ./studio.sh tunnel check
   ```
   `tunnel status` shows the address and the callback addresses; `tunnel clear` forgets it.
3. Register these in your apps (exactly):

| App | Redirect URI |
|---|---|
| Google (YouTube) | `https://<your-address>/oauth/youtube/callback` |
| Meta (Facebook + Instagram) | `https://<your-address>/oauth/meta/callback` |
| TikTok | `https://<your-address>/oauth/tiktok/callback` |

## YouTube

1. [console.cloud.google.com](https://console.cloud.google.com): create a project, enable **YouTube
   Data API v3** and **YouTube Analytics API**.
2. OAuth consent screen: External, add yourself as a test user, then **Publish app** ("In
   production"). While it says "Testing", Google ends the sign-in after 7 days. You'll see an
   "unverified app" warning when you sign in; that's your own app, continue.
3. Credentials → Create OAuth client ID → **Web application**. Under Authorized redirect URIs add
   `https://<your-address>/oauth/youtube/callback`. Copy the client id and secret.
4. `./studio.sh auth youtube-app` and paste them.

Scopes: `youtube.upload` (upload and thumbnails), `youtube.readonly` (to list your channels and read
view counts) and `yt-analytics.readonly` (Analytics: average % watched, subscribers gained, where viewers
drop off, traffic sources, countries and ages per video). An account connected before 2026-12-07 lacks the
last one: it still posts, and Analytics asks to reconnect it.
Each project has 100 uploads a day (`videos.insert` has its own quota bucket since 2026-06-01).

## Meta

One app and one sign-in serve both Facebook Pages and Instagram.

1. [developers.facebook.com](https://developers.facebook.com/apps): Create app → "Other" → type
   **Business**. Add the **Facebook Login** product.
2. Facebook Login → Settings → Valid OAuth Redirect URIs: `https://<your-address>/oauth/meta/callback`.
   In Development mode the app works for the accounts that are its admins, developers or testers (you).
3. App settings → Basic: copy App ID and App Secret. `./studio.sh auth meta-app`.
4. Instagram must be a **Professional** account (Business or Creator) linked to a Facebook Page you
   manage. A personal account can't post through the API.

Permissions asked: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`,
`business_management`, `instagram_basic`, `instagram_content_publish`, and for Analytics
`instagram_manage_insights` and `read_insights` (optional, since 2026-12-07: Reel views, reach, saves, shares,
watch time and Facebook's drop-off curve). Leave them all ticked. If the app doesn't list the two
insights permissions yet, add them to its use cases (App dashboard → Use cases → Customize → Permissions)
or Facebook refuses the sign-in. reel-studio asks for them only after
`./studio.sh analytics access meta --on` (then `./studio.sh up` and reconnect each account).

The sign-in gives a long-lived user token (about 60 days) and from it a Page token that doesn't
expire. Plan on Meta asking you to sign in again about every 60 days: `account list` shows the date.

## TikTok

1. [developers.tiktok.com](https://developers.tiktok.com): create an app, add **Login Kit** (platform:
   Web) and **Content Posting API** with **Direct Post** on.
2. Login Kit → Web → Redirect URI: `https://<your-address>/oauth/tiktok/callback`. Scopes: `user.info.basic`, `video.publish`,
   and for Analytics `video.list` and `user.info.stats` (add them under Scopes; TikTok refuses a sign-in
   that asks for a scope the app doesn't have). reel-studio asks for them only after
   `./studio.sh analytics access tiktok --on` (then `./studio.sh up` and reconnect).
3. Copy the Client key and Client secret. `./studio.sh auth tiktok-app`.

**Until TikTok audits your app, every post is private (`SELF_ONLY`)** and your TikTok account must
itself be private. That is TikTok's rule for unaudited apps; reel-studio posts `SELF_ONLY` unless a
channel's platform entry sets `settings: {privacy_level: PUBLIC_TO_EVERYONE}` after the audit.
TikTok allows about 15 direct posts per creator a day.

## Accounts

| Command | Does |
|---|---|
| `account list` | Accounts, state (`connected`, `expired`, `paused`), channels they post for, sign-in end date |
| `account assign <id> <slug>… [--include-booked]` | Channels that post there. New videos from now on; `--include-booked` also the posts already booked |
| `account unassign <id> <slug>` | Stop a channel posting there |
| `account pause <id>` / `resume <id>` | Posts skip a paused account |
| `account reconnect <id>` | Sign in again; posts that waited go back in the queue |
| `account disconnect <id> --yes` | Deletes its tokens; says how many booked posts stop going there |

`account connect` errors carry a `kind`: `cancelled`, `personal_instagram`, `no_page`,
`permission_missing`, `already_connected`, `wrong_account` (reconnect as someone else), `no_app`.

## When posts go out

The story's publish job hands a post to Direct Connect **six hours before its time**
(`publish.direct.handoff_minutes`, 360; a channel's `publish.handoff_minutes` wins). Then:

| Platform | At handoff | At the slot |
|---|---|---|
| YouTube | nothing | Resumable upload as public; custom thumbnail once processing succeeded |
| Facebook | nothing | Reels start → upload → finish with `video_state=PUBLISHED`; cover via `/thumbnails` |
| Instagram | Container built and the video uploaded (at most 23 hours ahead: containers expire after 24) | `media_publish`, after checking `content_publishing_limit` |
| TikTok | nothing | `creator_info`, then upload (`FILE_UPLOAD`) and publish |

We post every video ourselves at its time; nothing is scheduled on a platform (owner 2026-12-07:
moving a post is then only our own calendar, and YouTube needs no edit permission for it).
reel-studio itself must be running at the slot: the publish job waits (`Defer`) until the next
step is due and comes back. A post that is late by more than `publish.late_minutes` (stack was
down) gets a new slot.

Until every platform is done the post stays `scheduled`, so `post move` still works. A platform
that does not have the video yet simply goes at the new time. A video uploaded before 2026-12-07
and still held by YouTube follows the new time (`videos.update`, which needs the
`youtube.force-ssl` scope; a 403 `insufficientPermissions` means: change it in YouTube Studio);
a held Facebook Reel is asked for it too (not documented for Reels, best effort:
the target's `move_error` keeps Facebook's answer when it kept the old time). `post unschedule` after the handoff does not pull
back a video YouTube or Facebook already hold for their time.

After the post is `handed`, `post move`, `post now` and `post undo` still work while a platform
holds it for its time or has not received it yet (`scheduler.held`). A platform without the video
needs no call; one holding it is asked first (YouTube: a new
`publishAt`, or public at once for `post now`; Facebook: a new time, at least 10 minutes ahead) and
changes the post's time here only when at least one platform took it. A platform that kept the old
time is named in the answer; when none could, nothing changes and the command says why.
`post caption`, `post settings`, `post platforms --remove` and `post delete --yes` also work until the
post is live: YouTube takes title, description, tags and privacy (delete removes the video), Facebook
description and title (delete removes the Reel), Instagram a new caption (a new container); TikTok
changes nothing once sent. The table is in `studio/release.py`.

A finished video that never got a post (a look test, or one made while the channel had no publisher
or no platforms) is posted with `post add <story> [--to now|next|WHEN]`, or the dashboard's Post it
button.

Each platform has its own row in `post_targets` (`queued`, `uploading`, `processing`, `ready`,
`scheduled`, `sent`, `live`, `waiting_account`, `failed`, `skipped`) with the platform's error text
verbatim. One platform failing doesn't stop the others. A token the platform refuses (and a refresh
can't fix) marks the account `expired` and its posts `waiting_account`; `account reconnect` puts
them back. Quotas (YouTube upload limit, Instagram's 24-hour cap) wait and try again later.

Covers: YouTube and Facebook get `cover.jpg`. Instagram and TikTok take a frame: the post's
`cover_frame_s` (or `frame_s`) becomes `thumb_offset` / `video_cover_timestamp_ms`; without one
they use their default frame. AI disclosure is on by default (`containsSyntheticMedia`,
`is_ai_generated`, `is_aigc`); a platform entry can set `settings: {ai_disclosure: false}`.

## Tokens

Tokens never go in the database or a page. They live in `secrets/accounts/<ref>.json` on the stack's
data volume (`ACCOUNTS_DIR`, default `$STORAGE_PATH/secrets/accounts`), mode 0600, encrypted with
`ACCOUNTS_KEY` from `.env`. **Back up the folder and the key together**; one without the other is
useless. The image has no `cryptography` package, so the store uses the standard library:
HMAC-SHA256 in counter mode as the keystream and an HMAC-SHA256 tag (encrypt-then-MAC, keys derived
with HKDF). Access tokens are refreshed before each use: Google (1 hour), TikTok (2 hours; the
refresh token rotates and the new one is stored).

## Checked against the official docs (2026-12-05)

- **TikTok PKCE**: the desktop Login Kit page says to use the **hex** encoding of SHA-256 for
  `code_challenge`, not base64url. Redirect URIs for desktop must be `localhost`/`127.0.0.1` with a
  port (a `*` wildcard port is allowed). reel-studio sends hex.
- **Localhost redirects**: in practice none of the platforms accepted `http://localhost` (owner,
  2026-12-05), so every sign-in goes through the tunnel's https address.
- **TikTok on the web flow**: reel-studio still sends a hex PKCE challenge (from the desktop page);
  not yet tried against a live web-registered app.
- **Instagram publishing limit**: the `content_publishing_limit` reference says `quota_total` is
  currently **50** per 24 hours (`quota_duration` 86400). reel-studio reads it before every post
  rather than assuming a number.
- **Facebook Reels covers**: the Reels publishing guide documents no thumbnail parameter; the
  Video `/thumbnails` edge (`source`, `is_preferred`) doesn't mention Reels. reel-studio calls it
  after `finish` and records "refused" without failing the post when Facebook says no.
- **Facebook Reels**: `scheduled_publish_time` must be 10 minutes to 29 days ahead; 30 API reels per
  Page per 24 hours; 3–90 s. Moving a scheduled Reel's time is not documented.

Not verified without real developer apps: the full sign-in on each platform, `thumbnails.set` on
Shorts, the Facebook cover and time change, TikTok chunk handling on large files, and the exact
error texts (tests use recorded shapes from the docs).
