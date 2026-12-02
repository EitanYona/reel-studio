#!/usr/bin/env bash
# reel-studio guided setup: a thin wrapper over ./studio.sh. It generates every password and URL
# (./studio.sh init) and asks only for what it can't create: your Claude login or API key, and
# the optional service keys. With Claude Code installed it signs you in through the browser and
# picks up the token by itself (claude setup-token); otherwise you paste it.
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
# shellcheck source=scripts/tui.sh
. scripts/tui.sh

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
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (try --help)"; exit 2 ;;
  esac
done

WORK="$(mktemp -d "${TMPDIR:-/tmp}/reel-setup.XXXXXX")"; chmod 700 "$WORK"
trap 'ui_stop_job; tui_restore; rm -rf "$WORK"' EXIT
trap 'ui_stop_job; tui_restore; printf "\n"; ui_err "setup cancelled"; exit 130' INT
LOGDIR=".setup-logs"; mkdir -p "$LOGDIR"

has_secret() { # has_secret KEY: is it set in .env? (asks studio.sh, which only reports booleans)
  ./studio.sh auth status --json 2>/dev/null | tr -d '\r' | grep -q "\"$1\": true"
}

# save_secret CMD VALUE [args...]: hand a secret to ./studio.sh auth by environment variable name,
# so it never shows up in a process list or a log.
save_secret() {
  local cmd="$1" val="$2" rc=0; shift 2
  STUDIO_SECRET="$val" ./studio.sh auth "$cmd" --from-env STUDIO_SECRET "$@" >"$LOGDIR/auth-$cmd.log" 2>&1 || rc=$?
  if [ "$rc" != 0 ]; then ui_err "could not save it"; sed "s/^/    /" "$LOGDIR/auth-$cmd.log" | tail -n 5; fi
  return "$rc"
}

_auth_from_secret() { STUDIO_SECRET="$SECRET" ./studio.sh auth "$@" --from-env STUDIO_SECRET; }

# ---------- Claude ----------

# claude_login -> TOKEN: runs `claude setup-token` in this terminal (you approve in the browser) and
# reads the token from what it prints. Empty TOKEN when that did not work.
claude_login() {
  TOKEN=""
  local log="$WORK/setup-token.log" rc=0
  ui_note "Claude Code opens your browser. Approve access there and come back to this window."
  printf '\n'
  if script --version >/dev/null 2>&1; then            # util-linux (Linux)
    script -q -e -c "claude setup-token" "$log" || rc=$?
  else                                                  # BSD (macOS)
    script -q "$log" claude setup-token || rc=$?
  fi
  printf '\n'
  [ -f "$log" ] || return 0
  # Strip terminal escapes, then take the last sk-ant-oat token. A token wrapped over several lines
  # is joined back: a following line that is only token characters continues it.
  TOKEN="$(perl -e '
    use utf8; binmode STDIN, ":utf8"; binmode STDOUT, ":utf8";
    local $/; my $t = <STDIN>;
    $t =~ s/\e\][^\a\e]*(?:\a|\e\\)//g;            # OSC
    $t =~ s/\e\[[0-?]*[ -\/]*[@-~]//g;                # CSI, private ones (<=>?) too
    $t =~ s/\e[()][A-Z0-9]//g; $t =~ s/\e[78=>]//g; $t =~ s/\r//g;
    my $B = qr/[\s\x{2502}\x{2503}|]/;                 # spaces and box borders
    my @l = split /\n/, $t; my $tok = "";
    for (my $i = 0; $i < @l; $i++) {
      next unless $l[$i] =~ /(sk-ant-oat\d\d-[A-Za-z0-9_-]+)$B*$/;
      my $s = $1;
      for (my $j = $i + 1; $j < @l; $j++) {
        last unless $l[$j] =~ /^$B*([A-Za-z0-9_-]+)$B*$/; $s .= $1;
      }
      $tok = $s;
    }
    print $tok;' <"$log")"
  rm -f "$log"
  [ "${#TOKEN}" -ge 60 ] || TOKEN=""
}

