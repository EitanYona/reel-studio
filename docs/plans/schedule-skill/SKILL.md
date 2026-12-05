---
name: schedule
description: See and change the reel-studio posting schedule through the studio's command line. Use whenever the user asks what is going out and when, or to move, book, hold, unschedule, fill, post now or undo a post ("move Friday's Venus video to Saturday", "what posts tomorrow?", "hold the Mars one", "put it back"). Never use a browser for this.
---

# The posting schedule

reel-studio keeps its own schedule. A finished video is **booked** into one of its channel's posting
times and stays changeable until it is handed to the publisher, a few minutes before its time.
Change it only with `./studio.sh post …` from the reel-studio folder. Never click through the
dashboard or any website to do this.

## Statuses

| Status | Means | Can change? |
|---|---|---|
| `ready` | finished, no time yet ("Ready, no slot") | yes |
| `scheduled` | has a time, still ours | yes |
| `handed` | given to the publisher | no: say it must be changed in the publisher |

## Commands (always add `--json` and read the JSON)

| Ask | Command |
|---|---|
| What's going out? | `./studio.sh post list --json` (add `--free` for empty times, `--channel`, `--since tomorrow --until sun`, `--status ready`) |
| One post and its history | `./studio.sh post show <post> --json` |
| Move a post | `./studio.sh post move <post> --to "<when>" --by claude --json` |
| Give a Ready post a time | `./studio.sh post book <post> [--to "<when>"] --by claude --json` |
| Take its time away (keeps the video) | `./studio.sh post unschedule <post> --by claude --json` |
| Book everything that waits | `./studio.sh post fill [--channel <slug>] --by claude --json` |
| Post it now | `./studio.sh post now <post> --yes --by claude --json` |
| What changed, who did it | `./studio.sh post changes --json` |
| Undo a change | `./studio.sh post undo <change_id> --by claude --json` |

`<post>` is an id (`12` or `#12`), `story:<id>`, or words from the title (`"day on venus"`).
`<when>` is in the channel's time zone: `"2026-12-12 10:30"`, `"sat 10:30"`, `"tomorrow 14:00"`,
`sat` (that day's first free posting time) or `next` (the next free one).

## How to work

1. **Look first.** For anything vague ("the Venus one", "Friday's"), run `post list --json` and pick
   the post from it.
2. **Dry run, show, then do.** Run the write command with `--dry-run --json`, tell the user in one line
   what will change ("A day on Venus: Fri 11 Dec 17:00 → Sat 12 Dec 10:30"), then run it without
   `--dry-run`. Skip the confirmation only when the user's request was exact and changes one post.
3. **Always pass `--by claude`**, so the change log and the dashboard show that Claude made it.
4. **`post now` and anything that touches many posts** (`fill`, a list of moves): ask the user first,
   every time. `post now` needs `--yes`.
5. **When it fails, read `error`, `hint` and `candidates`.**
   - `"N posts match"`: show the candidates (title and time) and ask which one.
   - `"… is taken by post N"`: offer the free times from `candidates`.
   - `"already handed to the publisher"`: it can't be changed here any more; say so.
6. **After each change, tell the user the undo** (`change` in the JSON): "Undo: `./studio.sh post undo 41`".

Never edit the database, `channel.yaml` or `.env` to change the schedule. Posting times and other
channel settings change through `./studio.sh channel …` commands (see `AGENTS.md`).
