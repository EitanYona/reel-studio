#!/usr/bin/env bash
# reel-studio guided setup: a thin wrapper over ./studio.sh. It generates every password and URL
# (./studio.sh init) and asks only for what it can't create: your Claude login or API key, and
# the optional service keys. With Claude Code it uses your own `claude` login and stores no token.
#
#   ./setup.sh                 interactive: a chat in the browser (http://localhost:4019, SETUP_PORT)
#   ./setup.sh --terminal      interactive, in this terminal (menus)
#   ./setup.sh --llm fake --yes            no questions, no key (try it out)
#   STUDIO_LLM_TOKEN=... ./setup.sh --llm claude-code --yes   (CI / scripts; STUDIO_TTS_KEY for --tts openai|elevenlabs)
#   ./setup.sh --services      add or change publishing, S3 storage, notifications only
#   ./setup.sh --connect       connect Facebook, Instagram, YouTube, TikTok in the browser (after setup)
#
# Options: --llm claude-code|anthropic|fake   --tts kokoro|elevenlabs|openai|fake   --publish none|fake|postiz
#          --language en|he|...  (the videos' language; Kokoro speaks English only)
#          --database-url URL   --yes (accept defaults, skip optional questions)
#          --no-start (write .env only)        --force (replace the provider choices in an existing .env)
#          --terminal (ask in this terminal)   --gui (ask in the browser; finds or installs Python 3.9+ with scrypt)
#          Any option except --gui uses the terminal. Without options the browser is used when
#          this is a terminal (setup finds a Python 3.9+ with hashlib.scrypt, or offers to install one).
#
# Docker (with Compose v2) and Claude Code are installed first when missing (scripts/install-deps.sh).
set -euo pipefail
cd "$(dirname "$0")"

# the dashboard's address on this machine (DASHBOARD_PORT in .env, default 4020)
dashboard_url() {
  local port
  port="$(sed -n 's/^DASHBOARD_PORT=[[:space:]]*//p' .env 2>/dev/null | tr -d '"\r ' | tail -n 1)"
  printf 'http://localhost:%s' "${port:-4020}"
}

CH_LANG=""; LLM=""; DB_URL=""; YES=0; START=1; FORCE=0; TTS=""; PUBLISH=none; SERVICES_ONLY=0; START_POSTIZ=0
UI_MODE=""; SCRIPTED=0; OPEN_AT=()
ORIG_ARGS=("$@")
while [ $# -gt 0 ]; do
  case "$1" in
    --llm) SCRIPTED=1; LLM="${2:?--llm needs a value}"; shift 2 ;;
    --tts) SCRIPTED=1; TTS="${2:?--tts needs a value}"; shift 2 ;;
    --language) SCRIPTED=1; CH_LANG="${2:?--language needs a value}"; shift 2 ;;
    --publish) SCRIPTED=1; PUBLISH="${2:?--publish needs a value}"; shift 2 ;;
    --services) SCRIPTED=1; SERVICES_ONLY=1; shift ;;
    --database-url) SCRIPTED=1; DB_URL="${2:?--database-url needs a value}"; shift 2 ;;
    --yes|-y) SCRIPTED=1; YES=1; shift ;;
    --no-start) SCRIPTED=1; START=0; shift ;;
    --force) SCRIPTED=1; FORCE=1; shift ;;
    --terminal) UI_MODE=terminal; shift ;;
    --gui) UI_MODE=gui; shift ;;
    --connect) UI_MODE=gui; OPEN_AT=(--open-path "/?mode=connect"); shift ;;   # only the Go live step: connect accounts
    -h|--help) sed -n '2,21p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (try --help)"; exit 2 ;;
  esac
done

# Docker and Claude Code are installed here when missing, without asking, for the chat and the menus
# alike: this terminal is where sudo can ask for a password. (--gui with no terminal, as an agent
# starts it, leaves this to the chat, which shows the progress in the browser.)
# shellcheck source=scripts/install-deps.sh
. scripts/install-deps.sh
studio_paths
if [ "$UI_MODE" != gui ] || [ -t 0 ]; then
  deps=0; studio_install_deps || deps=$?
  # just added to the docker group: carry on in a shell that has it, instead of asking for a new login
  # (`sudo -u <yourself>` reads your groups afresh; Ubuntu 26.04 has no `sg`)
  if [ "$deps" = 4 ] && [ -z "${STUDIO_REGROUPED:-}" ] && command -v sudo >/dev/null 2>&1; then
    export STUDIO_REGROUPED=1
    echo "Going on with Docker access (new terminals get it after you log out and in once)."
    exec sudo --preserve-env=HOME,PATH,TERM,LANG,SETUP_PORT,SSH_CONNECTION,STUDIO_REGROUPED,STUDIO_LLM_TOKEN,STUDIO_TTS_KEY,STUDIO_PYTHON,STUDIO_IMAGE,STUDIO_CLAUDE_PORT,STUDIO_TELEMETRY,DO_NOT_TRACK \
      -u "$(id -un)" "$PWD/setup.sh" ${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"}
  fi
fi

# The browser chat (studio/onboard) is the default for a plain interactive run. It runs the same
# ./studio.sh commands; --terminal, or any option that scripts the run, keeps the menus below.
if [ "$UI_MODE" != terminal ] && { [ "$UI_MODE" = gui ] || [ "$SCRIPTED" = 0 ]; }; then
  # shellcheck source=scripts/python.sh
  . scripts/python.sh
  why=""; PY=""
  if [ "$UI_MODE" != gui ] && [ "$SCRIPTED" = 1 ]; then why="options given"
  elif [ "$UI_MODE" != gui ] && { ! [ -t 0 ] || ! [ -t 1 ]; }; then why="not a terminal"
  elif ! PY="$(studio_find_python)"; then
    # No usable Python anywhere: install one, so every Docker user gets the chat at localhost:4019.
    # Asked in a terminal (Enter = yes); --gui without a terminal (an agent started it) installs.
    ok=1
    if [ -t 0 ] && [ -t 1 ]; then
      printf 'The setup chat needs Python 3.9 or newer with hashlib.scrypt, and this computer has none (the one macOS ships lacks it).\n'
      printf 'Install Python %s now? It goes in your home folder; your system and conda Python stay as they are. [Y/n] ' "$STUDIO_PY_INSTALL_VERSION"
      read -r ans || ans=n
      case "$ans" in [nN]*) ok=0 ;; esac
    fi
    if [ "$ok" = 1 ] && PY="$(studio_install_python)"; then :
    else PY=""; why="no Python 3.9 or newer with hashlib.scrypt (install one, then run ./setup.sh again)"; fi
  fi
  if [ -z "$why" ]; then
    export STUDIO_PYTHON="$PY"   # studio.sh's host helpers, started from the chat, use the same one
    if [ -n "${SETUP_PORT:-}" ]; then exec "$PY" -m studio.onboard --port "$SETUP_PORT" ${OPEN_AT[@]+"${OPEN_AT[@]}"}; fi
    exec "$PY" -m studio.onboard ${OPEN_AT[@]+"${OPEN_AT[@]}"}
  fi
  if [ "$UI_MODE" = gui ]; then echo "setup: can't open the browser chat ($why); using the terminal"; fi
