#!/usr/bin/env bash
# reel-studio guided setup: a thin wrapper over ./studio.sh. It generates every password and URL
# (./studio.sh init) and asks only for what it can't create: your Claude token or API key, and
# the optional service keys (./studio.sh auth ...).
#
#   ./setup.sh                 interactive
#   ./setup.sh --llm fake --yes            no questions, no key (try it out)
#   STUDIO_LLM_TOKEN=... ./setup.sh --llm claude-code --yes   (CI / scripts; STUDIO_TTS_KEY for --tts openai)
#   ./setup.sh --services      add or change publishing, S3 storage, notifications only
#
# Options: --llm claude-code|anthropic|fake   --tts kokoro|openai|fake   --publish none|fake|postiz
#          --database-url URL   --yes (accept defaults, skip optional questions)
#          --no-start (write .env only)        --force (replace the provider choices in an existing .env)
set -euo pipefail
cd "$(dirname "$0")"

LLM=""; DB_URL=""; YES=0; START=1; FORCE=0; TTS=""; PUBLISH=none; SERVICES_ONLY=0; START_POSTIZ=0
while [ $# -gt 0 ]; do
  case "$1" in
    --llm) LLM="${2:?--llm needs a value}"; shift 2 ;;
    --tts) TTS="${2:?--tts needs a value}"; shift 2 ;;
    --publish) PUBLISH="${2:?--publish needs a value}"; shift 2 ;;
    --services) SERVICES_ONLY=1; shift ;;
    --database-url) DB_URL="${2:?--database-url needs a value}"; shift 2 ;;
    --yes|-y) YES=1; shift ;;
    --no-start) START=0; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (try --help)"; exit 2 ;;
  esac
done

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '  \033[31m✗\033[0m %s\n' "$*"; exit 1; }
ask()  { # ask "question" default -> REPLY
  if [ "$YES" = 1 ]; then REPLY="$2"; return; fi
  read -r -p "  $1 [$2]: " REPLY; REPLY="${REPLY:-$2}"
}
yesno() { # yesno "question" default(y|n) -> 0 for yes
  ask "$1" "$2"; case "$REPLY" in y|Y|yes) return 0 ;; *) return 1 ;; esac
}
plain() { read -r -p "  $1: " REPLY; REPLY="$(printf '%s' "$REPLY" | tr -d ' \t\r')"; }
has_secret() { # has_secret KEY: is it set in .env? (asks studio.sh, which only reports booleans)
  ./studio.sh auth status --json 2>/dev/null | tr -d '\r' | grep -q "\"$1\": true"
}
tty_in() { [ -t 0 ]; }

optional_services() {
  # Every question here is optional and skipped with --yes. Secrets go through ./studio.sh auth (hidden).
  bold "Publishing (optional)"
  echo "  reel-studio can schedule finished videos on YouTube, TikTok, Instagram... through Postiz,"
  echo "  a separate open-source scheduler you run yourself (docs/providers/postiz.md)."
  if yesno "Post videos through Postiz? (y/N)" "n"; then
    local url=""
    if yesno "Run Postiz on this machine too, with compose.postiz.yml? (y/N)" "n"; then
      ./studio.sh publish connect --bundled
      START_POSTIZ=1
    else
      plain "Postiz URL including /api (e.g. https://postiz.example.com/api)"; url="$REPLY"
      ./studio.sh publish connect ${url:+--url "$url"}
    fi
    if yesno "Paste the Postiz API key now? (y/N)" "n"; then
      ./studio.sh auth postiz ${url:+--url "$url"} && ok "Postiz key saved"
    else
      warn "videos stay in storage until you run ./studio.sh auth postiz"
    fi
  fi

  bold "Storage (optional)"
  echo "  Local disk is the default. Use an S3 bucket (R2, AWS, Garage, SeaweedFS, MinIO) when workers"
  echo "  run on several machines (docs/providers/s3.md)."
  if yesno "Use an S3-compatible bucket? (y/N)" "n"; then
    local endpoint bucket region keyid
    plain "Endpoint URL (empty for AWS; R2: https://<account_id>.r2.cloudflarestorage.com)"; endpoint="$REPLY"
    plain "Bucket name"; bucket="$REPLY"; [ -n "$bucket" ] || die "a bucket name is needed"
    plain "Region (empty = auto)"; region="$REPLY"
    plain "Access key id"; keyid="$REPLY"
    ./studio.sh auth s3 --bucket "$bucket" --access-key-id "$keyid" \
      ${endpoint:+--endpoint "$endpoint"} ${region:+--region "$region"} && ok "S3 storage saved"
  fi

  bold "Notifications (optional)"
  echo "  Get a Telegram message when a video is ready (with the video), scheduled, or stuck."
  if yesno "Set up Telegram? (y/N)" "n"; then
    plain "Your chat id (message your bot, then ask @userinfobot; docs/providers/notifications.md)"
    echo "  Now the bot token from @BotFather:"
    ./studio.sh auth telegram --chat-id "$REPLY" && ok "Telegram saved"
  fi
}

llm_secret() { # make sure the chosen LLM has its secret
  local key cmd label
  case "$LLM" in
    claude-code) key=CLAUDE_CODE_OAUTH_TOKEN; cmd=claude; label="Create a token on a machine where you are logged in to Claude Code:  claude setup-token" ;;
    anthropic) key=ANTHROPIC_API_KEY; cmd=key; label="Create a key at https://console.anthropic.com/settings/keys" ;;
    *) ok "canned scripts (switch later: ./studio.sh auth claude or ./studio.sh auth key)"; return 0 ;;
  esac
  if [ -n "${STUDIO_LLM_TOKEN:-}" ]; then
    STUDIO_LLM_TOKEN="$STUDIO_LLM_TOKEN" ./studio.sh auth "$cmd" --from-env STUDIO_LLM_TOKEN >/dev/null || die "could not save the token"
    ok "$key saved"
  elif has_secret "$key" && [ "$FORCE" = 0 ]; then
    ok "$key already set (replace it with ./studio.sh auth $cmd)"
  elif tty_in; then
    echo "  $label"
    ./studio.sh auth "$cmd" || die "no token saved: run ./studio.sh auth $cmd"
  else
    die "no $key: set STUDIO_LLM_TOKEN, or run ./studio.sh auth $cmd in a terminal"
  fi
}

