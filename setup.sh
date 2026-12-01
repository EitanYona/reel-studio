#!/usr/bin/env bash
# reel-studio guided setup. Creates .env for you: it generates every password and URL,
# and asks only for what it can't create (your Claude token or API key).
#
#   ./setup.sh                 interactive
#   ./setup.sh --llm fake --yes            no questions, no key (try it out)
#   STUDIO_LLM_TOKEN=... ./setup.sh --llm claude-code --yes   (CI / scripts)
#
# Options: --llm claude-code|anthropic|fake   --database-url URL   --yes (accept defaults)
#          --no-start (write .env only)        --force (replace an existing .env)
set -euo pipefail
cd "$(dirname "$0")"

LLM=""; DB_URL=""; YES=0; START=1; FORCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --llm) LLM="$2"; shift 2 ;;
    --database-url) DB_URL="$2"; shift 2 ;;
    --yes|-y) YES=1; shift ;;
    --no-start) START=0; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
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
secret() { # read a secret, even if the paste is wrapped over several lines; ends on an empty line
  local line all=""
  printf '  Paste it, then press Enter on an empty line (input is hidden):\n'
  while IFS= read -r -s line; do
    [ -z "$line" ] && [ -n "$all" ] && break
    all="$all$line"
  done
  # drop spaces, tabs, carriage returns and a stray leading '#' or quotes
  all="$(printf '%s' "$all" | tr -d ' \t\r"'"'"'')"; all="${all#\#}"
  REPLY="$all"
}
rand() { if command -v openssl >/dev/null; then openssl rand -hex 24; else LC_ALL=C tr -dc 'a-f0-9' </dev/urandom | head -c 48; fi; }

bold "reel-studio setup"

# 1. Tools
command -v docker >/dev/null || die "Docker is not installed: https://docs.docker.com/get-docker/"
docker info >/dev/null 2>&1 || die "Docker is installed but not running. Start Docker and run ./setup.sh again."
docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is missing (the 'docker compose' command)."
ok "Docker and Compose found"

# 2. Existing .env
if [ -f .env ] && [ "$FORCE" = 0 ]; then
  ask "A .env already exists. Replace it? (y/N)" "n"
  case "$REPLY" in y|Y|yes) ;; *) ok "kept your .env"; [ "$START" = 1 ] || exit 0; SKIP_WRITE=1 ;; esac
fi

if [ "${SKIP_WRITE:-0}" = 0 ]; then
  # 3. Database
  bold "Database"
  if [ -z "$DB_URL" ] && [ "$YES" = 0 ]; then
    ask "Use the bundled Postgres (1) or your own (2)?" "1"
    if [ "$REPLY" = 2 ]; then
      read -r -p "  Postgres URL (postgresql://user:pass@host:5432/db): " DB_URL
    fi
  fi
  if [ -n "$DB_URL" ]; then
    case "$DB_URL" in
      *:6543/*|*-pooler.*|*pgbouncer*) warn "this looks like a transaction pooler; workers need a DIRECT/session connection (LISTEN/NOTIFY)";;
    esac
    PROFILES=""; PG_PASS="$(rand)"; ok "using your Postgres"
  else
    PROFILES="db"; PG_PASS="$(rand)"
    DB_URL="postgresql://studio:${PG_PASS}@postgres:5432/studio"
    ok "bundled Postgres, password generated"
  fi

  # 4. LLM
  bold "Claude"
  if [ -z "$LLM" ]; then
    echo "  1) Claude subscription (Pro/Max) through Claude Code   no API billing"
    echo "  2) Anthropic API key                                    pay per use"
    echo "  3) No LLM yet (canned scripts)                          to try it out"
    ask "Which one?" "1"
    case "$REPLY" in 1) LLM=claude-code ;; 2) LLM=anthropic ;; 3) LLM=fake ;; *) die "pick 1, 2 or 3" ;; esac
  fi
  TOKEN_LINE=""
  case "$LLM" in
    claude-code)
      TOKEN="${STUDIO_LLM_TOKEN:-}"
      if [ -z "$TOKEN" ]; then
        echo "  Create a token on a machine where you are logged in to Claude Code:"
        echo "      claude setup-token"
        secret; TOKEN="$REPLY"
      fi
      [ -n "$TOKEN" ] || die "no token given"
      case "$TOKEN" in sk-ant-oat*) ;; sk-ant-api*) warn "this looks like an API key, not a subscription token";; *) warn "this doesn't look like a Claude token; check it if doctor fails";; esac
      TOKEN_LINE="CLAUDE_CODE_OAUTH_TOKEN=$TOKEN"; ok "subscription token saved" ;;
    anthropic)
      TOKEN="${STUDIO_LLM_TOKEN:-}"
      if [ -z "$TOKEN" ]; then
        echo "  Create a key at https://console.anthropic.com/settings/keys"
        secret; TOKEN="$REPLY"
      fi
      [ -n "$TOKEN" ] || die "no key given"
      case "$TOKEN" in sk-ant-api*) ;; sk-ant-oat*) warn "this looks like a subscription token; choose option 1 for it";; *) warn "this doesn't look like an Anthropic API key";; esac
      TOKEN_LINE="ANTHROPIC_API_KEY=$TOKEN"; ok "API key saved" ;;
    fake) ok "canned scripts (switch later: run ./setup.sh again)" ;;
    *) die "unknown --llm '$LLM' (claude-code, anthropic or fake)" ;;
  esac

  # 5. Write .env (only readable by you)
  umask 077
  {
    echo "# Written by ./setup.sh on $(date '+%Y-%m-%d %H:%M'). Run it again to change anything."
    echo "COMPOSE_PROFILES=$PROFILES"
    echo "POSTGRES_PASSWORD=$PG_PASS"
    echo "DATABASE_URL=$DB_URL"
    echo "LLM_PROVIDER=$LLM"
    [ -n "$TOKEN_LINE" ] && echo "$TOKEN_LINE"
    echo "TTS_PROVIDER=kokoro"
  } > .env
  chmod 600 .env
  ok ".env written (readable only by you)"
fi

# 6. Start
[ "$START" = 1 ] || { bold "Done. Start with: docker compose up -d --build"; exit 0; }
ask "Start reel-studio now? (Y/n)" "y"
case "$REPLY" in n|N|no) bold "Done. Start later with: docker compose up -d --build"; exit 0 ;; esac
bold "Starting (the first time builds the image and downloads the voice model: a few minutes)"
docker compose up -d --build
echo "  waiting for the database and the voice server..."
for i in $(seq 1 60); do
  docker compose run --rm orchestrator doctor >/tmp/reel-studio-doctor.$$ 2>&1 && break
  sleep 5
done
grep -E '^(OK|FAIL)' /tmp/reel-studio-doctor.$$ | sed 's/^/  /'; rm -f /tmp/reel-studio-doctor.$$
bold "reel-studio is running"
echo "  The demo channel starts its first video by itself. Watch it with:"
echo "      docker compose run --rm orchestrator status"
echo "  Finished videos: docker compose cp orchestrator:/data/stories ./out"