fi

# shellcheck source=scripts/tui.sh
. scripts/tui.sh

FIX_LANG="$CH_LANG"; FIX_LLM="$LLM"; FIX_TTS="$TTS"; FIX_DB="$DB_URL"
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

# claude_code_signin: reel-studio uses your own Claude Code login and never reads or stores a Claude
# token (owner decision 2026-12-05). This only checks that `claude` is installed and signed in.
claude_code_signin() {
  local out
  if ! command -v claude >/dev/null 2>&1; then
    studio_ensure_claude || ui_die "$STUDIO_DEPS_ERROR" "$STUDIO_DEPS_HINT, then run ./setup.sh again"
  fi
  out="$(./studio.sh auth claude-code --json 2>/dev/null || true)"
  if printf '%s' "$out" | grep -q '"signed_in": true'; then ui_ok "Claude Code is signed in"; return 0; fi
  local cl; cl="$(command -v claude)"      # the full path: a new terminal may not have ~/.local/bin on PATH
  [ "$TUI" = 1 ] || ui_die "Claude Code is not signed in" "run: $cl   (sign in), then ./setup.sh again"
  ui_note "Sign in to Claude Code: in another terminal (on a server, ssh in again) run  $cl  and follow its steps."
  while :; do
    ui_confirm "Signed in? Check again" y || ui_die "Claude Code is not signed in" "run: $cl, then ./setup.sh again"
    out="$(./studio.sh auth claude-code --json 2>/dev/null || true)"
    if printf '%s' "$out" | grep -q '"signed_in": true'; then ui_ok "Claude Code is signed in"; return 0; fi
    ui_warn "still not signed in"
  done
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
  if [ "$LLM" = claude-code ]; then claude_code_signin; return; fi
  if has_secret "$key" && [ "$FORCE" = 0 ]; then
    if [ "$TUI" = 0 ] || [ "$YES" = 1 ] || ! ui_confirm "Claude is already connected. Connect again?" n; then
      ui_ok "Claude already connected"; return 0
    fi
  fi
  [ "$TUI" = 1 ] || ui_die "no $key" "set STUDIO_LLM_TOKEN, or run ./setup.sh in a terminal"

  ui_note "Create a key at https://console.anthropic.com/settings/keys"
  if command -v open >/dev/null 2>&1 && ui_confirm "Open that page in your browser?" y; then
    open "https://console.anthropic.com/settings/keys" >/dev/null 2>&1 || true
  fi
  paste_secret "Your Anthropic API key (sk-ant-api…)" "$prefix"
  ui_run "Saving to .env" "$LOGDIR/auth.log" _auth_from_secret "$cmd" \
    || ui_die "could not save it" "try: ./studio.sh auth $cmd"
  SECRET=""
}

tts_secret() {
  [ "$TTS" = elevenlabs ] && { elevenlabs_secret; return; }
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

# clip_read: the clipboard's text, if this machine has a clipboard tool
clip_read() {
  if command -v pbpaste >/dev/null 2>&1; then pbpaste 2>/dev/null
  elif command -v wl-paste >/dev/null 2>&1; then wl-paste -n 2>/dev/null
  elif command -v xclip >/dev/null 2>&1; then xclip -o -selection clipboard 2>/dev/null
  elif command -v powershell.exe >/dev/null 2>&1; then powershell.exe -NoProfile -Command Get-Clipboard 2>/dev/null | tr -d '\r'
  else return 1; fi
}
clip_clear() {
  if command -v pbcopy >/dev/null 2>&1; then printf '' | pbcopy
  elif command -v wl-copy >/dev/null 2>&1; then wl-copy --clear
  elif command -v xclip >/dev/null 2>&1; then printf '' | xclip -selection clipboard
  elif command -v clip.exe >/dev/null 2>&1; then printf '' | clip.exe
  fi 2>/dev/null || true
}

# eleven_from_clipboard: wait (up to 5 minutes) for an ElevenLabs key to be copied -> SECRET.
# Returns 1 when the user presses Enter (they paste it instead) or there is no clipboard tool,
# 2 when the wait timed out with nothing copied.
eleven_from_clipboard() {
  local before now k t=0
  before="$(clip_read)" || return 1
  ui_note "waiting for the key: on the ElevenLabs page create a key and click Copy"
  ui_note "give it only Text to Speech and Voices (read) access, and a credit limit if you like"
  ui_note "the key is never shown here; it goes to .env (readable only by you) and the clipboard is cleared"
  ui_note "(or press Enter to paste it yourself)"
  while [ "$t" -lt 300 ]; do
    if [ -t 0 ]; then read -r -s -t 1 -n 1 k 2>/dev/null && return 1; else sleep 1; fi
    t=$((t+1))
    now="$(clip_read | tr -d ' \n')"
    if [ "$now" != "$before" ] && printf '%s' "$now" | grep -Eq '^sk_[A-Za-z0-9]{20,}$'; then
      SECRET="$now"; clip_clear; return 0
    fi
  done
  return 2
}

# eleven_check: does ElevenLabs accept the saved key? (./studio.sh auth check, the key never shown)
# 0 accepted, 3 rejected or missing, 4 could not be checked now (network, busy)
eleven_check() {
  local rc=0 t0 log="$LOGDIR/auth-check.log"
  t0=$(date +%s)
  ./studio.sh auth check elevenlabs >"$log" 2>&1 </dev/null &
  UI_PID=$!
  _ui_spin "Checking the key with ElevenLabs" "$UI_PID" "$t0" && rc=0 || rc=$?
  UI_PID=""
  case "$rc" in 0|4) return "$rc" ;; *) return 3 ;; esac
}

# switch_tts PROVIDER: drop the ElevenLabs key and rewrite the voice choice in .env
# (init --force keeps the database password and every other key)
switch_tts() {
  local -a sw_args=(--llm "$LLM" --tts "$1" --publish "$PUBLISH" --no-start --force)
  [ -z "$DB_URL" ] || sw_args+=(--database-url "$DB_URL")
  ./studio.sh auth unset elevenlabs >"$LOGDIR/auth-unset.log" 2>&1 \
    || ui_warn "could not remove the ElevenLabs key from .env (./studio.sh auth unset elevenlabs)"
  ui_run "Switching the voice to $2" "$LOGDIR/init-voice.log" ./studio.sh init "${sw_args[@]}" \
    || ui_die "could not switch the voice" "run ./setup.sh again"
  TTS="$1"
}

