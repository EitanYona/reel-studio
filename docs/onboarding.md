# Setup in the browser

`./setup.sh` starts a small local server (`python3 -m studio.onboard`, Python 3.9 or newer, standard
library only; setup picks the newest Python 3.9+ on this computer even when the first `python3` on
your PATH is older, such as Anaconda's. It must have `hashlib.scrypt` (account passwords; the Python
macOS ships does not), and when there is none it offers to install Python 3.12 in your home
folder with uv or Homebrew, without touching the system or conda Python) and opens the setup with Rocco the raccoon at http://localhost:4019. It asks one
question per screen (Rocco asks it, beside the question), with the stages on top (Claude, Channel, Video,
Voice, Story, Go live) and, on the right, the channel as its profile page: handle, bio, a highlight per answer
that fills in as you give it, and the first video in the grid. Long waits (installs, ideas, the season plan)
show a card with an elapsed time, the command's latest real line, and tips about what the studio does. Every step runs a
`./studio.sh ... --json` command, the same ones you can run by hand ([cli.md](cli.md)).

```sh
./setup.sh                          # the setup (default in a terminal; finds or installs Python 3.9+)
./setup.sh --terminal               # the old terminal menus
python3 -m studio.onboard --port 4019 --no-open   # start it yourself, without opening a browser
python3 -m studio.onboard --fake    # a demo: the same screens, installs and saves nothing
```

`SETUP_PORT` also sets the port. Any option other than `--gui` (`--yes`, `--llm`, `--services`, ...)
makes `setup.sh` use the terminal.

## The screens, in order

