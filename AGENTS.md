# Operating reel-studio (for Claude and advanced users)

reel-studio is run through one command line: `./studio.sh <command>` in the repo folder. The only
GUI is the first-setup chat (`./setup.sh`): on a new install (no `.setup-done`, only the `demo`
channel), an agent starts it first with `./setup.sh --gui` and sends the user to it. The full reference is [docs/cli.md](docs/cli.md) (generated from the code; `./studio.sh help
--json` gives the same as JSON).

## Rules

- **Use the CLI, not the files.** Only the CLI writes `.env`, `channel.yaml` and topic files, and it
  validates before writing. Don't edit them by hand when a command exists for the change.
- **Add `--json`** when a program or an agent reads the output: stdout is exactly one object,
  `{"ok": true, ...}` or `{"ok": false, "error": "...", "hint": "..."}` with exit status 1.
- **Never handle secrets.** Don't read, print or edit `.env`. Tokens and keys go in only through
  `./studio.sh auth claude` (or `auth key`, ...), which asks in a hidden terminal prompt (scripts: `--from-env VAR`).
  `./studio.sh auth status --json` shows which are set, as booleans.
- **Commands are idempotent.** Running one twice with the same flags changes nothing the second time.
- **A running stack uses the configured Claude plan or API key.** Stop it with `./studio.sh down`
  when you are done testing.

## Common tasks