paste_secret() { # paste_secret LABEL PREFIX -> SECRET (asks again when the prefix is wrong)
  SECRET=""
  local tries=0
  while [ "$tries" -lt 3 ]; do
    if ui_secret SECRET "$1" "$2"; then return 0; fi
    tries=$((tries + 1)); ui_note "copy the whole value and try again (Ctrl-C to quit)"
  done
  ui_die "no valid value pasted" "run ./setup.sh again"
}

llm_secret() { # make sure the chosen LLM has its secret
  local key cmd prefix choice
  case "$LLM" in
    claude-code) key=CLAUDE_CODE_OAUTH_TOKEN; cmd=claude; prefix=sk-ant-oat ;;
    anthropic) key=ANTHROPIC_API_KEY; cmd=key; prefix=sk-ant-api ;;
    *) ui_ok "canned scripts for now (later: ./setup.sh, or ./studio.sh auth claude)"; return 0 ;;
  esac
  if [ -n "${STUDIO_LLM_TOKEN:-}" ]; then
    save_secret "$cmd" "$STUDIO_LLM_TOKEN" || ui_die "could not save the token"
    ui_ok "$key saved from STUDIO_LLM_TOKEN"; return 0
  fi
  if has_secret "$key" && [ "$FORCE" = 0 ]; then
    if [ "$TUI" = 0 ] || [ "$YES" = 1 ] || ! ui_confirm "Claude is already connected. Connect again?" n; then
      ui_ok "Claude already connected"; return 0
    fi
  fi
  [ "$TUI" = 1 ] || ui_die "no $key" "set STUDIO_LLM_TOKEN, or run ./setup.sh in a terminal"

  if [ "$LLM" = claude-code ]; then
    if command -v claude >/dev/null 2>&1; then
      ui_select choice "How do you want to connect Claude?" 1 \
        "Sign in with the browser|recommended, automatic" \
        "Paste a token|made with: claude setup-token"
    else
      ui_warn "Claude Code is not installed here, so sign-in can't run on this machine."
      ui_note "Install it (https://claude.com/claude-code) and run ./setup.sh again, or run"
      ui_note "  claude setup-token   on a computer where you use Claude Code, and paste the token."
      choice=2
    fi
    if [ "$choice" = 1 ]; then
      claude_login
      if [ -n "$TOKEN" ]; then
        ui_ok "signed in; token received from Claude Code"
        SECRET="$TOKEN"; TOKEN=""
      else
        ui_warn "could not read a token from claude setup-token"
        ui_note "if it printed one, copy it and paste it below"
        paste_secret "Your Claude token (sk-ant-oat…)" "$prefix"
      fi
    else
      paste_secret "Your Claude token (sk-ant-oat…)" "$prefix"
    fi
  else
    ui_note "Create a key at https://console.anthropic.com/settings/keys"
    if command -v open >/dev/null 2>&1 && ui_confirm "Open that page in your browser?" y; then
      open "https://console.anthropic.com/settings/keys" >/dev/null 2>&1 || true
    fi
    paste_secret "Your Anthropic API key (sk-ant-api…)" "$prefix"
  fi
  ui_run "Saving to .env" "$LOGDIR/auth.log" _auth_from_secret "$cmd" \
    || ui_die "could not save it" "try: ./studio.sh auth $cmd"
  SECRET=""
}

tts_secret() {
  [ "$TTS" = openai ] || return 0
  local base=""
  if [ -n "${STUDIO_TTS_KEY:-}" ]; then
    save_secret openai "$STUDIO_TTS_KEY" || ui_die "could not save the key"
  elif has_secret OPENAI_API_KEY && [ "$FORCE" = 0 ]; then
    ui_ok "voice key already set"; return 0
  elif [ "$TUI" = 1 ] && [ "$YES" = 0 ]; then
    ui_input base "API base URL" "https://api.openai.com/v1"
    paste_secret "Voice API key" ""
    save_secret openai "$SECRET" --base-url "$base" || ui_die "could not save the key"; SECRET=""
  else
    ui_die "no API key for the OpenAI-compatible voice" "set STUDIO_TTS_KEY, or run ./setup.sh in a terminal"
  fi
  ui_ok "voice key saved (word timings: docs/providers/tts.md)"
}