tts_secret() {
  [ "$TTS" = openai ] || { ok "voice: $TTS"; return 0; }
  local base=""
  if [ -n "${STUDIO_TTS_KEY:-}" ]; then
    STUDIO_TTS_KEY="$STUDIO_TTS_KEY" ./studio.sh auth openai --from-env STUDIO_TTS_KEY >/dev/null || die "could not save the key"
  elif has_secret OPENAI_API_KEY && [ "$FORCE" = 0 ]; then
    :
  elif tty_in && [ "$YES" = 0 ]; then
    plain "API base URL (empty = https://api.openai.com/v1)"; base="$REPLY"
    ./studio.sh auth openai ${base:+--base-url "$base"} || die "no key saved: run ./studio.sh auth openai"
  else
    die "no API key for the OpenAI-compatible voice: set STUDIO_TTS_KEY, or run ./studio.sh auth openai"
  fi
  ok "OpenAI-compatible voice saved (word timings: docs/providers/tts.md)"
}

bold "reel-studio setup"

# 1. Tools
command -v docker >/dev/null || die "Docker is not installed: https://docs.docker.com/get-docker/"
docker info >/dev/null 2>&1 || die "Docker is installed but not running. Start Docker and run ./setup.sh again."
docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is missing (the 'docker compose' command)."
ok "Docker and Compose found"

# 2. Existing .env
WRITE=1
if [ "$SERVICES_ONLY" = 1 ]; then
  [ -f .env ] || die "no .env yet: run ./setup.sh first"
  WRITE=0; optional_services
elif [ -f .env ] && [ "$FORCE" = 0 ] && [ "$YES" = 0 ]; then
  echo "  A .env already exists."
  echo "  1) keep it (only add what is missing)   2) add or change publishing / storage / notifications"
  echo "  3) replace the provider choices (passwords and keys are kept)"
  ask "Which one?" "1"
  case "$REPLY" in
    3) FORCE=1 ;;
    2) WRITE=0; optional_services ;;
    *) ;;
  esac
fi

if [ "$WRITE" = 1 ]; then
  # 3. Database
  bold "Database"
  if [ -z "$DB_URL" ] && [ "$YES" = 0 ]; then
    ask "Use the bundled Postgres (1) or your own (2)?" "1"
    if [ "$REPLY" = 2 ]; then read -r -p "  Postgres URL (postgresql://user:pass@host:5432/db): " DB_URL; fi
  fi

  # 4. LLM and voice choices
  if [ -z "$LLM" ]; then
    bold "Claude"
    echo "  1) Claude subscription (Pro/Max) through Claude Code   no API billing"
    echo "  2) Anthropic API key                                    pay per use"
    echo "  3) No LLM yet (canned scripts)                          to try it out"
    ask "Which one?" "1"
    case "$REPLY" in 1) LLM=claude-code ;; 2) LLM=anthropic ;; 3) LLM=fake ;; *) die "pick 1, 2 or 3" ;; esac
  fi
  case "$LLM" in claude-code|anthropic|fake) ;; *) die "unknown --llm '$LLM' (claude-code, anthropic or fake)" ;; esac
  if [ -z "$TTS" ]; then
    bold "Voice"
    echo "  1) Kokoro, bundled and free, runs on this machine          default"
    echo "  2) OpenAI-compatible text-to-speech (OpenAI or your own)    needs a key"
    ask "Which one?" "1"
    case "$REPLY" in 2) TTS=openai ;; *) TTS=kokoro ;; esac
  fi
  case "$TTS" in kokoro|openai|fake) ;; *) die "unknown --tts '$TTS' (kokoro, openai or fake)" ;; esac

  # 5. Write .env: everything generated (studio init), then only the secrets you paste
  bold "Writing .env"
  init_args=(--llm "$LLM" --tts "$TTS" --publish "$PUBLISH" --no-start)
  [ -z "$DB_URL" ] || init_args+=(--database-url "$DB_URL")
  [ "$FORCE" = 0 ] || init_args+=(--force)
  ./studio.sh init "${init_args[@]}" | sed 's/^/  /' || die "studio init failed"
  bold "Secrets"
  llm_secret
  tts_secret
  [ "$YES" = 1 ] || optional_services
fi

# 6. Start
[ "$START" = 1 ] || { bold "Done. Start with: ./studio.sh up"; exit 0; }
ask "Start reel-studio now? (Y/n)" "y"
case "$REPLY" in n|N|no) bold "Done. Start later with: ./studio.sh up"; exit 0 ;; esac
bold "Starting (the first time builds the image and downloads the voice model: a few minutes)"
./studio.sh up || warn "doctor still reports problems: run ./studio.sh doctor"
if [ "$START_POSTIZ" = 1 ]; then
  bold "Starting Postiz (separate project 'postiz')"
  docker compose -f compose.postiz.yml -p postiz --env-file postiz.env up -d
  echo "  Open http://localhost:4007, create your account, connect your social accounts, then:"
  echo "      ./studio.sh auth postiz"
fi
bold "reel-studio is running"
echo "  Make your own channel:  ./studio.sh channel create my-channel --niche \"...\" --audience \"...\""
echo "  Watch it:               ./studio.sh status"
