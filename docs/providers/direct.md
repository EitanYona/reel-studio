# Direct Connect: posting to YouTube, Facebook, Instagram and TikTok without Postiz

`publish.provider: direct` (`PUBLISH_PROVIDER=direct`) posts through accounts reel-studio connects
itself. Postiz stays selectable (`postiz`).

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
back to the dashboard (`http://localhost:4020/oauth/<app>/callback`), which finishes the sign-in;
the command waits for it. When several accounts are offered (YouTube channels, Facebook Pages,
Instagram accounts), it lists them: `./studio.sh account pick <pending> <id>`.

Without the dashboard running, the browser ends on a page that doesn't load. Copy its address:
`./studio.sh account finish <pending> --url '<that address>'`.

Redirect URIs to register in your apps (exactly, including `http` and the port):

| App | Redirect URI |
|---|---|
| Google (YouTube) | `http://localhost:4020/oauth/youtube/callback` (Desktop clients accept any loopback address; nothing to register) |
| Meta (Facebook + Instagram) | `http://localhost:4020/oauth/meta/callback` |
| TikTok | `http://localhost:4020/oauth/tiktok/callback` |

If you reach the dashboard at another address, set `DASHBOARD_PUBLIC_URL` and register that instead.

## YouTube

1. [console.cloud.google.com](https://console.cloud.google.com): create a project, enable **YouTube
   Data API v3**.
2. OAuth consent screen: External, add yourself as a test user, then **Publish app** ("In
   production"). While it says "Testing", Google ends the sign-in after 7 days. You'll see an
   "unverified app" warning when you sign in; that's your own app, continue.
3. Credentials → Create OAuth client ID → **Desktop app**. Copy the client id and secret.
4. `./studio.sh auth youtube-app` and paste them.

Scopes: `youtube.upload` (upload and thumbnails) and `youtube.readonly` (to list your channels).
Each project has 100 uploads a day (`videos.insert` has its own quota bucket since 2026-06-01).

## Meta

One app and one sign-in serve both Facebook Pages and Instagram.

1. [developers.facebook.com](https://developers.facebook.com/apps): Create app → "Other" → type
   **Business**. Add the **Facebook Login** product.
2. Facebook Login → Settings → Valid OAuth Redirect URIs: `http://localhost:4020/oauth/meta/callback`.
   Keep the app in **Development** mode: Meta accepts `http://localhost` redirects only there, and
   in Development mode it works for the accounts that are admins, developers or testers of the app
   (you).
3. App settings → Basic: copy App ID and App Secret. `./studio.sh auth meta-app`.
4. Instagram must be a **Professional** account (Business or Creator) linked to a Facebook Page you
   manage. A personal account can't post through the API.

Permissions asked: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`,
`business_management`, `instagram_basic`, `instagram_content_publish`. Leave them all ticked.

The sign-in gives a long-lived user token (about 60 days) and from it a Page token that doesn't
expire. Plan on Meta asking you to sign in again about every 60 days: `account list` shows the date.

## TikTok

1. [developers.tiktok.com](https://developers.tiktok.com): create an app, add **Login Kit** (platform:
   Desktop) and **Content Posting API** with **Direct Post** on.
2. Redirect URI: `http://localhost:4020/oauth/tiktok/callback`. Scopes: `user.info.basic`, `video.publish`.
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
| YouTube | Resumable upload as private with `publishAt`; custom thumbnail once processing succeeded | YouTube publishes it itself |
| Facebook | Reels start → upload → finish with `video_state=SCHEDULED` + `scheduled_publish_time`; cover via `/thumbnails` | Facebook publishes it itself |
| Instagram | Container built and the video uploaded (at most 23 hours ahead: containers expire after 24) | `media_publish`, after checking `content_publishing_limit` |
| TikTok | nothing | `creator_info`, then upload (`FILE_UPLOAD`) and publish |

For Instagram and TikTok reel-studio itself must be running at the slot: the publish job waits
(`Defer`) until the next step is due and comes back. A post that is late by more than
`publish.late_minutes` (stack was down) gets a new slot. YouTube and Facebook go out even if the
machine sleeps.

Until every platform is done the post stays `scheduled`, so `post move` still works: YouTube follows
the new time (`videos.update`); Facebook is asked for it too (not documented for Reels, best effort:
the target's `move_error` keeps Facebook's answer when it kept the old time). `post unschedule` after the handoff does not pull
back a video YouTube or Facebook already hold for their time.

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
- **Meta localhost redirect**: Meta has required HTTPS for Facebook Login since 2018 except for
  `localhost` while the app is in Development mode; the URI must still be listed under Valid OAuth
  Redirect URIs. Not tested against a live app.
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
