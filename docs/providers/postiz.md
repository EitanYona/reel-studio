# Publishing with Postiz

reel-studio can schedule finished videos on your social accounts through
[Postiz](https://docs.postiz.com), a self-hosted social media scheduler.

Postiz is separate software, licensed AGPL-3.0 by its authors. reel-studio does not bundle or
modify it; it only calls the Postiz public HTTP API.

## 1. Run Postiz

Either run it yourself following https://docs.postiz.com, or use the optional
`compose.postiz.yml` in this repo, which runs the official, unmodified images as a separate
compose project:

```sh
docker compose -f compose.postiz.yml -p postiz --env-file postiz.env up -d
```

It needs about **4 GB of free memory** for Docker on top of reel-studio (Postiz brings Elasticsearch, Temporal, two Postgres and Redis). With less, the Postiz backend is killed (exit 137) and its API answers 502; on Docker Desktop raise Settings → Resources → Memory, or run Postiz on another machine.

`postiz.env` holds `POSTIZ_JWT_SECRET`, `POSTIZ_DB_PASSWORD` and optionally `POSTIZ_PUBLIC_URL`
(default `http://localhost:4007`). `./setup.sh` generates it for you.

## 2. Connect your accounts and get an API key

1. Open Postiz (http://localhost:4007), create your account.
2. Add your channels (YouTube, TikTok, Instagram, ...). Each platform needs its app credentials
   set in Postiz; see the Postiz docs per provider.
3. Settings → Developers → Public API: copy the API key.

## 3. Point reel-studio at it

In `.env` (or answer the Postiz question in `./setup.sh`):

```sh
PUBLISH_PROVIDER=postiz
POSTIZ_URL=http://host.docker.internal:4007/api   # the Postiz backend URL, including /api
POSTIZ_API_KEY=...                                # from step 2
```

`POSTIZ_URL` may also end in `/public/v1`. Run `studio doctor`: it should print something like
`postiz at http://host.docker.internal:4007/api, 3 channels: youtube, tiktok, instagram-standalone`.

## 4. Choose where each channel posts

In the channel's `channel.yaml`:

```yaml
publish:
  timezone: Europe/Berlin
  slots: ["09:00", "18:30"]     # local times a video may go out
  days_ahead: 7                 # how far ahead to fill slots
  platforms:
    - platform: youtube
      account: "My channel"     # optional: Postiz channel name or id, when you have several
      settings: {type: unlisted}
    - platform: tiktok
    - platform: instagram       # also matches instagram-standalone
```

`platform` is the Postiz provider identifier (`youtube`, `tiktok`, `instagram`, `x`, `linkedin`,
...). `instagram` also matches `instagram-standalone`, and `tiktok` also matches
`tiktok-business`. Disabled channels are skipped. If no connected channel matches, the publish
job fails with a message naming the platform (it is not retried; fix the config or connect it).

### Default settings per platform

`settings:` in an entry overrides these:

| platform | defaults |
|---|---|
| youtube | `title`: the story title (max 100 chars), `type: public` |
| tiktok, tiktok-business | `privacy_level: PUBLIC_TO_EVERYONE`, `duet: false`, `stitch: false`, `comment: true`, `autoAddMusic: "no"`, `brand_content_toggle: false`, `brand_organic_toggle: false`, `content_posting_method: DIRECT_POST` |
| instagram, instagram-standalone | `post_type: post` (an mp4 post becomes a Reel) |
| x | `who_can_reply_post: everyone` |
| others | none |

## Numbers (metrics)

With `metrics.provider: auto` (the default) the studio reads each post's numbers back from Postiz
at 1h, 24h, 72h and 7d after its slot: `GET /public/v1/analytics/post/{postId}?date=7`, once per
platform post. They land in the `post_metrics` table, which the learning loop reads.

- Labels map case-insensitively: Views/Plays → views, Likes/Reactions → likes, Comments,
  Shares, Saves, Average Seconds Watched → avg_watch_seconds, Follows → follower_delta. Every
  label Postiz returns is kept in `raw`.
- Postiz answers `[]` until the post is live; the studio retries every hour until the next
  checkpoint is due, then skips the missed one.
- Postiz gives no per-post watch time for YouTube and TikTok, so those stay empty.
- `metrics.provider: none` turns this off; `fake` makes up repeatable numbers for a local demo.

## Notes

- **Rate limit.** Postiz allows `API_LIMIT` post creations per hour per organisation (30 in the
  official compose). reel-studio makes one upload and one create call per video, covering all
  its platforms. Over the limit Postiz answers 429 and the job is retried later.
- **Media must be reachable.** With local storage (the default), Postiz serves uploads under its
  `FRONTEND_URL` and the platforms download the video from there. For real posting that URL must
  be reachable from the internet (set `POSTIZ_PUBLIC_URL` to a public HTTPS address, or configure
  Postiz with cloud storage). On `localhost` posts are scheduled but platforms cannot fetch media.
- Errors: network failures, 5xx and 429 are retried; 400/401/403/404/413 are not (check the key,
  the settings, or the video size).
