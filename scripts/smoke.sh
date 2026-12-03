#!/usr/bin/env bash
# End-to-end smoke test of the Docker stack with fake providers (no keys, no kokoro).
#
#   scripts/smoke.sh
#
# Runs in a FRESH checkout only (CI, or a scratch copy of the repo): it writes its own .env with
# ./setup.sh and ends with `docker compose down -v`, which deletes the compose project's volumes.
# It refuses to run when a .env already exists, so it can't touch a live install.
set -euo pipefail
cd "$(dirname "$0")/.."
export STUDIO_TELEMETRY=0     # a smoke run is not a real install: send no usage counts (docs/telemetry.md)

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; exit 1; }
step() { printf '\n==> %s\n' "$*"; }

if [ -e .env ]; then
  fail "a .env already exists here: run the smoke test in a fresh checkout or scratch copy, not a live install"
fi

cleanup() {
  status=$?
  step "cleanup: docker compose down -v"
  docker compose down -v --remove-orphans || true
  rm -f .env
  if [ "$status" = 0 ]; then printf '\nPASS  smoke test\n'; else printf '\nFAIL  smoke test (exit %s)\n' "$status"; fi
  exit "$status"
}
trap cleanup EXIT

step "setup.sh with fake LLM, TTS and publisher"
./setup.sh --llm fake --tts fake --publish fake --yes --no-start || fail "setup.sh"
[ -f .env ] || fail "setup.sh did not write .env"
pass "setup.sh wrote .env"

step "studio.sh plain commands (no stack needed)"
./studio.sh auth status --json | tr -d '\r' | grep -q '"ready": true' || fail "auth status: not ready"
./studio.sh help --json | tr -d '\r' | grep -q '"command": "channel create"' || fail "help --json"
pass "auth status ready, help --json lists commands"

step "docker build"
docker build -t reel-studio:local . || fail "docker build"
pass "image reel-studio:local built"

# Only Postgres (db profile) and the one-shot migrate run; kokoro is never started or pulled.
step "start postgres and migrate"
docker compose up -d postgres || fail "start postgres"
docker compose run --rm migrate || fail "migrate"
pass "postgres up, schema migrated"

step "doctor"
docker compose run --rm --no-deps orchestrator doctor || fail "doctor"
pass "doctor"

step "run-once demo"
out="$(docker compose run --rm --no-deps orchestrator run-once demo "Smoke test topic" 2>&1)" || {
  printf '%s\n' "$out"; fail "run-once exited non-zero"; }
printf '%s\n' "$out"
printf '%s\n' "$out" | grep -Eq '^story [0-9]+: done' || fail "run-once did not report 'done'"
pass "run-once: story done"

step "artifacts in the studio-data volume"
docker compose run --rm --no-deps --entrypoint sh orchestrator -c \
  'ls -l /data/stories/*/video/*/final.mp4 /data/stories/*/publish/*/publish.json' \
  || fail "final.mp4 / publish.json missing"
pass "final.mp4 and publish.json exist"

step "ffprobe final.mp4"
size="$(docker compose run --rm --no-deps -T --entrypoint sh orchestrator -c \
  'f=$(ls /data/stories/*/video/*/final.mp4 | head -n 1); ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 "$f"' \
  | tr -d '\r' | head -n 1)" || fail "ffprobe"
[ "$size" = "1080,1920" ] || fail "video stream is '${size:-none}', expected 1080,1920"
pass "video stream 1080x1920"