| Screen | What you do | What runs |
|---|---|---|
| 01 Your account | The first screen, like signing up: email and password (twice), what opens the studio on its own address. An account made earlier is shown with **Continue** after a refresh or a restart (only its email is sent to the page). When the running studio already has an account (made in the dashboard), it offers to keep it instead of making another. **Pick up where you left off** is here too | kept as email + scrypt hash in `.studio-account` (mode 600), saved at once when the studio runs, else by `up` as soon as the stack starts, before its checks (`users import`), then the file is deleted; `users list` finds an account that already exists |
| Sign in | Instead of every screen when the studio has an account and this browser has no session (none yet, **Sign out**, or 24 hours passed). Creating the account signs you in. [dashboard.md#signing-in](dashboard.md#signing-in) | `POST /api/login`, `/api/logout` |
| 01b Hello | Rocco says hi; three checks under the button. A missing Docker or Claude Code is installed (or a stopped Docker started) right there, without asking; if that fails, the command to run by hand is shown | `detect` (and `auth status` when `.env` exists); `scripts/install-deps.sh docker claude` when something is missing ([what it does](install.md#what-setup-installs); `./setup.sh` already runs it in the terminal before the chat opens) |
| 02 Connect Claude | **Use my Claude Code** (your own `claude` login) or **Use an API key** | `init --llm claude-code`, then `auth claude-code`: if `claude` is not logged in, the page shows the command to run (with its full path; on a server, ssh in first), offers to open a Terminal where it can (macOS), and checks again every 15 s. The Claude sign-in for skill channels (`auth claude --create`) runs in the page's own terminal box: **Open sign-in page**, approve, and the CLI saves the token itself (**Use my own Terminal window instead** opens a Terminal window as before) |
| 02b / 02c API key | Paste the key in the terminal box on the page (dots, not the key, as you type); a refused key shows why and that nothing was saved. **Use my own Terminal window instead** opens a Terminal window as before | `init --llm anthropic`, `auth key` (hidden prompt, in the page's terminal: `/api/term/*`) |
| 03 Your channel | A chat with Claude on the screen (tap a suggested answer or type), ending in a draft you can use; or write it in the box below: topic, audience, tone, what to avoid. Rephrase it, add a website, then check "I read it as" | `idea refine --style …`, `idea chat --turns …`, `channel parse --text …`, `channel create`, `channel website <slug> <url> [--no-promote]` |
| 03b The language | "What language should the narrator speak?", prefilled with the guess from what was typed. Topics, scripts, on-screen text, captions and the voices offered follow it. |
| 04 The plan | Standalone (the default) or series with its episodes, a per-day slider from 1 to 6, told by (a narrator, the characters, both), and the platforms it posts to | `channel create --update …` |
| 4b The ending | Follow, your link, your product or none; voice + on screen or on screen only; your own line | `channel ending <slug> --ending … --ending-mode … [--ending-line] [--ending-url]` |
| 05 / 06 Your video skill | A Claude Code skill found on this Mac or pasted (folder or GitHub link), checked; or a built-in look | `skills list`, `looks list`, `channel skill-check <src> --format shorts`, `channel create --update --skill …` |
| 07 The voice | ElevenLabs (any language, paid) or the free Kokoro narrator (English only). Kokoro's six samples are made in one go, in the background, as soon as this screen shows, so play starts at once | `voices list`, `voices sample` for Kokoro |
| 08 ElevenLabs key | Create a key with Text to Speech, Voices (read) and Voice Generation on; paste it in the terminal box on the page (or **Use my own Terminal window instead**) | `auth elevenlabs` (hidden prompt, in the page's terminal) |
| 09 Make the narrator | Describe it, hear three takes (three more if you like), keep one | `voices design`, `voices save`, `channel create --update --voice …` |
| 10 / 10b First story | Series: pick one of three stories (or write your own). Standalone: tick several ideas | `topics propose`, `topics add`, `season draft` (series) |
| 11 / 11b The sample | Episode one line by line, each line's job (hook, rehook, cliffhanger or payoff + loop, ...), a timeline and the checks. **Change something** makes every line editable in place: save your own words as they are, or tell Claude one change and it keeps the other lines. A series can still rewrite the whole season | `topics sample --json` (`rows[].role`, `checks`), `topics sample --script … [--change …]` for the edits, `season approve` (series), `season revise` for a whole new season |
| 12 Go live | Connect YouTube, Instagram, Facebook, TikTok, or skip | `account list`, `account connect <platform> --channel <slug>`, `account pick`, `account assign` |
| 12b Telegram | Optional: three switches (video made, posted, needs you), then three guided steps: open @BotFather and make a bot, paste its token in the terminal on the page, open your bot and press Start | `notify status`, `auth telegram` (hidden prompt), `notify telegram link --start`, `notify telegram link --wait`, `notify events` |
| 13 Congrats | Confetti and Rocco; the first video's stages (script, review, voice, video, post) from `status`, polled while the screen is up | `up --onboarded --fast` (only the database and the dashboard), `channel on`, `up --onboarded --rest` (the channel helper starts the voice and the workers in the background; the dashboard says *Still starting* until they run), `status` |

The studio starts in the background as soon as Claude is connected; if a key saved later changes
`.env` (ElevenLabs, Telegram), it is started again at the end.

**Back** goes to the screen before. **Finish later** keeps your answers in this browser (never a key:
there are none in the page); run `./setup.sh` again and press **Pick up where you left off**. Each
screen that changes the channel runs `channel create --update` again, so going back and changing an
answer updates the channel.

## Connecting accounts later

`./setup.sh --connect` (or `http://localhost:4019/?mode=connect`, with `&channel=<slug>` to tick the
accounts for that channel) opens only the Go live step. Before a platform's sign-in it checks the
sign-in address and your own developer app (`connect check`); when one is missing it shows a short
panel: make the address with ngrok or your Cloudflare domain (`tunnel auto`), start it (`tunnel start`),
copy the redirect address, open the developer site, and paste the app's keys into a hidden Terminal
prompt (`auth meta-app` and the like). The tunnel stops when you leave the step.

## Adding another channel

`http://localhost:4019/?mode=channel` is the same setup for a second channel: no machine check, no
Claude or key steps (they are done), and Go live lists the accounts already connected, ticked for the
new channel (`account assign`). The new channel stays off until you switch it on. **Cancel** goes back
to the dashboard.

## Security

- The server listens on 127.0.0.1 only and refuses requests whose Host header is not localhost.
- Each run makes a new token; every POST must carry it (`X-Setup-Token`), and so must `GET /api/term/read`.
- The page can only start a fixed list of actions (`studio/onboard/actions.py`), each checked before
  it builds a fixed command line; nothing from the page reaches a shell.
- **Keys go to the CLI's own hidden prompt, never to the page's state or the server's logs.** The Claude
  sign-in, Anthropic and ElevenLabs steps show a small terminal on the page (`static/term.js`). The server
  runs the command in a pseudo-terminal (`studio/onboard/pty_term.py`), and only a command from the fixed
  list `actions.TERMINAL_AUTH` (`./studio.sh auth claude --create` / `auth key` / `auth elevenlabs ...`),
  looked up by name, with no shell. What you type is written to that command's stdin and nowhere else: it
  is never logged, kept, put in a job log or sent as telemetry, and the hidden prompt echoes nothing back.
  The page reads only what the command prints (ANSI codes stripped); it never sees `.env`. One session at a
  time; it is stopped when you leave the step, when another starts, or after 15 minutes. Routes:
  `POST /api/term/start {which}`, `GET /api/term/read?id=&since=`, `POST /api/term/input {id, data}`
  (4 KB at most), `POST /api/term/stop {id}`, all behind the token and the sign-in.
  **Use my own Terminal window instead** (and the Telegram bot token, and the platform app keys) uses the
  old way: the same command in the Terminal that runs `./setup.sh` (the page brings it to the front), or,
  with no terminal attached (macOS), in a new Terminal window; the page only waits until the key is saved
  (15 minutes at most).
- **The account's password is typed in the page** (it is your studio login, like any sign-up page), sent
  to this server on localhost only, and turned into a scrypt hash at once: only the email and the hash are
  kept (`.studio-account`, mode 600, gitignored) until `./studio.sh up` saves them. It is never logged and
  never kept in the page's saved state.
- **Once there is an account, nothing runs without a sign-in**: `/api/do`, jobs, voice samples and changing
  the account all need the session (`studio/onboard/signin.py`). Its token is random; only the hash is kept
  (`.studio-account` before the stack runs, then the database; `.studio-signin` remembers it while stopped).
- **No Claude token is captured or stored by the page.** With "Use my Claude Code", you log in to your own
  `claude` yourself; reel-studio only asks `auth claude-code` whether that login works. `auth claude --create`
  hides the token `claude setup-token` prints (`studio/claudetoken.py`), so the page's terminal never shows it.

## Fake mode

`--fake` runs every screen with canned answers in the same shape as the real `--json` output. It
installs nothing, writes no `.env`, starts no stack and needs no Claude, ElevenLabs or Telegram account.
The only files it writes are in a temp folder: silent stand-in voice samples (so the play buttons work)
and two stand-in skill folders (so the skill check passes). The first Claude Code check answers "not
signed in" so the waiting screen can be seen.
