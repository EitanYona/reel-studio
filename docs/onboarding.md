# Setup in the browser

`./setup.sh` starts a small local server (`python3 -m studio.onboard`, Python 3.9 or newer, standard
library only) and opens a chat with Rocco the raccoon at http://localhost:4019. Every step runs a
`./studio.sh ... --json` command, the same ones you can run by hand ([cli.md](cli.md)).

```sh
./setup.sh                          # the chat (default in a terminal with python3 >= 3.9)
./setup.sh --terminal               # the old terminal menus
python3 -m studio.onboard --port 4019 --no-open   # start the chat yourself, without opening a browser
python3 -m studio.onboard --fake    # a demo: the same chat, installs and saves nothing
```

`SETUP_PORT` also sets the port. Any option other than `--gui` (`--yes`, `--llm`, `--services`, ...)
makes `setup.sh` use the terminal.

## What the chat asks, in order

1. **Machine check**: Docker, Compose, disk, Claude Code (`./studio.sh detect`).
2. **Connect Claude**: sign in with your Claude plan (`claude setup-token`; the chat picks up the
   token) or paste an Anthropic API key.
3. **Channel idea**: what the channel is about, in your own words.
4. **Audience**: who it is for.
5. **Series or Reels**: a series made season by season, or standalone Reels.
6. **Length and pace**: how long each video is and how many a day.
7. **Look**: a built-in look, or your own Claude Code skill (Lemo-Opuscar is suggested; it is not
   bundled, you install it yourself).
8. **Narrator voice**: a Kokoro voice.
9. **Ideas**: Claude researches what is trending in the niche and proposes 3 ideas. Swap one, or ask
   for 3 others.
10. **Season bible** (series only): approve it, ask for changes, or have Claude write another.
11. **Sample script**: one script shown as a table, in the structure every video follows.
12. **Done**: a summary card, optional Postiz publishing, and **Start making videos**, which starts the
    stack, switches the channel on and opens the dashboard at http://localhost:4020.

## Security

- The server listens on 127.0.0.1 only and refuses requests whose Host header is not localhost.
- Each run makes a new token; every POST must carry it (`X-Setup-Token`).
- The page can only start a fixed list of actions (`studio/onboard/actions.py`); nothing from the page
  reaches a shell.
- Secrets (Claude token, API key, Postiz key) go to `./studio.sh auth ... --from-env` in the
  environment. They are never logged, written to a file by the chat, or sent back to the page.

## Fake mode

`--fake` runs the whole chat with canned answers. It installs nothing, writes no `.env`, starts no
stack and needs no Claude account. Use it to see the flow or to work on the page.