# eleven_fallback WHY: no working ElevenLabs key. English: switch to Kokoro. Another language:
# Kokoro speaks English only, so ask (or stop). Returns 1 when the user wants to try another key.
eleven_fallback() {
  local fbch=3
  if [ "${CH_LANG:-en}" != en ] && [ "$TUI" = 1 ] && [ "$YES" = 0 ]; then
    ui_warn "$1. Kokoro, the free voice, speaks English only, so it cannot narrate $(lang_name) videos."
    ui_select fbch "What now?" 1 \
      "Try another ElevenLabs key|create a new key on the ElevenLabs page" \
      "OpenAI-compatible voice|any service with an OpenAI-style API, needs a key" \
      "Make the videos in English|keeps the free voice"
    case "$fbch" in
      1) return 1 ;;
      2) switch_tts openai "an OpenAI-compatible voice"; tts_secret; return 0 ;;
      *) CH_LANG=en ;;
    esac
  elif [ "${CH_LANG:-en}" != en ]; then
    ui_die "$1, and Kokoro, the free voice, speaks English only" "set STUDIO_TTS_KEY, or use --language en"
  else
    ui_warn "$1: using Kokoro, the free voice that runs on this machine"
  fi
  switch_tts kokoro Kokoro
  ui_ok "voice: Kokoro (add ElevenLabs later: ./studio.sh auth elevenlabs)"
}

# elevenlabs_secret: connect the user's own ElevenLabs account (their key, their costs), the way
# Claude connects: the browser opens on the key page and setup picks the key up when it is copied.
# The key is checked; no key or a rejected key gets one more try, then the voice falls back to Kokoro.
elevenlabs_secret() {
  local url="https://elevenlabs.io/app/settings/api-keys" tries=0 why="" crc
  if [ -n "${STUDIO_TTS_KEY:-}" ]; then
    save_secret elevenlabs "$STUDIO_TTS_KEY" || ui_die "could not save the ElevenLabs key"
    crc=0; eleven_check || crc=$?
    case "$crc" in
      0) ;;
      4) ui_warn "could not reach ElevenLabs to check the key; kept it (./studio.sh doctor checks it later)" ;;
      *) eleven_fallback "ElevenLabs did not accept STUDIO_TTS_KEY"; return 0 ;;
    esac
  elif has_secret ELEVENLABS_API_KEY && [ "$FORCE" = 0 ]; then
    ui_ok "ElevenLabs key already set"; return 0
  elif [ "$TUI" = 1 ] && [ "$YES" = 0 ]; then
    ui_note "Sign in to ElevenLabs in the browser (your account and plan: ElevenLabs bills the voice minutes)"
    if command -v open >/dev/null 2>&1; then open "$url" >/dev/null 2>&1 || true
    elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$url" >/dev/null 2>&1 || true
    else ui_note "open $url"; fi
    while :; do
      tries=$((tries + 1)); SECRET=""; crc=0
      eleven_from_clipboard || crc=$?
      case "$crc" in
        0) ui_ok "key received from the browser" ;;
        1) ui_secret SECRET "Your ElevenLabs API key (sk_…)" "sk_" || SECRET="" ;;
      esac
      if [ -z "$SECRET" ]; then
        why="No ElevenLabs key arrived"
      else
        save_secret elevenlabs "$SECRET" || ui_die "could not save the key" "try: ./studio.sh auth elevenlabs"
        SECRET=""; crc=0; eleven_check || crc=$?
        case "$crc" in
          0) break ;;
          4) ui_warn "could not reach ElevenLabs to check the key; kept it (./studio.sh doctor checks it later)"
             break ;;
        esac
        why="ElevenLabs did not accept that key"
      fi
      if [ "$tries" -lt 2 ]; then
        ui_warn "$why. One more try: create a new key on the ElevenLabs page and click Copy."
        continue
      fi
      eleven_fallback "$why" && return 0
      tries=0
    done
  else
    eleven_fallback "No ElevenLabs API key (set STUDIO_TTS_KEY)"; return 0
  fi
  ui_ok "ElevenLabs connected"
}

# guess_language TEXT...: he for Hebrew letters, else he when the computer's locale is Hebrew, else
# the language already chosen -> prefills the question
guess_language() {
  if printf '%s' "$*" | LC_ALL=C grep -qF $'\xd7'; then echo he
  elif [ -n "$CH_LANG" ]; then echo "$CH_LANG"
  else case "${LC_ALL:-${LANG:-}}" in he*|iw*) echo he ;; *) echo en ;; esac
  fi
}

# ask_language [TEXT...]: the narrator's language -> CH_LANG. Everything the channel makes follows it.
ask_language() {
  local lch guess def=1
  [ -z "$FIX_LANG" ] || { CH_LANG="$FIX_LANG"; return 4; }
  if [ "$TUI" = 0 ] || [ "$YES" = 1 ]; then CH_LANG=en; return 4; fi
  guess="$(guess_language "$@")"
  case "$guess" in en) def=1 ;; he|iw) def=2 ;; *) def=3 ;; esac
  while :; do
    ui_select lch "What language should the narrator speak?" "$def" \
      "English" "Hebrew" "Another language|type its code, e.g. es, de, pt-BR" || return 3
    case "$lch" in
      2) CH_LANG=he; return 0 ;;
      3) CH_LANG=""
         while [ -z "$CH_LANG" ]; do ui_input CH_LANG "Language code" "" || continue 2; done
         return 0 ;;
      *) CH_LANG=en; return 0 ;;
    esac
  done
}

# ask_llm / ask_db: the Choices steps (run_steps: Esc goes back one question)
ask_llm() {
  local lch
  [ -z "$FIX_LLM" ] || { LLM="$FIX_LLM"; return 4; }
  if [ "$TUI" = 0 ] || [ "$YES" = 1 ]; then LLM=claude-code; return 4; fi
  ui_select lch "Which Claude should write the scripts?" 1 \
    "Claude subscription (Pro/Max)|no API billing" \
    "Anthropic API key|pay per use" \
    "Skip for now|canned scripts, to try it out" || return 3
  case "$lch" in 1) LLM=claude-code ;; 2) LLM=anthropic ;; 3) LLM=fake ;; esac
}
ask_db() {
  local dch
  [ -z "$FIX_DB" ] && [ "$YES" = 0 ] && [ "$TUI" = 1 ] || return 4
  while :; do
    DB_URL=""
    ui_select dch "Which database?" 1 \
      "Bundled Postgres|recommended, nothing to set up" \
      "My own Postgres|paste a connection URL" || return 3
    [ "$dch" = 2 ] || return 0
    while [ -z "$DB_URL" ]; do ui_input DB_URL "Postgres URL (postgresql://user:pass@host:5432/db)" "" || continue 2; done
    return 0
  done
}

# lang_name: the language for menus, in English ("Hebrew", not "he")
lang_name() {
  case "$CH_LANG" in en) echo English ;; he|iw) echo Hebrew ;; ar) echo Arabic ;; es) echo Spanish ;;
    de) echo German ;; fr) echo French ;; ru) echo Russian ;; pt*) echo Portuguese ;; *) echo "$CH_LANG" ;; esac
}