# ---------- optional services ----------

optional_services() {
  local url="" endpoint bucket region keyid chat
  ui_step "Optional extras"
  ui_note "All of these can be added later with ./setup.sh --services."

  if ui_confirm "Post videos to YouTube, TikTok, Instagram through Postiz?" n; then
    ui_note "Postiz is an open-source scheduler you run yourself (docs/providers/postiz.md)."
    if ui_confirm "Run Postiz on this machine too?" n; then
      ui_run "Configuring the bundled Postiz" "$LOGDIR/postiz.log" ./studio.sh publish connect --bundled || true
      START_POSTIZ=1
      ui_note "after it starts: open http://localhost:4007, connect your accounts, then ./studio.sh auth postiz"
    else
      ui_input url "Postiz URL including /api" "https://postiz.example.com/api"
      ui_run "Connecting Postiz" "$LOGDIR/postiz.log" ./studio.sh publish connect --url "$url" || true
      if ui_confirm "Paste the Postiz API key now? (Settings › Developers › Public API)" y; then
        paste_secret "Postiz API key" ""
        save_secret postiz "$SECRET" --url "$url" && ui_ok "Postiz key saved"; SECRET=""
      else
        ui_warn "videos stay in storage until you run ./studio.sh auth postiz"
      fi
    fi
  fi

  if ui_confirm "Store videos in an S3 bucket instead of this disk?" n; then
    ui_note "R2, AWS, Garage, SeaweedFS, MinIO (docs/providers/s3.md)"
    ui_input endpoint "Endpoint URL (empty for AWS)" ""
    ui_input bucket "Bucket name" ""; [ -n "$bucket" ] || ui_die "a bucket name is needed"
    ui_input region "Region" "auto"; [ "$region" != auto ] || region=""
    ui_input keyid "Access key id" ""
    paste_secret "Secret access key" ""
    save_secret s3 "$SECRET" --bucket "$bucket" --access-key-id "$keyid" \
      ${endpoint:+--endpoint "$endpoint"} ${region:+--region "$region"} && ui_ok "S3 storage saved"; SECRET=""
  fi

  if ui_confirm "Get a Telegram message when a video is ready?" n; then
    ui_input chat "Your chat id (message your bot, then ask @userinfobot)" ""
    paste_secret "Bot token from @BotFather" ""
    save_secret telegram "$SECRET" --chat-id "$chat" && ui_ok "Telegram saved"; SECRET=""
  fi
}

# ---------- main ----------

printf '\n'
ui_box "✻ Welcome to reel-studio" "" "Topics in, narrated short videos out." "" "cwd: $PWD"

ui_step "Checking this machine"
command -v docker >/dev/null || ui_die "Docker is not installed" "get it at https://docs.docker.com/get-docker/ and run ./setup.sh again"
docker info >/dev/null 2>&1 || ui_die "Docker is installed but not running" "start Docker Desktop, then run ./setup.sh again"
docker compose version >/dev/null 2>&1 || ui_die "Docker Compose v2 is missing (the 'docker compose' command)"
ui_ok "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null) and Compose $(docker compose version --short 2>/dev/null)"
if command -v claude >/dev/null 2>&1; then ui_ok "Claude Code found"; fi

WRITE=1
if [ "$SERVICES_ONLY" = 1 ]; then
  [ -f .env ] || ui_die "no .env yet" "run ./setup.sh first"
  WRITE=0; optional_services
