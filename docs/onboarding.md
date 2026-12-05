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
   token) or an Anthropic API key, which you paste in the Terminal (see Keys below).
3. **Channel idea**: what the channel is about, in your own words (saved as the channel's niche and
   its `--idea`).
4. **Audience**: who it is for.
5. **Language**: English, Hebrew, Spanish or another one (`--language`). The free Kokoro voice speaks
   English only, so any other language goes to ElevenLabs at the voice step.
6. **Series or standalone videos**: a series made season by season, or standalone videos.
7. **Who tells it**: a narrator, the characters talking, or both (`--telling`).
8. **How many**: for a series, the season length (6, 10, 20 or 30 episodes) and episodes a day. For
   standalone videos: Reels only, Reels and long videos, or long videos only (`--format
   shorts|both|long`; both costs more), then Reels a day and long videos a week.
9. **Where to post**: all of YouTube, TikTok, Instagram and Facebook, YouTube only, or TikTok and
   Instagram (`--platforms`; not asked for long videos only, which go to YouTube). Posting times are
   the channel's defaults.
10. **Look**: a built-in look, or your own Claude Code skill (Lemo-Opuscar is suggested; it is not
   bundled, you install it yourself).
11. **Narrator voice**: for English, first a plain choice: **the free narrator** (Kokoro, on this Mac) or
   **ElevenLabs** (paid, your own account). Free: a Kokoro voice, each with a play button (`./studio.sh voices sample`, files in
   `previews/voices/`, served by the chat at `/voice/<name>.mp3`). ElevenLabs (the
   only way for a language other than English, which skips the choice): paste the ElevenLabs API key in the Terminal (`auth elevenlabs`), describe the voice, listen to the voices ElevenLabs makes (`voices design`), and pick
   one (`voices save`); its id becomes the channel's voice. Saving the key changes `.env`, so **Start
   making videos** starts the stack again before switching the channel on.
12. **Ideas**: Claude researches what is trending in the niche and proposes 3 ideas. Swap one, or ask
   for 3 others.
13. **Season bible** (series only): approve it, ask for changes, or have Claude write another.
14. **Sample script**: one script shown as a table, in the structure every video follows.
15. **Done**: a summary card, optional Postiz publishing, and **Start making videos**, which starts the
    stack, switches the channel on and opens the dashboard at http://localhost:4020.

**Changing an answer.** Each answer about the channel (steps about to voice above) has an **Edit**
button beside it while Rocco waits for an answer. It goes back to that question: your answer and
everything after it leave the thread, the answers before it stay, and the question is asked again
(a typed answer comes back in the text box), so the rest follows from the new answer. If the channel
was already made, going through the questions again updates it. Connecting Claude, the ideas and the
season bible ran real work and have no Edit; **Start over** redoes everything.

## Security

- The server listens on 127.0.0.1 only and refuses requests whose Host header is not localhost.
- Each run makes a new token; every POST must carry it (`X-Setup-Token`).
- The page can only start a fixed list of actions (`studio/onboard/actions.py`); nothing from the page
  reaches a shell.
- **Keys are never typed in the page.** When the chat needs an Anthropic, ElevenLabs or Postiz key, the
  Terminal that runs `./setup.sh` asks for it with `./studio.sh auth key` / `auth elevenlabs` / `auth postiz`
  and their own hidden prompt (the chat brings that window to the front); the page only waits until it is
  saved. Without a terminal attached (macOS), it opens a new Terminal window with the same command and waits
  until `.env` has the key (15 minutes at most). Browser extensions and the page itself never see a key.
- The Claude plan sign-in has no key to paste: the token from `claude setup-token` is captured on this
  machine and passed to `./studio.sh auth claude --from-env` in the environment, never sent to the page.

## Fake mode

`--fake` runs the whole chat with canned answers. It installs nothing, writes no `.env`, starts no
stack and needs no Claude or ElevenLabs account. The only files it writes are silent stand-in
voice samples in a temp folder, so the play buttons work. Use it to see the flow or to work on the page.