# ask_voice_provider: Kokoro (free, English only), ElevenLabs or an OpenAI-compatible voice -> TTS
ask_voice_provider() {
  local vch
  [ -z "$FIX_TTS" ] || { TTS="$FIX_TTS"; return 4; }
  if [ "$TUI" = 0 ] || [ "$YES" = 1 ]; then TTS=kokoro; [ "$CH_LANG" = en ] || TTS=elevenlabs; return 4; fi
  if [ "$CH_LANG" = en ]; then
    ui_select vch "Which voice?" 1 \
      "Kokoro|free, runs on this machine" \
      "ElevenLabs|your ElevenLabs account, many languages" \
      "OpenAI-compatible voice|needs an API key" || return 3
    case "$vch" in 2) TTS=elevenlabs ;; 3) TTS=openai ;; *) TTS=kokoro ;; esac
  else
    ui_note "Kokoro, the free voice, speaks English only."
    ui_select vch "Which voice for $(lang_name)?" 1 \
      "ElevenLabs|your ElevenLabs account, speaks $(lang_name)" \
      "OpenAI-compatible voice|any service you have with an OpenAI-style API" || return 3
    case "$vch" in 2) TTS=openai ;; *) TTS=elevenlabs ;; esac
  fi
}

# pick_voice: the narrator voice from the provider's list -> CH_VOICE (Enter keeps the default)
pick_voice() {
  local vch k=0 id name desc
  local -a ids=() labels=()
  CH_VOICE=""
  [ "$TUI" = 1 ] && [ "$YES" = 0 ] || return 0
  ui_run "Loading the voices" "$LOGDIR/voices.log" ./studio.sh voices list || {
    ui_warn "could not list the voices; the channel starts with the default voice"; return 0; }
  while IFS=$'\t' read -r id name desc; do
    [ -n "$id" ] || continue
    k=$((k+1)); [ "$k" -le 12 ] || break
    ids+=("$id"); labels+=("$(fit "$name — $desc")")
  done < <(awk -F'\t' 'NF>=2 && $1 !~ / /' "$LOGDIR/voices.log")
  [ "${#ids[@]}" -gt 0 ] || { ui_warn "no voices found; the channel starts with the default voice"; return 0; }
  ui_select vch "Which narrator voice?" 1 "${labels[@]}" "Default voice|the provider's default" || return 3
  [ "$vch" -gt "${#ids[@]}" ] || CH_VOICE="${ids[$((vch-1))]}"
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

# ---------- first channel ----------

user_channels() { # slugs of the channels you made (not the bundled demo), one per line
  local f
  for f in channels/*/channel.yaml; do [ -f "$f" ] && basename "$(dirname "$f")"; done | grep -vx demo || true
}
slugify() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/-/g; s/^-+//' | cut -c1-30 | sed -E 's/-+$//'
}
host_tz() {
  local t; t="$(readlink /etc/localtime 2>/dev/null | sed 's#.*zoneinfo/##' || true)"
  [ -n "$t" ] || t="$(cat /etc/timezone 2>/dev/null || true)"
  printf '%s' "${t:-UTC}"
}

CH_SERIES=0; CH_EPS=0
NEED_UP=0
CH_VOICE=""; CH_SLUG=""; CH_NICHE=""; CH_SUMMARY=""; CH_LOOK=""; CH_SKILL=""; CH_ON=0; CH_ARGS=()

# choose_skill -> CH_SKILL: any Claude skill the user brings. We only suggest; nothing is bundled.
choose_skill() {
  local src="" pick d n=0
  local -a names=() paths=() opts=()
  ui_note "Any Claude Code skill that makes videos or animation can be the look of your channel."
  ui_note "Claude uses it to make every video: slower, and it uses much more of your Claude plan."
  ui_note "Ideas: Lemo-Opuscar, about 100 film styles: https://github.com/lemomo-ai/lemo-opuscar"
  ui_note "Check a skill's license before you use it on a channel that earns money."
  for d in "$HOME"/.claude/skills/*/; do
    [ -f "$d/SKILL.md" ] || continue
    [ "$n" -lt 7 ] || break
    names+=("$(basename "$d")"); paths+=("${d%/}"); n=$((n + 1))
    opts+=("$(basename "$d")|on this computer")
  done
  opts+=("Another folder|type its path, Tab completes it" "A GitHub link|https://github.com/...")
  while :; do
    ui_select pick "Which skill?" 1 "${opts[@]}" || return 3
    if [ "$pick" -le "$n" ]; then
      src="${paths[$((pick - 1))]}"; break
    elif [ "$pick" = $((n + 1)) ]; then
      while :; do
        ui_path src "Skill folder" || continue 2       # Esc: back to "Which skill?"
        if [ -n "$src" ] && [ -d "$src" ]; then src="$(cd "$src" && pwd)"; break 2; fi
        ui_note "there is no folder ${src:-with that name}; try again"
      done
    else
      while :; do
        ui_input src "GitHub link to the skill (or its repo)" "" || continue 2
        case "$src" in https://*|git@*) break 2 ;; *) ui_note "paste a link that starts with https://github.com/" ;; esac
      done
    fi
  done
  CH_SKILL="$src"; CH_LOOK="skill: $(basename "${src%.git}")"
}
# channel_questions: what the first channel makes, how often and how it looks -> CH_SLUG, CH_ARGS
channel_questions() {
  local niche="" idea="" audience="" kind fmt="" pace="" weekly="" eps="" tell="" told style lk look="" slug existing
  existing="$(user_channels | tr '\n' ' ' | sed 's/ *$//')"
  if [ -n "$existing" ]; then
    ui_step "A new channel"
    ui_select kind "You have: $existing. Add another channel?" 2 "Add a new channel" "No, keep what I have"
    [ "$kind" = 1 ] || return 0
  else
    ui_step "Your first channel"
  fi
  ui_note "Tell reel-studio what to make. You can change all of it later. Esc goes back one question."
  run_steps cq_niche cq_idea cq_lang cq_audience cq_kind cq_eps cq_series_pace cq_fmt cq_reels_pace \
    cq_weekly cq_tell cq_style pick_voice

  if [ "$kind" = 2 ]; then
    CH_SERIES=1; CH_EPS="$eps"
    CH_ARGS=(--format series --episodes "$eps" --per-day "$pace")
    CH_SUMMARY="series, seasons of $eps episodes, $pace a day"
  else
    case "$fmt" in
      1) CH_ARGS=(--format shorts --per-day "$pace"); CH_SUMMARY="$pace Reel$([ "$pace" = 1 ] || echo s) a day" ;;
      2) CH_ARGS=(--format both --per-day "$pace" --per-week "$weekly"); CH_SUMMARY="$pace Reels a day + $weekly long a week" ;;
      3) CH_ARGS=(--format long --per-week "$weekly"); CH_SUMMARY="$weekly long videos a week" ;;
    esac
  fi
  CH_ARGS+=(--telling "$tell"); told="a narrator and the characters"
  [ "$tell" != narrator ] || told="a narrator"; [ "$tell" != dialogue ] || told="the characters"
  CH_SUMMARY="$CH_SUMMARY, told by $told"
  # the channel's ID (its folder, and the name in commands) comes from the topic; shown at the end
  slug="$(LC_ALL=C slugify "$niche" || true)"; [ -n "$slug" ] || slug=my-channel
  while [ -e "channels/$slug" ]; do slug="$slug-2"; done
  CH_SLUG="$slug"; CH_NICHE="$niche"
  CH_ARGS+=(--niche "$niche" --audience "$audience" --look "$look" --timezone "$(host_tz)" --language "$CH_LANG")
  [ -z "$CH_VOICE" ] || CH_ARGS+=(--voice "$CH_VOICE")
  [ -z "$idea" ] || CH_ARGS+=(--idea "$idea")
  [ -z "$CH_SKILL" ] || CH_ARGS+=(--skill "$CH_SKILL")
}

