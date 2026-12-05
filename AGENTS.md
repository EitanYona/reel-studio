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
  `./studio.sh auth claude` (or `auth key`, `auth postiz`, ...), which asks in a hidden terminal prompt (scripts: `--from-env VAR`).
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
| Connect Claude (user runs it in a terminal) | `./studio.sh auth claude` or `./studio.sh auth key` |
| Start / stop the stack | `./studio.sh up --json` / `./studio.sh down --json` |
| Is everything working? | `./studio.sh doctor --json` (each failed check has a `fix`) |
| New channel from a niche | `./studio.sh channel create <slug> --niche "..." --audience "..." --format shorts --per-day 3 --look midnight --json` |
| Change a channel | the same `channel create` with `--update` |
| Videos made by the user's own Claude Code skill | `channel create <slug> ... --skill <folder-or-git-URL[#subdir]> --json` (any skill the user brings, a folder with SKILL.md; renders on agent workers, which `up` adds; see docs/configuration.md#videos-made-by-your-own-skill) |
| Pick a look | `./studio.sh looks list --json`, `./studio.sh looks preview --json` (PNGs in `previews/looks/`) |
| Fill the topic bank | `./studio.sh topics generate <slug> --count 20 --json` |
| Add or list topics | `./studio.sh topics add <slug> "topic" --json`, `./studio.sh topics list <slug> --json` |
| One video now, never posted | `./studio.sh preview <slug> --json` (file in `previews/`) |
| Start / stop producing | `./studio.sh channel on <slug> --json` / `./studio.sh channel off <slug> --json` |
| Connect publishing (Postiz) | `./studio.sh publish connect --json`, then `./studio.sh auth postiz`, then `./studio.sh publish status --json` |
| What is happening? | `./studio.sh status --json` |
| Get a finished video | `./studio.sh export <story_id> --out previews --json` |

## Channels

A channel has one niche, one audience and one topic bank, and makes Shorts (9:16, under 60 s),
long videos (16:9, about 6 to 10 minutes) or both (`--format both`; this costs much more). Each format
has its own pace (`--per-day` for Shorts, `--per-week` for long), posting times and platforms. The
pace is a hard production limit: an enabled channel never starts more stories than that, whether or
not publishing is set up. New channels start off; `preview` works while a channel is off.
`--format series --episodes N` makes a 9:16 serial channel instead: each topic is a premise, planned as N episodes posted in order (`--per-day` episodes a day).
Config details: [docs/configuration.md](docs/configuration.md).

## When something fails

1. `./studio.sh doctor --json` and follow the `fix` of each failed check.
2. `./studio.sh status --json`: failed jobs carry their last error.
3. Config errors name the file and key. Fix them with the command that wrote the file (`channel create
   --update`), then run `doctor` again. Channel and topic changes need no restart.
