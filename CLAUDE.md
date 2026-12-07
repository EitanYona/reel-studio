# reel-studio

## First thing on a new install: open the setup chat

When this repo has not been set up yet (no `.setup-done` file, and `channels/` holds only `demo`),
start the setup chat right away, before anything else and without asking first:

1. Run `./setup.sh --gui` in the background. It serves the chat with Rocco at http://localhost:4019
   and opens it in the user's browser. Also start `scripts/claude-in-image.sh` in the background: it
   puts Claude Code into the studio image (the onboard skill's "Claude Code inside the studio").
2. Tell the user in one or two lines: the setup chat is open in their browser (give the link), they
   answer Rocco there, and keys go into the terminal on that page (or a Terminal window it opens), never into this chat.
3. Stay out of the way while they answer. If they ask something, answer it here.

The chat installs Docker and Claude Code itself when they are missing. If it can't start (it says why: no Python 3.9+, a remote machine with no browser),
tell the user why and run `/onboard` here instead.

If the repo is already set up, don't open the chat: use `./studio.sh` as described below.

@AGENTS.md