# The channel questions, one step each (run_steps): they set channel_questions' locals.
# 0 = answered, 3 = go back, 4 = does not apply.
cq_niche() {
  niche=""
  while [ -z "$niche" ]; do
    ui_input niche "In a few words, what is the channel about?" "" || return 3
    [ -n "$niche" ] || ui_note "for example: surprising space facts, true crime from the 1920s, money tips for students"
  done
}
cq_idea() {
  ui_note "Now describe the channel you have in mind, in your own words: how the videos should feel,"
  ui_note "what a viewer should get from them, channels or videos you like. Claude writes from this."
  ui_input idea "Your idea (Enter to skip)" "" || return 3
}
cq_audience() { ui_input audience "Who is it for?" "curious adults" || return 3; }
cq_kind() {
  ui_note "A series tells one story over several episodes, posted in order."
  ui_note "Reels are standalone videos: each one makes sense on its own."
  ui_select kind "A series, or standalone Reels?" 1 \
    "Standalone Reels|each video stands on its own" \
    "A series|one story told over episodes, in order" || return 3
}
cq_eps() {
  [ "$kind" = 2 ] || return 4
  ui_note "Each season gets a bible first (cast, places, rules, every episode's beats); you approve it."
  ui_select eps "How many episodes in a season?" 2 "6 episodes" "10 episodes|recommended" "20 episodes" "30 episodes" || return 3
  eps=$(echo "6 10 20 30" | cut -d' ' -f"$eps")
}
cq_series_pace() {
  [ "$kind" = 2 ] || return 4
  ui_select pace "How many episodes a day?" 1 "1 a day|recommended" "2 a day" "3 a day" || return 3
}
cq_tell() {
  local q="How is the story told?"
  [ "$kind" = 2 ] || q="How is each video told?"
  ui_select tell "$q" 1 \
    "A narrator|one voice tells the story" \
    "The characters talk|each character has their own voice, no narrator" \
    "Both|a narrator sets the scene, the characters speak the key moments" || return 3
  tell=$(echo "narrator dialogue both" | cut -d' ' -f"$tell")
}
cq_fmt() {
  [ "$kind" = 1 ] || return 4
  ui_select fmt "Which videos?" 1 \
    "Reels / Shorts|vertical, under a minute" \
    "Reels and long videos|long: horizontal, 6-10 minutes, uses much more Claude" \
    "Long videos only|horizontal, 6-10 minutes, YouTube" || return 3
}
cq_reels_pace() {
  [ "$kind" = 1 ] && [ "$fmt" != 3 ] || return 4
  ui_select pace "How many Reels a day?" 3 "1 a day" "2 a day" "3 a day|recommended" "5 a day" || return 3
  pace=$(echo "1 2 3 5" | cut -d' ' -f"$pace")
}
cq_weekly() {
  [ "$kind" = 1 ] && [ "$fmt" != 1 ] || return 4
  ui_select weekly "How many long videos a week?" 2 "1 a week" "2 a week|recommended" "3 a week" || return 3
}
cq_style() {
  local line
  local -a looks=() opts=()
  while :; do
  CH_SKILL=""
  ui_select style "How should the videos look?" 1 \
    "A built-in look|5 colour styles, fast and cheapest" \
    "A skill you choose|any Claude skill: a folder or a GitHub link" || return 3
  if [ "$style" = 2 ]; then
    choose_skill || continue          # Esc in the skill menu: back to this question
    look=midnight; return 0
  fi
  if ! ls previews/looks/*.png >/dev/null 2>&1; then
    ui_run "Drawing a sample of each look" "$LOGDIR/looks.log" ./studio.sh looks preview || true
  fi
  if ls previews/looks/*.png >/dev/null 2>&1; then
    if command -v open >/dev/null 2>&1; then
      open previews/looks/*.png >/dev/null 2>&1 || true; ui_note "the samples are open in another window"
    else
      ui_note "the samples are in previews/looks/"
    fi
  fi
  while IFS= read -r line; do
    looks+=("$(printf '%s' "$line" | sed 's/^"name": "\([^"]*\)".*/\1/')")
    opts+=("$(printf '%s' "$line" | sed 's/^"name": "\([^"]*\)", "description": "\([^";]*\).*/\1|\2/')")
  done < <(./studio.sh looks list --json </dev/null 2>/dev/null | tr -d '\r' | grep -o '"name": "[^"]*", "description": "[^"]*"')
  look=midnight
  if [ "${#looks[@]}" -gt 0 ]; then
    ui_select lk "Which look?" 1 "${opts[@]}" || { looks=(); opts=(); continue; }
    look="${looks[$((lk - 1))]}"
  fi
  CH_LOOK="$look look"
  return 0
  done
}
# Asked right after the description. Already asked in this run: again only when the description is
# written in another language than the answer.
cq_lang() {
  if [ "${LANG_ASKED:-0}" = 1 ]; then
    [ "$(guess_language "$niche" "$idea")" != "$CH_LANG" ] || return 4
    [ -z "$FIX_LANG" ] || return 4
    local before="$CH_LANG"; CH_LANG=""
    ask_language "$niche" "$idea" || { CH_LANG="$before"; return 3; }
  else
    ask_language "$niche" "$idea" || return $?
  fi
  voice_for_language
}

kokoro_set() { ./studio.sh auth status --json 2>/dev/null | tr -d '\r' | grep -q '"tts": "kokoro"'; }

# voice_for_language: the free voice speaks English only. A channel in another language gets another
# voice now, or is made in English.
voice_for_language() {
  local vch
  while [ "$CH_LANG" != en ] && kokoro_set; do
    ui_warn "Kokoro, the free voice, speaks English only, so it cannot narrate a $(lang_name) channel"
    ui_select vch "What now?" 1 \
      "Connect ElevenLabs|your ElevenLabs account, speaks $(lang_name)" \
      "OpenAI-compatible voice|any service with an OpenAI-style API" \
      "Make the channel in English|keeps the free voice" || return 3
    case "$vch" in
      1) ./studio.sh auth elevenlabs && NEED_UP=1 || ui_warn "ElevenLabs was not connected" ;;
      2) ./studio.sh auth openai && NEED_UP=1 || ui_warn "the voice was not connected" ;;
      *) CH_LANG=en ;;
    esac
  done
}

