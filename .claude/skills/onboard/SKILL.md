---
name: onboard
description: >
  Set up reel-studio and make the user's first video: install, connect Claude, create a channel
  from a niche, preview one real video, then go live. Use for /onboard, "set up reel-studio",
  "make my first channel", "get started".
---

# Onboard

Goal: the user's first real preview video in about 10 minutes. Then, only if they like it,
switch the channel on and connect publishing.

## Start with the browser chat

By default, onboarding happens in the setup chat with Rocco, not here. Run `./setup.sh --gui` in the
background (it opens http://localhost:4019 in the user's browser), tell the user in one line to answer
Rocco there, and stop. Follow the steps below in this conversation only when the user asks to do it
here, or when the chat can't start (it prints why: no Python 3.9+, no browser on a remote machine).

## Rules

- Everything goes through `./studio.sh <command> --json`. Never edit files, never read `.env`,
  never run `docker` or `cat` on config yourself. If a command fails, read its `error` and `hint`,
  fix or tell the user in one sentence.
- Secrets never go in the chat. When a token or key is needed, tell the user to run the `auth`
  command in their own terminal (a hidden prompt). If they paste one into the chat anyway, don't use
  it: tell them to revoke it and create a new one.
- One question at a time, short. Offer the default; accept "you choose". Don't explain internals.
- Long commands (`init`, `up`, `preview`) take minutes: run them in the background and keep talking.

## Steps

1. **Check the machine.** Run `./studio.sh detect --json`.
   - No Docker or not running: tell the user to install/start Docker Desktop, then stop.
   - `env_file` false: start `./studio.sh init --llm claude-code --json` in the background
     (default: the Claude subscription). Use `--llm anthropic` only if the user says they have an
     API key, `--llm fake` only if they want a dry run with no Claude at all.
   - Stack already running and a channel exists: ask whether to add another channel or check
     `./studio.sh status --json`.
2. **Connect Claude** (skip for `--llm fake`, or when `./studio.sh auth status --json` shows it set).
   Tell the user: "In a terminal in this folder, run `claude setup-token`, then
   `./studio.sh auth claude` and paste the token there." (API key: `./studio.sh auth key`.)
   Wait until they say done, then confirm with `./studio.sh auth status --json`.
3. **Ask, in this order**, while the stack builds:
   1. What is the channel about, and who is it for? (one answer gives niche and audience)
      Then: "What language should the narrator speak?" (suggest the one they write in). Pass it as
      `--language` (`en`, `he`, ...). Kokoro speaks English only: for another language they connect
      `./studio.sh auth elevenlabs` (or `auth openai`) before step 4.
   2. Format: **Shorts/Reels** (vertical 9:16, under 60 s; YouTube Shorts, Instagram, TikTok,
      Facebook), **long** (16:9, about 6 to 10 minutes; YouTube) or **both**. Say that both costs
      much more Claude usage. Default: Shorts.
      Or **series** (9:16 episodes of one story, posted in order: `--format series --episodes N`, 2 to 12, default 4; `--per-day` = episodes a day).
   3. How often: Shorts per day (default 3), long videos per week (default 2).
   4. Look: run `./studio.sh looks preview --json`, give the user the PNG paths to open and one line
      per look from its description. Default: midnight.
   5. Preview first (default) or post right away?
4. **Create the channel.** Pick a short slug from the niche (lowercase, dashes). Run
   `./studio.sh channel create <slug> --niche "..." --audience "..." --format shorts|long|both
   --per-day N --per-week N --look NAME --language CODE --json` (add `--timezone` if the user mentioned where they
   live). Then `./studio.sh topics generate <slug> --count 20 --json` and show 5 of the topics in
   one line. If the user wants changes, use `./studio.sh topics add <slug> "..." --json` or
   generate again.
5. **Wait for the stack.** When `init` finishes (or run `./studio.sh up --json`), run
   `./studio.sh doctor --json`. Follow each failed check's `fix`. Don't continue until it passes.
6. **Preview.** Run `./studio.sh preview <slug> --json` in the background (a few minutes; for long
   videos only the first minute is made). Give the user the `file` (the video) to open. Ask if
   they like it. If not, ask what to change in one question, apply it with
   `./studio.sh channel create <slug> ... --update --json` and preview again.
7. **Go live** (only after a yes, or right away if they chose "post right away" in 3.5):
   - `./studio.sh channel on <slug> --json`. The channel now makes videos at the chosen pace.
   - Publishing: ask "Post straight to each platform (your own apps, free) or through Postiz?"
     Direct: follow the `connect` skill (.claude/skills/connect/SKILL.md) for each platform.
     Postiz: run `./studio.sh publish connect --json` and walk the user through its steps, one
     at a time. The Postiz key goes in with `./studio.sh auth postiz` in their terminal. Check with
     `./studio.sh publish status --json`. Without publishing, videos stay in storage and the user
     gets them with `./studio.sh export <story> --out previews --json`.
8. **Finish** with three lines: what runs now, how to check it (`./studio.sh status`), how to
   stop it (`./studio.sh down`).