elif [ -f .env ] && [ "$FORCE" = 0 ] && [ "$YES" = 0 ]; then
  ui_select choice "reel-studio is already set up here. What now?" 1 \
    "Keep it, fill in what is missing|passwords and keys kept" \
    "Add publishing, storage or alerts|Postiz, S3, Telegram" \
    "Change Claude, voice or database|passwords and keys kept"
  case "$choice" in 3) FORCE=1 ;; 2) WRITE=0; optional_services ;; esac
fi

if [ "$WRITE" = 1 ]; then
  ui_step "Choices"
  if [ -z "$LLM" ]; then
    ui_select choice "Which Claude should write the scripts?" 1 \
      "Claude subscription (Pro/Max)|no API billing" \
      "Anthropic API key|pay per use" \
      "Skip for now|canned scripts, to try it out"
    case "$choice" in 1) LLM=claude-code ;; 2) LLM=anthropic ;; 3) LLM=fake ;; esac
  fi
  case "$LLM" in claude-code|anthropic|fake) ;; *) ui_die "unknown --llm '$LLM'" "use claude-code, anthropic or fake" ;; esac
  if [ -z "$TTS" ]; then
    ui_select choice "Which voice?" 1 \
      "Kokoro|free, runs on this machine" \
      "OpenAI-compatible voice|needs an API key"
    case "$choice" in 2) TTS=openai ;; *) TTS=kokoro ;; esac
  fi
  case "$TTS" in kokoro|openai|fake) ;; *) ui_die "unknown --tts '$TTS'" "use kokoro, openai or fake" ;; esac
  if [ -z "$DB_URL" ] && [ "$YES" = 0 ]; then
    ui_select choice "Which database?" 1 \
      "Bundled Postgres|recommended, nothing to set up" \
      "My own Postgres|paste a connection URL"
    if [ "$choice" = 2 ]; then
      ui_input DB_URL "Postgres URL (postgresql://user:pass@host:5432/db)" ""
      [ -n "$DB_URL" ] || ui_die "a database URL is needed" "run ./setup.sh again and pick Bundled Postgres to skip it"
    fi
  fi

  ui_step "Configuration"
  init_args=(--llm "$LLM" --tts "$TTS" --publish "$PUBLISH" --no-start)
  [ -z "$DB_URL" ] || init_args+=(--database-url "$DB_URL")
  [ "$FORCE" = 0 ] || init_args+=(--force)
  msg="Writing .env with generated passwords"
  docker image inspect "${STUDIO_IMAGE:-reel-studio:local}" >/dev/null 2>&1 \
    || msg="Building the image and writing .env (first time only: a few minutes)"
  ui_run "$msg" "$LOGDIR/init.log" ./studio.sh init "${init_args[@]}" || ui_die "setup could not write .env" "fix the error above and run ./setup.sh again"

  ui_step "Connect Claude"
  llm_secret
  tts_secret
  [ "$YES" = 1 ] || optional_services
fi

# ---------- start ----------
if [ "$START" = 1 ] && { [ "$YES" = 1 ] || [ "$TUI" = 0 ] || ui_confirm "Start reel-studio now?" y; }; then
  ui_step "Starting"
  if ui_run "Starting the stack and checking it (first time: a few minutes)" "$LOGDIR/up.log" ./studio.sh up; then
    started=1
  else
    started=0; ui_warn "it started, but some checks fail: ./studio.sh doctor shows what to fix"
  fi
  if [ "$START_POSTIZ" = 1 ]; then
    ui_run "Starting Postiz (http://localhost:4007)" "$LOGDIR/postiz-up.log" \
      docker compose -f compose.postiz.yml -p postiz --env-file postiz.env up -d || true
  fi
  printf '\n'
  if [ "$started" = 1 ]; then
    ui_box "✓ reel-studio is running" "" \
      "Make a channel:  ./studio.sh channel create my-channel" \
      "                   --niche \"...\" --audience \"...\"" \
      "Try one video:   ./studio.sh preview my-channel" \
      "Watch it:        ./studio.sh status"
  fi
else
  printf '\n'
  ui_box "✓ Setup done" "" "Start it with:  ./studio.sh up"
fi