# propose_ideas COUNT [SHOWN...] -> NEW_T / NEW_W: topic ideas from the research, each with its reason
# (setup reads the two line shapes `topics propose` prints: "N. topic" and "   why: reason")
NEW_T=(); NEW_W=()
propose_ideas() {
  local count="$1" log="$LOGDIR/propose.log" t line; shift
  local -a avoid=()
  for t in "$@"; do avoid+=(--avoid "$t"); done
  NEW_T=(); NEW_W=()
  ui_run "Picking $count topic$([ "$count" = 1 ] || echo s) from the research" "$log" \
    ./studio.sh topics propose "$CH_SLUG" --count "$count" ${avoid[@]+"${avoid[@]}"} || return 1
  while IFS= read -r line; do
    case "$line" in
      "   why: "*) if [ "${#NEW_T[@]}" -gt "${#NEW_W[@]}" ]; then NEW_W+=("${line#   why: }"); fi ;;
      [0-9]". "*|[0-9][0-9]". "*)
        if [ "${#NEW_T[@]}" -gt "${#NEW_W[@]}" ]; then NEW_W+=(""); fi
        NEW_T+=("${line#*. }") ;;
    esac
  done < <(tr -d '\r' <"$log")
  if [ "${#NEW_T[@]}" -gt "${#NEW_W[@]}" ]; then NEW_W+=(""); fi
  [ "${#NEW_T[@]}" -gt 0 ]
}
fit() { # fit TEXT: one menu line (a wrapped line would break the menu's redraw)
  local w=$(( $(tui_cols) - 12 )); [ "$w" -ge 30 ] || w=30
  printf '%s' "$1" | tr '|' '/' | awk -v w="$w" '{ if (length($0) > w) print substr($0, 1, w - 1) "…"; else print }'
}

# show_bible LOG: the summary lines `season draft|revise` prints, and the whole bible's file
show_bible() {
  local line file=""
  printf '\n'
  while IFS= read -r line; do
    case "$line" in
      "title: "*) printf '  %s%s%s\n' "$C_B" "${line#title: }" "$C_0" ;;
      "logline: "*) ui_note "${line#logline: }" ;;
      "episodes: "*) ui_note "${line#episodes: } episodes" ;;
      "cast: "*) ui_note "Cast: ${line#cast: }" ;;
      "arc "*) ui_note "Arc ${line#arc }" ;;
      "file: "*) file="${line#file: }" ;;
    esac
  done < <(tr -d '\r' <"$1")
  if [ -n "$file" ] && [ -f "$file" ]; then
    if command -v open >/dev/null 2>&1; then
      open "$file" >/dev/null 2>&1 || true; ui_note "the whole bible is open in another window ($file)"
    else
      ui_note "the whole bible: $file"
    fi
  fi
  printf '\n'
}

# pick_reference: choose a bible to start from (one you already have, or a file) -> REF_ARGS
REF_ARGS=()
pick_reference() {
  local ref src f cnt=0
  local -a refs=() opts=()
  REF_ARGS=()
  for f in channels/*/seasons/*/bible.md; do
    [ -f "$f" ] || continue
    case "$f" in "channels/$CH_SLUG/"*) continue ;; esac
    [ "$cnt" -lt 5 ] || break
    refs+=("$f"); cnt=$((cnt + 1))
    opts+=("$(printf '%s' "$f" | sed -E 's#^channels/([^/]+)/seasons/0*([0-9]+)/bible.md$#Season \2 of \1#')|a bible you already have")
  done
  while :; do
    ui_select ref "Which bible should it follow?" 1 ${opts[@]+"${opts[@]}"} \
      "A file on this computer|type its path, Tab completes it" \
      "Never mind|keep the bible you have" || return 1
    if [ "$ref" -le "$cnt" ]; then
      REF_ARGS=(--reference "${refs[$((ref - 1))]}"); return 0
    fi
    [ "$ref" = $((cnt + 1)) ] || return 1
    while :; do
      ui_path src "Bible file (.md, .txt or .json)" || continue 2
      [ -n "$src" ] || return 1
      [ -f "$src" ] && break 2
      ui_note "there is no file $src; try again"
    done
  done
  mkdir -p "channels/$CH_SLUG/seasons"
  cp "$src" "channels/$CH_SLUG/seasons/reference-$(basename "$src")"
  REF_ARGS=(--reference "channels/$CH_SLUG/seasons/reference-$(basename "$src")")
}

SEASON_PREMISE=""
# season_pick IDEA...: which idea is season one -> SEASON_PREMISE (returns 3 on Esc)
season_pick() {
  local pick f
  local -a labels=()
  for f in "$@"; do labels+=("$(fit "$f")"); done
  ui_select pick "Which idea should season 1 be?" 1 "${labels[@]}" || return 3
  SEASON_PREMISE="${!pick}"
}
# season_bible IDEA...: write the bible for SEASON_PREMISE and get it approved. Esc in the review
# menu goes back to choosing the idea (and writes that idea's bible).
season_bible() {
  local act notes rc log="$LOGDIR/season.log"
  local -a args=()
  ui_step "Season 1"
  ui_note "A series is made season by season. Each season has a bible: the premise, the cast,"
  ui_note "the places, the rules and every episode's beats. Nothing is made until you approve it."
  ui_note "Season 1: $(fit "$SEASON_PREMISE")"
  if ! ui_run "Writing the season 1 bible ($CH_EPS episodes, a few minutes)" "$log" \
       ./studio.sh season draft "$CH_SLUG" --premise "$SEASON_PREMISE" ${args[@]+"${args[@]}"}; then
    ui_warn "no bible this time: ./studio.sh season draft $CH_SLUG writes one"
    return 1
  fi
  while :; do
    show_bible "$log"
    rc=0; UI_CAN_BACK=1
    ui_select act "Season 1's bible. What now?" 1 \
      "Approve it|episodes are made from it, in order" \
      "Change something|tell Claude what to change" \
      "Write another one|a new bible for the same idea" \
      "Follow a bible you have|rewrite it in the shape of one of yours" || rc=$?
    if [ "$rc" = 3 ]; then                          # Esc: choose the idea again
      season_pick "$@" || { UI_CAN_BACK=0; continue; }
      act=3; args=()
    fi
    UI_CAN_BACK=0
    case "$act" in
      1)
        ui_run "Approving season 1" "$LOGDIR/season-approve.log" ./studio.sh season approve "$CH_SLUG" && return 0
        ui_warn "not approved; try: ./studio.sh season approve $CH_SLUG"; return 1 ;;
      2)
        UI_CAN_BACK=1; ui_input notes "What should change? (cast, an episode, the tone...)" "" || notes=""
        UI_CAN_BACK=0
        [ -n "$notes" ] || continue
        if ui_run "Rewriting the bible" "$log.new" ./studio.sh season revise "$CH_SLUG" --notes "$notes"; then
          mv "$log.new" "$log"
        else
          ui_warn "it could not be rewritten; the last version is kept"
        fi ;;
      3)
        if ui_run "Writing another bible" "$log.new" \
             ./studio.sh season draft "$CH_SLUG" --premise "$SEASON_PREMISE" ${args[@]+"${args[@]}"}; then
          mv "$log.new" "$log"
        else
          ui_warn "no new bible this time; the last version is kept"
        fi ;;
      4)
        UI_CAN_BACK=1; pick_reference || { UI_CAN_BACK=0; continue; }
        UI_CAN_BACK=0
        args=(${REF_ARGS[@]+"${REF_ARGS[@]}"})
        if ui_run "Writing the bible from yours" "$log.new" \
             ./studio.sh season draft "$CH_SLUG" --premise "$SEASON_PREMISE" ${args[@]+"${args[@]}"}; then
          mv "$log.new" "$log"
        else
          ui_warn "no new bible this time; the last version is kept"
        fi ;;
    esac
  done
}

