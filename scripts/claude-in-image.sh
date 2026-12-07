#!/usr/bin/env bash
# Put Claude Code into the studio image, with Anthropic's own installer, when the studio uses the Claude
# plan and the image has none. The ready-made image that setup downloads from GitHub ships without it
# (Anthropic's program is not ours to republish), yet the channel chat and every script run `claude` in it.
#
# The onboard skill runs this in the background as soon as the setup chat starts: it waits (up to 30
# minutes) for the Claude token and the image, then installs. Running it again changes nothing.
#
#   scripts/claude-in-image.sh            wait, then install when needed
#   scripts/claude-in-image.sh --check    only say whether it is inside (exit 1: it isn't)

set -u
cd "$(dirname "$0")/.."
# shellcheck source=scripts/image.sh
. scripts/image.sh          # image_needs_claude: the .env has a Claude token (read here, never printed)
IMAGE="${STUDIO_IMAGE:-reel-studio:local}"

inside() { docker run --rm --entrypoint sh "$IMAGE" -c 'command -v claude' >/dev/null 2>&1; }

if [ "${1:-}" = "--check" ]; then
  if inside; then echo "Claude Code is in $IMAGE"; exit 0; fi
  echo "Claude Code is not in $IMAGE"; exit 1
fi

for _ in $(seq 1 360); do
  image_needs_claude && docker image inspect "$IMAGE" >/dev/null 2>&1 && break
  sleep 5
done
if ! image_needs_claude; then echo "no Claude token: Claude Code isn't needed in the image"; exit 0; fi
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then echo "the studio image never arrived" >&2; exit 1; fi
if inside; then echo "Claude Code is already in $IMAGE"; exit 0; fi

echo "installing Claude Code into $IMAGE (about a minute)"
printf '%s\n' "FROM $IMAGE" 'USER root' \
  'RUN apt-get update -qq && apt-get install -y -qq curl ca-certificates >/dev/null \
   && curl -fsSL https://claude.ai/install.sh | bash \
   && cp "$(readlink -f /root/.local/bin/claude)" /usr/local/bin/claude \
   && rm -rf /root/.local /root/.claude /var/lib/apt/lists/*' \
  'USER studio' | docker build -q -t "$IMAGE" - >/dev/null || { echo "the install failed" >&2; exit 1; }
if inside; then echo "Claude Code is in $IMAGE"; exit 0; fi
echo "the install finished but claude is still missing" >&2
exit 1
