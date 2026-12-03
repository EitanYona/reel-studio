# Anonymous usage counts

Reel Studio sends a few anonymous events to PostHog so we can see how many studios are installed,
where setup gets stuck and which pipeline stages fail. It is on by default and takes one line to turn
off.

## Turn it off

Add either line to `.env` (or set it in the environment), then `./studio.sh up` again:

```
STUDIO_TELEMETRY=0
DO_NOT_TRACK=1
```

The setup chat and `init` read the same settings from the environment (`STUDIO_TELEMETRY=0 ./setup.sh`).
`scripts/smoke.sh` (the CI smoke test) and the tests always run with counts off.

## What is sent

Every event carries a random install id (`STUDIO_INSTALL_ID` in `.env`, made once; before `init`
the setup chat keeps it in `.studio-id`) and these facts about the machine: Reel Studio version, OS,
CPU type, Python version, whether it runs in Docker, and the LLM, voice and publishing provider names
(`anthropic`, `kokoro`, `postiz`, ...). PostHog makes no person profile and does no IP location lookup.

| Event | When | Extra properties |
|---|---|---|
| `studio_installed` | `init` writes an install id for the first time | llm, tts, publish |
| `studio_init` | `init` runs again | llm, tts, publish |
| `studio_started` / `studio_active` | the stack starts / once a day while it runs | number of channels, channels on, videos made, formats |
| `onboarding_started` | the setup chat opens | |
| `onboarding_step` | the chat reaches a step (`hello`, `connect`, `about`, ... `done`) | step, step_index |
| `onboarding_action` | a setup command finishes (`init`, `up`, `channel_create`, ...) | action, ok, seconds |
| `onboarding_step_failed` | a step shows an error | step |
| `onboarding_completed` | the chat hands over to the dashboard | |
| `$pageview` | a page or dashboard view opens | page, path (ids and channel names replaced by `:id` / `:slug`) |
| `click` | a button or link is clicked | element type, its id or first class, the area id, the step |
| `pipeline_stage_completed` / `pipeline_stage_failed` | a worker job ends | stage, role, format, attempt, seconds, error class name, final |
| `video_created` | a video is finished | format, preview or channel |
| `video_published` | the publish stage succeeds | platform names |

## What is never sent

Your name, email or any account, topics, scripts, captions, channel names or niches, answers typed
in the setup chat, file paths, keys or tokens, error messages, video files. Properties are checked
against a fixed list in `studio/telemetry.py` (`ALLOWED_PROPS`) and anything else is dropped before
sending; the web pages can only send the events listed above, through their own local server.

## Settings

| Setting | Default | |
|---|---|---|
| `STUDIO_TELEMETRY` | on | `0`, `off`, `false` or `no` turns it off |
| `DO_NOT_TRACK` | | `1` turns it off |
| `POSTHOG_KEY` | the project key | send to your own PostHog project instead |
| `POSTHOG_HOST` | `https://us.i.posthog.com` | e.g. `https://eu.i.posthog.com` or your own PostHog |

Events go out in the background with a three-second timeout; a failed send is ignored and never
slows or fails a job.