# show_sample FILE: sample-script.md on screen, its breakdown as a table with lines. Narrow
# terminals put the on-screen headline under the spoken line instead of in its own column.
show_sample() {
  local cols; cols="$(tui_cols)"
  LC_ALL=C awk -v C="$cols" -v B="$C_B" -v D="$C_DIM" -v Z="$C_0" -v A="$C_ACC" '
    function trim(x) { gsub(/^ +| +$/, "", x); return x }
    function dl(x) { gsub(/[\200-\277]/, "", x); return length(x) }   # characters, not bytes
    function rep(ch, n,   o) { o = ""; while (n-- > 0) o = o ch; return o }
    function wrap(text, w, out,   k, i, words, line, n) {     # -> out[1..n], returns n
      k = split(text, words, " "); line = ""; n = 0
      for (i = 1; i <= k; i++) {
        while (dl(words[i]) > w) { if (line != "") { out[++n] = line; line = "" }
                                       out[++n] = substr(words[i], 1, w); words[i] = substr(words[i], w + 1) }
        if (line != "" && length(line) + 1 + dl(words[i]) > w) { out[++n] = line; line = words[i] }
        else line = (line == "" ? words[i] : line " " words[i])
      }
      if (line != "" || n == 0) out[++n] = line
      return n
    }
    function rule(l, m, r,   i, o) {
      o = "    " D l
      for (i = 1; i <= NC; i++) o = o rep("─", WD[i] + 2) (i < NC ? m : r)
      print o Z
    }
    function cells(v, hi,   i, j, n, mx, L, o, t) {      # v[1..NC] -> one wrapped table row
      mx = 0
      for (i = 1; i <= NC; i++) { n = wrap(v[i], WD[i], L); for (j = 1; j <= n; j++) T[i, j] = L[j]; H[i] = n; if (n > mx) mx = n }
      for (j = 1; j <= mx; j++) {
        o = "    " D "│" Z
        for (i = 1; i <= NC; i++) {
          t = (j <= H[i]) ? T[i, j] : ""
          o = o " " (hi[i] ? hi[i] : "") t (hi[i] ? Z : "") rep(" ", WD[i] - dl(t)) " " D "│" Z
        }
        print o
      }
    }
    BEGIN {
      wide = (C >= 100); NC = wide ? 5 : 4
      WD[1] = 2; WD[2] = 14; WD[3] = 7
      if (wide) { WD[5] = 22; WD[4] = C - 4 - 16 - WD[1] - WD[2] - WD[3] - WD[5] - 1 }
      else WD[4] = C - 4 - 13 - WD[1] - WD[2] - WD[3] - 1
      if (WD[4] < 20) WD[4] = 20
      HEAD[1] = "#"; HEAD[2] = "Beat"; HEAD[3] = "Time"; HEAD[4] = "Says"; HEAD[5] = "On screen"
    }
    /^# / { sub(/^# /, ""); print "    " B $0 Z; next }
    /^\| *# *\|/ { rule("┌", "┬", "┐"); for (i = 1; i <= NC; i++) { hb[i] = B }; cells(HEAD, hb); rows = 0; next }
    /^\|[-| ]+\|$/ { next }
    /^\|/ {
      split($0, c, "|")
      rule("├", "┼", "┤")
      v[1] = trim(c[2]); v[2] = trim(c[3]); v[3] = trim(c[4]); v[4] = trim(c[5])
      if (wide) v[5] = trim(c[6]); else if (trim(c[6]) != "") v[4] = v[4] "  [on screen: " trim(c[6]) "]"
      split("", hl); hl[2] = A
      cells(v, hl); intable = 1; next
    }
    { if (intable) { rule("└", "┴", "┘"); intable = 0 } print "    " $0 }
    END { if (intable) rule("└", "┴", "┘") }
  ' "$1"
}

# channel_go: create the channel, research it, agree on 3 first topics, show a sample script, switch it on
channel_go() {
  [ -n "$CH_SLUG" ] || return 0
  local act which k pick
  local -a ideas=() whys=() shown=() labels=()
  ui_run "Creating the channel $CH_SLUG" "$LOGDIR/channel.log" ./studio.sh channel create "$CH_SLUG" "${CH_ARGS[@]}" \
    || { ui_warn "the channel was not created; fix the error above and run ./setup.sh again"; CH_SLUG=""; return 0; }

  ui_step "Topics"
  ui_note "Claude first searches the web for what is trending in this niche now (news, Shorts and"
  ui_note "TikTok trends, searches, Reddit) and what works in it, then picks topics from that."
  if ui_run "Researching what is trending in $CH_NICHE (a few minutes)" "$LOGDIR/research.log" \
       ./studio.sh topics research "$CH_SLUG"; then
    if grep -q '^trend: ' "$LOGDIR/research.log"; then
      ui_note "trending now:"
      tr -d '\r' <"$LOGDIR/research.log" | grep '^trend: ' | head -n 3 | sed 's/^trend: /      · /'
    else
      ui_warn "no web access this time, so nothing trending; the topics come from Claude's own knowledge"
    fi
  else
    ui_warn "no research this time; the topics come from Claude's own knowledge"
  fi
  if propose_ideas 3; then
    ideas=("${NEW_T[@]}"); whys=("${NEW_W[@]}"); shown=("${NEW_T[@]}")
    local list=1
    while :; do
      if [ "$list" = 1 ]; then
        printf '\n'
        for k in "${!ideas[@]}"; do
          printf '  %s%d. %s%s\n' "$C_B" $((k + 1)) "${ideas[$k]}" "$C_0"
          [ -z "${whys[$k]}" ] || ui_note "   why: ${whys[$k]}"
        done
        printf '\n'
      fi
      list=1
      ui_select act "Your first ${#ideas[@]} $([ "$CH_SERIES" = 1 ] && echo "season ideas" || echo topics). What now?" 1 \
        "Keep these|7 more are added, to start with 10" "Swap one" "Show me ${#ideas[@]} others"
      case "$act" in
        1)
          [ "$CH_SERIES" = 1 ] || break
          UI_CAN_BACK=1; season_pick "${ideas[@]}" && { UI_CAN_BACK=0; break; }
          UI_CAN_BACK=0; printf '\033[1A\r\033[K'; list=0 ;;   # Esc: back to this menu
        2)
          labels=(); for k in "${!ideas[@]}"; do labels+=("$(fit "${ideas[$k]}")"); done
          UI_CAN_BACK=1
          if ! ui_select which "Which one should go?" 1 "${labels[@]}"; then
            UI_CAN_BACK=0; printf '\033[1A\r\033[K'; list=0; continue
          fi
          # shellcheck disable=SC2034  # read by ui_select (scripts/tui.sh)
          UI_CAN_BACK=0
          if propose_ideas 1 "${shown[@]}"; then
            ideas[$((which - 1))]="${NEW_T[0]}"; whys[$((which - 1))]="${NEW_W[0]}"; shown+=("${NEW_T[0]}")
          else
            ui_warn "no new idea this time; try again"
          fi ;;
        3)
          if propose_ideas "${#ideas[@]}" "${shown[@]}"; then
            ideas=("${NEW_T[@]}"); whys=("${NEW_W[@]}"); shown+=("${NEW_T[@]}")
          else
            ui_warn "no new ideas this time; try again"
          fi ;;
      esac
    done
    ui_run "Saving the topics" "$LOGDIR/topics.log" ./studio.sh topics add "$CH_SLUG" "${ideas[@]}" || true
    # the bank always holds 10 ideas: 7 more from the same research (the stack keeps it at 10 later)
    local -a avoid=()
    for k in "${shown[@]}"; do avoid+=(--avoid "$k"); done
    if ui_run "Filling the topic bank to 10 ideas" "$LOGDIR/topics-fill.log" \
         ./studio.sh topics propose "$CH_SLUG" --count 7 --add "${avoid[@]}"; then
      ui_note "10 topics ready; when the bank runs low, Claude looks up what is trending and adds more"
    else
      ui_warn "the other topics come later: the stack keeps the bank at 10 by itself"
    fi

    local sample_topic
    if [ "$CH_SERIES" = 1 ]; then
      season_bible ${ideas[@]+"${ideas[@]}"} || true
      sample_topic="$SEASON_PREMISE"
      ui_step "A sample script"
      ui_note "Before anything is made, here is how episode one would sound."
    else
      ui_step "A sample script"
      ui_note "Before anything is made, here is how a video on one of them would sound."
      labels=(); for k in "${!ideas[@]}"; do labels+=("$(fit "${ideas[$k]}")"); done
      ui_select pick "Which topic should Claude write it for?" 1 "${labels[@]}"
      sample_topic="${ideas[$((pick - 1))]}"
    fi
    if ui_run "Writing the sample script" "$LOGDIR/sample.log" ./studio.sh topics sample "$CH_SLUG" "$sample_topic" \
       && [ -f "channels/$CH_SLUG/sample-script.md" ]; then
      printf '\n'
      show_sample "channels/$CH_SLUG/sample-script.md"
      printf '\n'
      ui_note "Every video is written this way: a hook, a picture, the turn, a payoff that loops back."
      ui_note "Not your style? Change channels/$CH_SLUG/prompts/ (and the research in channels/$CH_SLUG/research.md)."
    else
      ui_warn "no sample this time: ./studio.sh topics sample $CH_SLUG \"<topic>\" writes one"
    fi
  else
    ui_warn "no topic ideas yet: add some with ./studio.sh topics add $CH_SLUG \"...\""
  fi
  if ui_confirm "Start making videos now?" y; then
    ui_run "Switching $CH_SLUG on" "$LOGDIR/channel-on.log" ./studio.sh channel on "$CH_SLUG" && CH_ON=1 || true
  fi
}