| Task | Command |
|---|---|
| What does this machine have? | `./studio.sh detect --json` |
| First setup, in the browser | `./setup.sh` (chat with Rocco; `--terminal` for the old flow, `python3 -m studio.onboard --fake` to try it without installing) |
| First install (writes `.env`, starts the stack) | `./studio.sh init --llm claude-code --json` |
| Connect Claude (user runs it in a terminal) | `./studio.sh auth claude --create` (runs the user's own `claude setup-token`, one approval in the browser, saves the token itself; skill channels' agent workers need it, and the setup chat does it at the Claude step), `./studio.sh auth claude-code --json` (is the user's own `claude` login usable) or `./studio.sh auth key` (checked with Anthropic before saving; `auth check anthropic --json` re-checks) |
| Start / stop the stack | `./studio.sh up --json` / `./studio.sh down --json` |
| Is everything working? | `./studio.sh doctor --json` (each failed check has a `fix`) |
| New channel from a niche | `./studio.sh channel create <slug> --niche "..." --audience "..." --format shorts --per-day 3 --look midnight --json` |
| Change a channel | the same `channel create` with `--update` |
| Turn a free-text idea into channel answers | `./studio.sh channel parse --text "..." --json`; rewrite it: `./studio.sh idea refine --text "..." --style clearer --json`; work it out: `./studio.sh idea chat --turns '[{"role":"user","text":"..."}]' --json` |
| How every video ends | `./studio.sh channel ending <slug> --ending link --ending-line "..." --ending-url https://... --json` (or the same flags on `channel create`) |
| Read the creator's website | `./studio.sh channel website <slug> https://... --json` (writes `channels/<slug>/website.md`, suggests an ending; `--no-promote`) |
| Posting times, auto or hold, days | `./studio.sh channel slots <slug> --add 09:00 --json`, `./studio.sh channel posting <slug> --hold --days mon,wed,fri --json` |
| Find and check a video skill | `./studio.sh skills list --json`, `./studio.sh channel skill-check <folder-or-URL> --format shorts --json` |
| Videos made by the user's own Claude Code skill | `channel create <slug> ... --skill <folder-or-git-URL[#subdir]> --json` (any skill the user brings, a folder with SKILL.md; renders on agent workers, which `up` adds; see docs/configuration.md#videos-made-by-your-own-skill) |
| Pick a look | `./studio.sh looks list --json`, `./studio.sh looks preview --json` (PNGs in `previews/looks/`) |
| Change single channel settings | `./studio.sh channel edit <slug> --voice am_adam --speed 1.1 --per-day 2 --lines 4-7 --platforms youtube,instagram --json` (also --name, --niche, --audience, --idea, --language, --days-ahead, --review-rounds, --human-review); prompts: `./studio.sh channel prompt <slug> writer [--set TEXT \| --reset] --json`. The dashboard's channel Settings window runs these |
| Change a channel's visual | `./studio.sh channel look <slug> --look ocean --json`, or `--skill <folder-or-git-URL> [--skill-style S]`, `--no-skill` (the dashboard's Visual row does the same through the channel helper) |
| Fill the topic bank | `./studio.sh topics generate <slug> --count 20 --json` |
| Add or list topics | `./studio.sh topics add <slug> "topic" --json`, `./studio.sh topics list <slug> --json` |
| One video now, never posted | `./studio.sh preview <slug> --json` (file in `previews/`) |
| Start / stop producing | `./studio.sh channel on <slug> --json` / `./studio.sh channel off <slug> --json` |
| Post directly: your own app per platform | `./studio.sh auth youtube-app` (or `meta-app`, `tiktok-app`; the user runs it, hidden prompt), then `./studio.sh account connect youtube --channel <slug> --json` (docs/providers/direct.md) |
| Connected accounts | `./studio.sh account list --json`; `account assign <id> <slug>… [--include-booked]`, `account pause|resume|reconnect <id>`, `account disconnect <id> --yes` |
| Make the sign-in address for the user (host) | `./studio.sh tunnel auto --tool cloudflare --hostname studio.<domain> --json` or `--tool ngrok --domain <x>.ngrok-free.app` (ngrok's authtoken: the user runs it, hidden prompt); `tunnel start` / `tunnel stop` only while signing in |
| The dashboard on the user's domain (email-and-password login) | first the account: http://localhost:4020/login or `./studio.sh users add <email>` (the user runs it, hidden prompt); then the address: `./studio.sh tunnel auto --tool cloudflare --hostname <their subdomain> --json` puts the dashboard and the platforms' callbacks on that one address (`--no-dashboard` leaves the dashboard out; older tunnels: `tunnel dashboard`, `--off` undoes it); keep `tunnel start` running; more people: `users add\|list\|password\|remove`. The whole walk-through is the `dashboard-domain` skill (`.claude/skills/dashboard-domain/`) |
| Ready to sign in? Tunnel + app keys, a fix per failure | `./studio.sh connect check meta\|youtube\|tiktok --json`; the whole walk-through is the `connect` skill (`.claude/skills/connect/`) |
| Sign-in address (the platforms refuse localhost) | `./studio.sh tunnel set https://studio.yourdomain.com --json` (a tunnel to port 4021 only), then `./studio.sh tunnel check --json`; `tunnel status`, `tunnel clear` (docs/providers/direct.md#tunnel) |
| Finish a sign-in without the dashboard | `./studio.sh account finish <pending> --url '<address the browser ended on>' --json`; several choices: `account pick <pending> <remote_id>` |
| What is happening? | `./studio.sh status --json` |
| Messages on Telegram | `./studio.sh auth telegram` (bot token from @BotFather), then `./studio.sh notify telegram link --start --json` (`url`, `qr_svg`) and `./studio.sh notify telegram link --wait --json` once the user presses Start |
| Which messages, is it working? | `./studio.sh notify events --made on --posted on --problem on --json`, `./studio.sh notify status --json`, `./studio.sh notify test --json` |
| What posts when? | `./studio.sh post list --free --json` |
| Move, book, hold or post now | `./studio.sh post move <post> --to "sat 10:30" --by claude --json` (also `post book`, `unschedule`, `fill`, `now --yes`; `--dry-run` first) |
| Swap, shift a day, retry, copy, delete | `./studio.sh post swap <a> <b>`, `post shift --day thu --amount +2h`, `post retry <post>`, `post duplicate <post>`, `post delete <post> --yes` (all `--by claude --json`, `--dry-run` first; delete works until the post is live and takes it off each platform that has it) |
| A post's platforms and settings | `./studio.sh post platforms <post> --remove tiktok`, `post settings <post> --platform youtube --title "..." --privacy unlisted`, `post preview <post>` (until it is live; after the upload a platform can only be removed, not added) |
| Undo a schedule change | `./studio.sh post changes --json`, then `./studio.sh post undo <change_id> --json` |
| What waits for a person? | `./studio.sh needs list --json` (the dashboard's Needs you) |
| Every video, by stage | `./studio.sh video list --stage making\|needs_you\|ready\|scheduled\|live\|stopped --channel <slug> --json` |
| Reorder the idea queue | `./studio.sh topics move <slug> "<idea>" --to 1 --json` |
| Review gate (`review.human: true`) | `./studio.sh story approve <id> --json`, `story redo <id> --notes "..."`, `story stop <id> --dry-run` then without it, `story retry <id>` |
| When to stop making videos | API key: `./studio.sh budget set --daily 100 [--channel <slug>] --json`; Claude subscription: `./studio.sh budget set --plan-percent 40 --json` (`off` removes either) |
| Saved calendar views | `./studio.sh view save <name> --filters '{"channel":["<slug>"]}' --json`, `view list`, `view delete <name>` |
| A post's cover and caption | `./studio.sh post frames <post> --count 6 --json`, `post cover <post> --frame 3.5 --by claude` (or `--file img.jpg`), `post caption <post> --text "..." [--platform youtube]` (the cover until handoff, the caption until it is live) |
| Add a video the user made by hand | `./studio.sh video add <slug> --file PATH --title "..." [--caption "..."] [--format shorts\|long] [--at next\|now\|"sat 10:30" \| --ready] --by claude --json` (`--dry-run` first; booked like any finished video, never counts toward the pace; wrong shape or length only warns; the dashboard's Add video does the same) |
| Get a finished video | `./studio.sh export <story_id> --out previews --json` |

## Channels

A channel has one niche, one audience and one topic bank, and makes Shorts (9:16, under 60 s),
long videos (16:9, about 6 to 10 minutes) or both (`--format both`; this costs much more). Each format
has its own pace (`--per-day` for Shorts, `--per-week` for long), posting times and platforms. The
pace is a hard production limit: an enabled channel never starts more stories than that, whether or
not publishing is set up. New channels start off; `preview` works while a channel is off.
`--format series --episodes N` makes a 9:16 serial channel instead: each topic is a premise, planned as N episodes posted in order (`--per-day` episodes a day).
Config details: [docs/configuration.md](docs/configuration.md).

## The posting schedule

A finished video is **booked** into its channel's next free posting time (or waits as `ready` when the
channel holds finished videos) and stays changeable until it is handed to the publisher
`publish.handoff_minutes` (10) before its time. After the upload and until it is live, its caption, settings
and platforms (remove only) can still change and delete still works: the change goes to each platform that
has it (TikTok locks once sent; the cover is fixed; `post show --json` has `release`, the table is in
`studio/release.py`). Change it only with the `post` commands in the table above, never in a
browser or the database; pass `--by claude` when you run it for the user, and `--dry-run` first. The
`schedule` skill (`.claude/skills/schedule/`) has the full how-to.

## When something fails

1. `./studio.sh doctor --json` and follow the `fix` of each failed check.
2. `./studio.sh status --json`: failed jobs carry their last error.
3. Still stuck: `./studio.sh report` writes a file with this computer's setup and every log, tokens hidden.
   Ask the user to send it to the reel-studio team.
4. Config errors name the file and key. Fix them with the command that wrote the file (`channel create
   --update`), then run `doctor` again. Channel and topic changes need no restart.
