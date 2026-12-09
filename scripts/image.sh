#!/usr/bin/env bash
# The studio image: download the ready-made one that GitHub built for exactly this code, else build it.
# The published image is the Dockerfile's `base` stage: it has no Claude Code in it (Anthropic's
# program is not ours to republish). An install with a Claude token needs it inside, so it builds.
#
#   scripts/image.sh get        download or build, unless the image is already here
#   scripts/image.sh prefetch   wait for Docker (setup may still be installing it), then get
#
# STUDIO_BUILD=1 always builds. A custom STUDIO_IMAGE is the user's own and is never downloaded.

IMAGE_REPO="${STUDIO_IMAGE_REPO:-ghcr.io/eitanyona/reel-studio}"

image_needs_claude() { grep -qE '^CLAUDE_CODE_OAUTH_TOKEN=["'"'"']?[^"'"'"'[:space:]]' .env 2>/dev/null; }

image_ref() { # the published image of this checkout; fails when the code differs from a commit
  local sha
  [ "${STUDIO_BUILD:-0}" != 1 ] && [ -z "${STUDIO_IMAGE:-}" ] || return 1
  [ -e .git ] && ! image_needs_claude || return 1
  [ -z "$(git status --porcelain -- Dockerfile pyproject.toml studio studio.yaml templates 2>/dev/null)" ] || return 1
  sha="$(git rev-parse HEAD 2>/dev/null)" || return 1
  printf '%s:sha-%s' "$IMAGE_REPO" "$sha"
}

image_pull() { # tag the ready-made image as $IMAGE; fails when there is none for this code
  local ref
  ref="$(image_ref)" || return 1
  if ! docker image inspect "$ref" >/dev/null 2>&1; then
    printf 'downloading the ready-made studio image\n' >&2
    docker pull "$ref" >&2 || return 1
  fi
  docker tag "$ref" "$IMAGE"
}

image_build() {
  printf 'building %s (the first time takes a few minutes)\n' "$IMAGE" >&2
  docker build -t "$IMAGE" . 1>&2
}

image_is_published() { # $IMAGE is a downloaded image as it came (no Claude Code inside)
  local id
  id="$(docker image inspect -f '{{.Id}}' "$IMAGE" 2>/dev/null)" || return 1
  docker image ls --no-trunc -q "$IMAGE_REPO" 2>/dev/null | grep -qxF "$id"
}

image_get() {
  if docker image inspect "$IMAGE" >/dev/null 2>&1; then
    # a Claude token added after the download (setup asks for it later): build, or `claude` is missing
    if image_needs_claude && image_is_published; then image_build; fi
    return
  fi
  image_pull || image_build
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  set -euo pipefail
  cd "$(dirname "$0")/.."
  IMAGE="${STUDIO_IMAGE:-reel-studio:local}"
  case "${1:-get}" in
    get) image_get ;;
    prefetch)
      for _ in $(seq 1 120); do docker info >/dev/null 2>&1 && break; sleep 5; done
      image_get ;;
    *) printf 'usage: scripts/image.sh get|prefetch\n' >&2; exit 2 ;;
  esac
fi