# ---------- main ----------

welcome() {
  printf '\n'
  ui_box "✻ Welcome to reel-studio" "" "Topics in, narrated short videos out." "" "cwd: $PWD"
}
welcome

ui_step "Checking this machine"
state="$(studio_docker_state)"
[ "$state" = ok ] || ui_die "$(studio_docker_error "$state")" "$(studio_docker_hint "$state"), then run ./setup.sh again"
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
  run_steps ask_language ask_llm ask_voice_provider ask_db
  LANG_ASKED=1
  case "$LLM" in claude-code|anthropic|fake) ;; *) ui_die "unknown --llm '$LLM'" "use claude-code, anthropic or fake" ;; esac
  case "$TTS" in kokoro|elevenlabs|openai|fake) ;; *) ui_die "unknown --tts '$TTS'" "use kokoro, elevenlabs, openai or fake" ;; esac
  [ "$TTS" != kokoro ] || [ "$CH_LANG" = en ] \
    || ui_die "Kokoro, the free voice, speaks English only, so it cannot narrate $(lang_name) videos" \
         "use --tts elevenlabs or --tts openai, or --language en"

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
  [ "$TTS" != elevenlabs ] || ui_step "Connect ElevenLabs"
  tts_secret
  [ "$YES" = 1 ] || optional_services
fi

# ---------- start ----------
if [ "$START" = 1 ] && { [ "$YES" = 1 ] || [ "$TUI" = 0 ] || ui_confirm "Start reel-studio now?" y; }; then
  ui_bg "$LOGDIR/up.log" ./studio.sh up --onboarded
  if [ "$TUI" = 1 ] && [ "$YES" = 0 ]; then
    ui_note "reel-studio is starting in the background while you set up your channel"
    channel_questions
  fi
  ui_step "Starting reel-studio"
  if ui_wait "Starting the stack and checking it (first time: a few minutes)" "$LOGDIR/up.log"; then
    started=1
    # a voice connected during the channel questions: restart so the workers use it
    [ "$NEED_UP" = 0 ] || ui_run "Restarting with the new voice" "$LOGDIR/up-voice.log" ./studio.sh up || true
  else
    started=0; ui_warn "it started, but some checks fail: ./studio.sh doctor shows what to fix"
  fi
  if [ "$START_POSTIZ" = 1 ]; then
    ui_run "Starting Postiz (http://localhost:4007)" "$LOGDIR/postiz-up.log" \
      docker compose -f compose.postiz.yml -p postiz --env-file postiz.env up -d || true
  fi
  if [ "$started" = 1 ]; then
    channel_go
  elif [ -n "$CH_SLUG" ]; then
    ui_warn "the channel was not created because the stack is not healthy; run ./setup.sh again after ./studio.sh doctor"
    CH_SLUG=""
  fi
  posting="saved here; to post them: ./setup.sh --services"
  ./studio.sh auth status --json 2>/dev/null | grep -q '"publish": "postiz"' && posting="posted at the channel's times" || true
  printf '\n'
  if [ "$CH_ON" = 1 ]; then
    ui_box "✓ reel-studio is making videos" "" \
      "Channel:  $CH_NICHE" \
      "Makes:    $CH_SUMMARY, $CH_LOOK, in $(lang_name)" \
      "ID:       $CH_SLUG (used in the commands below)" \
      "Videos:   $posting" \
      "The first video is being made now." "" \
      "Follow it:     ./studio.sh status" \
      "Dashboard:     $(dashboard_url)" \
      "Get a video:   ./studio.sh export <story id>" \
      "Pause:         ./studio.sh channel off $CH_SLUG"
  elif [ -n "$CH_SLUG" ]; then
    ui_box "✓ reel-studio is running" "" \
      "Channel $CH_NICHE (ID: $CH_SLUG) is ready but off." \
      "Try one video:   ./studio.sh preview $CH_SLUG" \
      "Start it:        ./studio.sh channel on $CH_SLUG" \
      "Dashboard:       $(dashboard_url)"
  elif [ "$started" = 1 ]; then
    ui_box "✓ reel-studio is running" "" \
      "Add a channel:  ./setup.sh  (or /onboard in Claude Code)" \
      "Watch it:       ./studio.sh status" \
      "Dashboard:      $(dashboard_url)"
  fi
else
  printf '\n'
  ui_box "✓ Setup done" "" "Start it with:  ./studio.sh up"
fi
