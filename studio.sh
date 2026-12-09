#!/usr/bin/env bash
# Run reel-studio commands from the repo folder:
#   ./studio.sh init                 write .env (generated passwords), build the image, start
#   ./studio.sh auth claude          paste your Claude token (hidden)
#   ./studio.sh channel create space --niche "surprising space facts" --audience "curious teens"
#   ./studio.sh channel create space ... --skill ~/my-video-skill   (or a git URL: your own skill makes the videos)
#   ./studio.sh preview space        make one video without posting it -> previews/space-<id>.mp4
#   ./studio.sh status | doctor | help        (every command takes --json; see docs/cli.md)
#
# Each command runs the `studio` CLI in the reel-studio image, in one of three ways:
#   plain        docker run, repo mounted at /repo, as your user: works before .env exists
#   stack-write  docker compose run --no-deps as your user, channels/ and previews/ writable
#   stack        docker compose run --rm orchestrator (the stack's environment and database)
# up, down and detect run here on the host. STUDIO_IMAGE overrides the image tag (plain and compose;
# compose.yaml reads it too). Default reel-studio:local.
# When a channel's videos are made by a skill (channel create --skill), up and down add
# compose.agent.yaml (agent workers) and build STUDIO_AGENT_IMAGE (reel-studio-agent:local) (rebuilt from cache on every up, so it follows the base image).
set -euo pipefail
ORIG_PWD="$PWD"     # relative --skill folders are relative to where you ran this
cd "$(dirname "$0")"
# shellcheck source=scripts/install-deps.sh
. scripts/install-deps.sh
studio_paths        # `claude` and `docker` a fresh shell may not have on PATH yet

# shellcheck source=scripts/python.sh
. scripts/python.sh
# shellcheck source=scripts/image.sh
. scripts/image.sh
# the Python 3.9+ the host helpers run with (STUDIO_PYTHON overrides; empty when there is none). One with
# hashlib.scrypt comes first (the setup chat needs it); most helpers also run without, so don't lose them.
PY="$(studio_find_python || studio_find_python any || true)"

IMAGE="${STUDIO_IMAGE:-reel-studio:local}"
AGENT_IMAGE="${STUDIO_AGENT_IMAGE:-reel-studio-agent:local}"
# Keep in sync with TRANSPORTS in studio/cli_common.py (tests/test_cli_transport.py checks it).
PLAIN="init auth help looks channel:create channel:new channel:templates channel:show channel:telling topics:add topics:list season:show season:list channel:ending channel:slots channel:look channel:edit channel:prompt channel:posting notify budget:set tunnel analytics:access"
STACK_WRITE="topics:generate topics:research topics:propose topics:sample export season:draft season:revise season:approve voices:sample voices:design channel:website channel:parse idea"
HOST="up down detect report skills channel:skill-check auth:claude-code auth:codex tunnel:auto tunnel:start tunnel:stop tunnel:dashboard connect"

JSON=0
for a in "$@"; do [ "$a" = "--json" ] && JSON=1; done
if [ -t 0 ] && [ -t 1 ]; then INTERACTIVE=1; else INTERACTIVE=0; fi

say() { printf '%s\n' "$*" >&2; }
in_list() { case " $2 " in *" $1 "*) return 0 ;; esac; return 1; }
has_flag() { local f="$1" a; shift; for a in "$@"; do [ "$a" = "$f" ] && return 0; done; return 1; }
json_str() { printf '"%s"' "$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')"; }
fail() { # fail "message" "hint": one JSON object with --json, else text on stderr
  if [ "$JSON" = 1 ]; then
    printf '{"ok": false, "error": %s, "hint": %s}\n' "$(json_str "$1")" "$(json_str "${2:-}")"
  else
    say "error: $1"; [ -z "${2:-}" ] || say "hint: $2"
  fi
  exit 1
}

transport_of() { # transport_of CMD [SUB]
  if in_list "$1" "$HOST" || in_list "$1:${2:-}" "$HOST"; then echo host
  elif in_list "$1:${2:-}" "$PLAIN" || in_list "$1" "$PLAIN"; then echo plain
  elif in_list "$1:${2:-}" "$STACK_WRITE" || in_list "$1" "$STACK_WRITE"; then echo stack-write
  else echo stack; fi
}

need_docker() {
  local s; s="$(studio_docker_state)"
  case "$s" in ok|no_compose) return 0 ;; esac     # compose is checked where it is used
  fail "$(studio_docker_error "$s")" "$(studio_docker_hint "$s")"
}

ensure_image() {
  need_docker
  image_get || fail "docker build failed" "see the build output above"
}

need_env() {
  [ -f .env ] || fail "no .env yet" "run ./studio.sh init first"
  need_docker
}

project_name() { # compose's default project name: the folder name, normalised
  local p="${COMPOSE_PROJECT_NAME:-$(basename "$PWD")}"
  printf '%s' "$p" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-'
}

stack_running() {
  [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$(project_name)" \
    --filter label=com.docker.compose.service=orchestrator 2>/dev/null)" ]
}

run_plain() {
  ensure_image
  local tty=(-i) envs=() prev="" a
  [ "$INTERACTIVE" = 1 ] && tty=(-i -t)
  for a in "$@"; do   # --from-env VAR: pass the variable into the container by name, never its value
    [ "$prev" = "--from-env" ] && envs+=(-e "$a")
    case "$a" in --from-env=*) envs+=(-e "${a#--from-env=}") ;; esac
    prev="$a"
  done
  # the usage-count off switches (docs/telemetry.md), when set in the shell
  [ -z "${STUDIO_TELEMETRY:-}" ] || envs+=(-e STUDIO_TELEMETRY)
  [ -z "${DO_NOT_TRACK:-}" ] || envs+=(-e DO_NOT_TRACK)
  docker run --rm "${tty[@]}" --user "$(id -u):$(id -g)" -e HOME=/tmp \
    --add-host host.docker.internal:host-gateway \
    -v "$PWD:/repo" -w /repo -e STUDIO_CONFIG=/repo/studio.yaml \
    ${envs[@]+"${envs[@]}"} "$IMAGE" "$@"
}

compose_tty() { # -T unless interactive and not capturing the output (CAPTURE=1)
  if [ "$INTERACTIVE" = 0 ] || [ "${CAPTURE:-0}" = 1 ]; then echo "-T"; fi
}

run_stack_write() {
  need_env
  case "$1:${2:-}" in export:*|voices:*|season:approve) ;; *) claude_bridge_ensure; ensure_image ;; esac   # the rest ask Claude
  compose_env
  mkdir -p channels previews     # created by you, not by Docker as root
  local t; t="$(compose_tty)"
  mkdir -p "${OUT_DIR:-previews}"
  docker compose run --rm --no-deps ${t:+"$t"} --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "$PWD/channels:/rw/channels" -e STUDIO_CHANNELS_DIR=/rw/channels -v "$(cd "${OUT_DIR:-previews}" && pwd):/out" orchestrator "$@"
}

run_out() { # run_out DEFAULT_DIR CMD... [--out DIR]: DIR (default DEFAULT_DIR) is mounted at /out
  local out="$1" args=() prev="" a; shift
  for a in "$@"; do
    if [ "$prev" = "--out" ]; then out="$a"; args+=(/out); prev=""; continue; fi
    case "$a" in --out=*) out="${a#--out=}"; args+=(--out=/out); prev=""; continue ;; esac
    args+=("$a"); prev="$a"
  done
  if ! has_flag --out "$@" && ! printf '%s\n' "$@" | grep -q '^--out='; then args+=(--out /out); fi
  mkdir -p "$out"
  OUT_DIR="$out" CAPTURE=1 run_stack_write "${args[@]}" | sed "s#/out/#${out%/}/#g"
}
cmd_export() { run_out previews export "$@"; } # export ID [--out DIR]

run_stack() {
  need_env
  case "$1" in preview|doctor) claude_bridge_ensure; ensure_image ;; esac
  compose_env
  local t; t="$(compose_tty)"
  docker compose run --rm ${t:+"$t"} orchestrator "$@"
}

# ---------- channels made by a skill: agent workers ----------

uses_skill() { # does any channels/*/channel.yaml make its videos with a skill (an indented `skill:` key)?
  local f
  for f in channels/*/channel.yaml; do
    [ -f "$f" ] || continue
    if grep -qE '^[[:space:]]+(-[[:space:]]+)?skill:[[:space:]]*[^[:space:]#]' "$f"; then return 0; fi
  done
  return 1
}

agent_running() {
  [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$(project_name)" \
    --filter label=com.docker.compose.service=worker-agent 2>/dev/null)" ]
}

with_agent_compose() { # export COMPOSE_FILE = the usual files + compose.agent.yaml
  local files="${COMPOSE_FILE:-}" f
  if [ -z "$files" ]; then
    files=compose.yaml
    for f in compose.override.yaml compose.override.yml; do [ -f "$f" ] && files="$files:$f"; done
  fi
  case ":$files:" in *":compose.agent.yaml:"*) ;; *) files="$files:compose.agent.yaml" ;; esac
  export COMPOSE_FILE="$files"
}

# the image `up --fast` built a moment ago: a rebuild gets a new id, which restarts every container (the
# dashboard under the user) for nothing. shortcut: trusted for 15 minutes (setup's ups), then builds as before
fresh_image() {
  [ -n "$(find "$CHOST_DIR/fast-image" -mmin -15 2>/dev/null)" ] \
    && [ "$(cat "$CHOST_DIR/fast-image")" = "$(docker image inspect -f '{{.Id}}' "$IMAGE" 2>/dev/null)" ]
}

ensure_agent_image() { # always rebuild (cached, quick when nothing changed) so it never lags the base
  local first=0
  docker image inspect "$AGENT_IMAGE" >/dev/null 2>&1 || first=1
  fresh_image || docker build -q -t "$IMAGE" . >/dev/null 2>&1 || docker build -t "$IMAGE" . 1>&2 \
    || fail "docker build failed" "see the build output above"
  [ "$first" = 0 ] || say "building $AGENT_IMAGE for the channels made by a skill (the first time takes a few minutes)"
  docker build -q -f Dockerfile.agent --build-arg BASE="$IMAGE" -t "$AGENT_IMAGE" . >/dev/null 2>&1 \
    || docker build -f Dockerfile.agent --build-arg BASE="$IMAGE" -t "$AGENT_IMAGE" . 1>&2 \
    || fail "building $AGENT_IMAGE failed" "see the build output above"
}

# ---------- GPU render helper (studio/gpuhost): a skill's frames on this computer's graphics chip ----------
# Docker on a Mac can't reach the graphics chip, so the agent workers draw WebGL in software. When a
# channel's skill has a known renderer (studio/gpuhost/renderers.py), up starts a small helper here
# (python3, stdlib only; 127.0.0.1 only; a token on every request) that runs that renderer on the
# film folders the agent sends. It is used only when its own browser reports a hardware GPU and the
# agent workers can reach it; otherwise nothing changes and skill videos render on the CPU.
# STUDIO_GPU_HELPER=0 turns it off; STUDIO_GPU_PORT (default 4031) moves it; STUDIO_GPU_BIND sets
# the address it listens on (see gpu_bind).
GPU_DIR=".gpu-render"
GPU_PORT="${STUDIO_GPU_PORT:-4031}"
GPU_BIND=""

gpu_bind() { # where the helper listens so the containers' host.docker.internal reaches it:
  # Docker Desktop (Mac, Windows/WSL2, Linux) forwards it to this computer's 127.0.0.1; Docker Engine
  # on Linux maps it (extra_hosts host-gateway) to the default bridge's gateway, an address only this
  # computer and its containers have.
  if [ -n "${STUDIO_GPU_BIND:-}" ]; then printf '%s' "$STUDIO_GPU_BIND"; return 0; fi
  if docker info --format '{{.OperatingSystem}}' 2>/dev/null | grep -qi 'docker desktop'; then printf '127.0.0.1'; return 0; fi
  case "$(uname -s)" in Linux) ;; *) printf '127.0.0.1'; return 0 ;; esac
  local gw
  gw="$(docker network inspect bridge --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}' 2>/dev/null | tr -d ' \r\n')"
  printf '%s' "${gw:-127.0.0.1}"
}

gpu_pid() { # the running helper's pid, if any
  local p
  p="$(cat "$GPU_DIR/server.pid" 2>/dev/null || true)"
  [ -n "$p" ] && kill -0 "$p" 2>/dev/null && printf '%s' "$p"
}

gpu_stop() {
  local p
  p="$(gpu_pid || true)"
  [ -z "$p" ] || kill "$p" 2>/dev/null || true
  rm -f "$GPU_DIR/server.pid"
}

gpu_health() { # the helper's /health JSON (exit non-zero when it doesn't answer)
  curl -fsS --max-time 5 -H "X-GPU-Token: $(cat "$GPU_DIR/token" 2>/dev/null)" "http://${GPU_BIND:-127.0.0.1}:$GPU_PORT/health" 2>/dev/null
}

gpu_why() { # one line from `prepare` JSON on stdin: why no renderer has a hardware GPU
  "$PY" -c 'import json,sys
try: d=json.loads(sys.stdin.read() or "{}")
except ValueError: d={}
r=d.get("renderers") or {}
print("; ".join(n+": "+(v.get("error") or ("software graphics ("+(v.get("gpu") or "none")+")")) for n,v in r.items()) or "no channel skill has a GPU renderer")' 2>/dev/null || echo "Python failed"
}

gpu_helper_up() { # start the helper; export GPU_RENDER_URL/TOKEN for the agent workers when it has a GPU
  export GPU_RENDER_URL="" GPU_RENDER_TOKEN=""
  if [ "${STUDIO_GPU_HELPER:-1}" = 0 ]; then say "GPU helper: off (STUDIO_GPU_HELPER=0): skill videos render on the CPU"; return 0; fi
  if [ -z "$PY" ] || ! command -v curl >/dev/null 2>&1; then
    say "GPU helper: needs Python 3.9+ and curl on this computer: skill videos render on the CPU"; return 0
  fi
  mkdir -p "$GPU_DIR" && chmod 700 "$GPU_DIR"
  if [ ! -s "$GPU_DIR/token" ]; then (umask 077; "$PY" -c 'import secrets; print(secrets.token_hex(24))' >"$GPU_DIR/token"); fi
  say "GPU helper: getting the skill's renderer ready on this computer (the first time downloads it: a few minutes)"
  local prep i
  prep="$("$PY" -m studio.gpuhost prepare --root "$GPU_DIR" --channels channels 2>>"$GPU_DIR/prepare.log" | tail -n 1 || true)"
  gpu_stop
  if ! printf '%s' "$prep" | grep -q '"hardware": true'; then
    say "GPU helper: not used ($(printf '%s' "$prep" | gpu_why)): skill videos render on the CPU"
    return 0
  fi
  GPU_BIND="$(gpu_bind)"
  nohup "$PY" -m studio.gpuhost serve --port "$GPU_PORT" --bind "$GPU_BIND" --root "$GPU_DIR" --token-file "$GPU_DIR/token" \
    >"$GPU_DIR/server.log" 2>&1 </dev/null &
  echo $! >"$GPU_DIR/server.pid"
  disown 2>/dev/null || true
  for i in $(seq 1 45); do
    if gpu_health | grep -q '"hardware": true'; then
      export GPU_RENDER_URL="http://host.docker.internal:$GPU_PORT" GPU_RENDER_TOKEN
      GPU_RENDER_TOKEN="$(cat "$GPU_DIR/token")"
      say "GPU helper: on, $GPU_BIND:$GPU_PORT (skill videos draw on this computer's graphics chip)"
      return 0
    fi
    gpu_pid >/dev/null || break
    sleep 2
  done
  say "GPU helper: did not start (see $GPU_DIR/server.log): skill videos render on the CPU"
  gpu_stop
}

gpu_reach_check() { # after up: can the agent workers reach the helper? If not, run them without it.
  [ -n "${GPU_RENDER_URL:-}" ] || return 0
  if docker compose exec -T worker-agent gpu-render check >/dev/null 2>&1; then return 0; fi
  say "GPU helper: the agent workers can't reach it at $GPU_BIND:$GPU_PORT (a firewall? WSL2 without localhost forwarding?): skill videos render on the CPU"
  export GPU_RENDER_URL="" GPU_RENDER_TOKEN=""
  gpu_stop
  docker compose up -d worker-agent 1>&2 || true
}

# ---------- channel create --skill: fetched here, where your files and git are ----------

SKILL_STAGE=""
cleanup_skill_stage() { [ -z "$SKILL_STAGE" ] || rm -rf "$SKILL_STAGE"; }

fetch_skill() { # fetch_skill SOURCE DEST: copy a folder, or git clone --depth 1 a URL (URL#subdir, .../tree/REF/dir)
  local src="$1" dest="$2" base ref="" p re='^(https://github\.com/[^/]+/[^/]+)/tree/([^/]+)(/.*)?$'
  case "$src" in
    http://*|https://*|git@*|ssh://*)
      command -v git >/dev/null 2>&1 || fail "git is not installed, so the skill URL cannot be cloned" \
        "install git, or download the skill and give its folder: --skill ./my-skill"
      base="${src%%#*}"
      # a GitHub Pages address (https://<owner>.github.io/<repo>/...): clone its repo (studio/skills.py resolve_pages)
      local pages='^https?://([A-Za-z0-9-]+)\.github\.io(/([A-Za-z0-9_.-]+))?'
      if [[ "$base" =~ $pages ]]; then
        local owner="${BASH_REMATCH[1]}" repo="${BASH_REMATCH[3]}"
        case "$repo" in ""|*.html|*.htm) repo="$owner.github.io" ;; esac
        base="https://github.com/$owner/$repo"
      fi
      if [[ "$base" =~ $re ]]; then base="${BASH_REMATCH[1]}"; ref="${BASH_REMATCH[2]}"; fi
      say "cloning $base${ref:+ ($ref)}"
      GIT_TERMINAL_PROMPT=0 git clone -q --depth 1 ${ref:+--branch "$ref"} "$base" "$dest" 1>&2 \
        || fail "git clone $base failed" "check the URL (a private repo needs git access on this computer)"
      ;;
    *)
      case "$src" in /*) p="$src" ;; *) p="$ORIG_PWD/$src" ;; esac
      if [ -f "$p" ] && [ "$(basename "$p")" = SKILL.md ]; then p="$(dirname "$p")"; fi
      [ -d "$p" ] || fail "skill folder not found: $src" \
        "give a folder with a SKILL.md in it, or a git URL (https://github.com/<owner>/<repo>)"
      mkdir -p "$dest"
      cp -R "$p/." "$dest/" || fail "could not copy $src"
      ;;
  esac
}

cmd_channel_create() { cmd_channel_with_skill create "$@"; }

cmd_channel_with_skill() { # channel create|look ... --skill SRC: fetch SRC here, then run it with --skill-from
  local verb="$1" src="" prev="" a
  shift
  for a in "$@"; do
    [ "$prev" = "--skill" ] && src="$a"
    case "$a" in --skill=*) src="${a#--skill=}" ;; esac
    prev="$a"
  done
  if [ -z "$src" ] || has_flag --skill-from "$@"; then
    run_plain channel "$verb" "$@" || return $?
    [ -z "$src" ] || agent_workers_follow
    return 0
  fi
  ensure_image
  SKILL_STAGE="$(mktemp -d "$PWD/.skill-fetch.XXXXXX")"
  trap cleanup_skill_stage EXIT
  fetch_skill "$src" "$SKILL_STAGE/src"
  run_plain channel "$verb" "$@" --skill-from "$(basename "$SKILL_STAGE")/src" || return $?
  agent_workers_follow
}

# A channel that now makes its videos with a skill renders on agent workers, which only up starts. When
# the stack already runs without them (the channel got its skill after up: the setup chat, the CLI,
# Claude), start them now, in the background like the dashboard's "Start the agent workers": a skill
# video would otherwise wait in the queue with nothing to take it. STUDIO_AGENT_FOLLOW=0: the caller
# starts them itself: the channel helper (studio/channelhost.py, so the dashboard shows "starting") and
# the setup chat (its own up at the end, so two ups never run at once).
agent_workers_follow() {
  [ "${STUDIO_AGENT_FOLLOW:-1}" = 0 ] && return 0
  stack_running && uses_skill && ! agent_running || return 0
  say "this channel's videos are made by a skill: starting the agent workers in the background" \
    "(the first time builds their image: a few minutes; progress in .agent-up.log)"
  INTERACTIVE=0 STUDIO_KEEP_CHANNEL_HOST=1 nohup ./studio.sh up </dev/null >.agent-up.log 2>&1 &
}

# ---------- Claude bridge (studio/claudehost.py): Claude Code with your own login ----------
# reel-studio never signs in to Claude and never stores a Claude token. With LLM_PROVIDER=claude-code
# and no CLAUDE_CODE_OAUTH_TOKEN in .env, up (or the first command that asks Claude) starts a small helper here (python3, stdlib only; the
# same address rules as the GPU helper; a token on every request) that runs `claude -p` with your own
# login for the stack's LLM jobs. STUDIO_CLAUDE_PORT (default 4032) moves it.
BRIDGE_DIR=".claude-bridge"
BRIDGE_PORT="${STUDIO_CLAUDE_PORT:-4032}"

bridge_wanted() { # codex: the bridge runs `codex exec` with your own codex login instead (LLM jobs only)
  [ -f .env ] || return 1
  grep -qE '^LLM_PROVIDER=["'"'"']?codex' .env && return 0
  grep -qE '^LLM_PROVIDER=["'"'"']?claude-code' .env && ! grep -qE '^CLAUDE_CODE_OAUTH_TOKEN=["'"'"']?[^"'"'"'[:space:]]' .env
}

bridge_cli() { # the CLI the bridge runs: codex or claude
  if grep -qE '^LLM_PROVIDER=["'"'"']?codex' .env 2>/dev/null; then echo codex; else echo claude; fi
}

bridge_pid() {
  local p
  p="$(cat "$BRIDGE_DIR/server.pid" 2>/dev/null || true)"
  [ -n "$p" ] && kill -0 "$p" 2>/dev/null && printf '%s' "$p"
}

claude_bridge_env() { # export CLAUDE_BRIDGE_URL/TOKEN for compose when the bridge runs
  if bridge_pid >/dev/null && [ -s "$BRIDGE_DIR/token" ]; then
    export CLAUDE_BRIDGE_URL="http://host.docker.internal:$BRIDGE_PORT"
    CLAUDE_BRIDGE_TOKEN="$(cat "$BRIDGE_DIR/token")"; export CLAUDE_BRIDGE_TOKEN
  fi
}

claude_bridge_stop() {
  local p
  p="$(bridge_pid || true)"
  [ -z "$p" ] || kill "$p" 2>/dev/null || true
  rm -f "$BRIDGE_DIR/server.pid"
}

claude_bridge_up() {
  bridge_wanted || { claude_bridge_stop; return 0; }
  if [ -z "$PY" ] || ! command -v "$(bridge_cli)" >/dev/null 2>&1; then
    say "$(bridge_cli): needs Python 3.9+ and $(bridge_cli) on this computer, or ./studio.sh auth key"; return 0
  fi
  mkdir -p "$BRIDGE_DIR" && chmod 700 "$BRIDGE_DIR"
  if [ ! -s "$BRIDGE_DIR/token" ]; then (umask 077; "$PY" -c 'import secrets; print(secrets.token_hex(24))' >"$BRIDGE_DIR/token"); fi
  claude_bridge_stop
  local bind i
  bind="$(gpu_bind)"
  nohup "$PY" -m studio.claudehost serve --port "$BRIDGE_PORT" --bind "$bind" --token-file "$BRIDGE_DIR/token" \
    >"$BRIDGE_DIR/server.log" 2>&1 </dev/null &
  echo $! >"$BRIDGE_DIR/server.pid"
  disown 2>/dev/null || true
  for i in $(seq 1 20); do
    if curl -fsS --max-time 3 -H "X-Bridge-Token: $(cat "$BRIDGE_DIR/token")" "http://$bind:$BRIDGE_PORT/health" >/dev/null 2>&1; then
      claude_bridge_env
      say "$(bridge_cli): using your own $(bridge_cli) login on this computer ($bind:$BRIDGE_PORT)"
      return 0
    fi
    sleep 0.5
  done
  say "Claude: the bridge did not start (see $BRIDGE_DIR/server.log)"
  claude_bridge_stop
}

claude_bridge_healthy() { # claude_bridge_healthy BIND: our bridge runs and takes our token
  bridge_pid >/dev/null && [ -s "$BRIDGE_DIR/token" ] &&
    curl -fsS --max-time 3 -H "X-Bridge-Token: $(cat "$BRIDGE_DIR/token")" "http://$1:$BRIDGE_PORT/health" >/dev/null 2>&1
}

# For commands that ask Claude before (or without) up, like the setup chat's. Unlike claude_bridge_up
# it never restarts a working bridge: that would cut off the jobs it is running.
claude_bridge_ensure() {
  bridge_wanted || return 0
  local bind i
  bind="$(gpu_bind)"
  if claude_bridge_healthy "$bind"; then claude_bridge_env; return 0; fi
  mkdir -p "$BRIDGE_DIR" && chmod 700 "$BRIDGE_DIR"
  for i in $(seq 1 40); do   # one start at a time; a lock left by a killed run is ignored after 20 s
    mkdir "$BRIDGE_DIR/lock" 2>/dev/null && break
    sleep 0.5
  done
  if claude_bridge_healthy "$bind"; then claude_bridge_env; else claude_bridge_up; fi
  rmdir "$BRIDGE_DIR/lock" 2>/dev/null || true
}

# ---------- channel helper (studio/channelhost.py): the dashboard's channel changes, made here ----------
# The stack mounts channels/ read-only, so the dashboard can't write channel.yaml or copy a skill. up
# starts a small helper here (python3, stdlib only; the same address rules as the GPU helper; a token
# on every request) that runs a few whitelisted ./studio.sh commands for the dashboard: channel look,
# slots, posting, skills list. STUDIO_CHANNEL_HOST=0 turns it off; STUDIO_CHANNEL_PORT (default 4033) moves it.
CHOST_DIR=".channel-host"
CHOST_PORT="${STUDIO_CHANNEL_PORT:-4033}"

chost_pid() {
  local p
  p="$(cat "$CHOST_DIR/server.pid" 2>/dev/null || true)"
  [ -n "$p" ] && kill -0 "$p" 2>/dev/null && printf '%s' "$p"
}

channel_host_env() { # export CHANNEL_HOST_URL/TOKEN for compose when the helper runs
  if chost_pid >/dev/null && [ -s "$CHOST_DIR/token" ]; then
    export CHANNEL_HOST_URL="http://host.docker.internal:$CHOST_PORT"
    CHANNEL_HOST_TOKEN="$(cat "$CHOST_DIR/token")"; export CHANNEL_HOST_TOKEN
  fi
}

compose_env() { claude_bridge_env; channel_host_env; }

channel_host_stop() {
  local p
  p="$(chost_pid || true)"
  [ -z "$p" ] || kill "$p" 2>/dev/null || true
  rm -f "$CHOST_DIR/server.pid"
}

channel_host_up() {
  if [ "${STUDIO_CHANNEL_HOST:-1}" = 0 ]; then channel_host_stop; return 0; fi
  # the helper itself runs `up` for the dashboard: keep it (and its token) as it is
  if [ "${STUDIO_KEEP_CHANNEL_HOST:-0}" = 1 ] && chost_pid >/dev/null; then channel_host_env; return 0; fi
  if [ -z "$PY" ] || ! command -v curl >/dev/null 2>&1; then
    say "channel helper: needs Python 3.9+ and curl on this computer: the dashboard can't change channel settings"; return 0
  fi
  mkdir -p "$CHOST_DIR" && chmod 700 "$CHOST_DIR"
  if [ ! -s "$CHOST_DIR/token" ]; then (umask 077; "$PY" -c 'import secrets; print(secrets.token_hex(24))' >"$CHOST_DIR/token"); fi
  channel_host_stop
  local bind i
  bind="$(gpu_bind)"
  nohup "$PY" -m studio.channelhost serve --port "$CHOST_PORT" --bind "$bind" --token-file "$CHOST_DIR/token" --repo "$PWD" \
    >"$CHOST_DIR/server.log" 2>&1 </dev/null &
  echo $! >"$CHOST_DIR/server.pid"
  disown 2>/dev/null || true
  for i in $(seq 1 20); do
    if curl -fsS --max-time 3 -H "X-Channel-Token: $(cat "$CHOST_DIR/token")" "http://$bind:$CHOST_PORT/health" >/dev/null 2>&1; then
      channel_host_env
      say "channel helper: on ($bind:$CHOST_PORT): the dashboard can change looks, posting times and skills"
      return 0
    fi
    sleep 0.5
  done
  say "channel helper: did not start (see $CHOST_DIR/server.log): the dashboard can't change channel settings"
  channel_host_stop
}

host_python() { # commands that need this computer: $PY -m studio.hostcli
  [ -n "$PY" ] || fail "Python 3.9 or newer is needed on this computer for '$1'" "install one (./setup.sh offers to), or set STUDIO_PYTHON"
  local repo="$PWD"
  (cd "$ORIG_PWD" && PYTHONPATH="$repo${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m studio.hostcli "$@")
}

# ---------- host verbs ----------

host_detect() {
  local present=false running=false compose="" mem="" cpus="" claude=false codex=false envf=false image=false stack=false gb=null
  if command -v docker >/dev/null 2>&1; then
    present=true
    if docker info >/dev/null 2>&1; then
      running=true
      mem="$(docker info --format '{{.MemTotal}}' 2>/dev/null || true)"
      cpus="$(docker info --format '{{.NCPU}}' 2>/dev/null || true)"
      if docker image inspect "$IMAGE" >/dev/null 2>&1; then image=true; fi
      if stack_running; then stack=true; fi
    fi
    compose="$(docker compose version --short 2>/dev/null || true)"
  fi
  if [ -z "$mem" ]; then
    if [ -r /proc/meminfo ]; then mem="$(awk '/^MemTotal:/ {print $2 * 1024}' /proc/meminfo)"
    else mem="$(sysctl -n hw.memsize 2>/dev/null || true)"; fi
  fi
  [ -n "$cpus" ] || cpus="$(getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || true)"
  [ -z "$mem" ] || gb="$(awk -v m="$mem" 'BEGIN {printf "%.1f", m / 1073741824}')"
  [ -n "$cpus" ] || cpus=null
  if command -v claude >/dev/null 2>&1; then claude=true; fi
  if command -v codex >/dev/null 2>&1; then codex=true; fi
  if [ -f .env ]; then envf=true; fi
  local os state hint=""
  os="$(studio_os)"; state="$(studio_docker_state)"
  [ "$state" = ok ] || hint="$(studio_docker_hint "$state")"
  if [ "$JSON" = 1 ]; then
    printf '{"ok": true, "platform": "%s", "docker_state": "%s", "docker_hint": %s, "docker": %s, "docker_running": %s, "compose_version": %s, "ram_gb": %s, "cpus": %s, "claude_on_path": %s, "codex_on_path": %s, "env_file": %s, "image": %s, "image_built": %s, "stack_running": %s}\n' \
      "$os" "$state" "$(json_str "$hint")" "$present" "$running" "$(json_str "$compose")" "$gb" "$cpus" "$claude" "$codex" "$envf" "$(json_str "$IMAGE")" "$image" "$stack"
  else
    echo "docker:          $present (running: $running)${hint:+, $hint}"
    echo "compose:         ${compose:-missing}"
    echo "memory:          $gb GB, cpus: $cpus (Docker's share when it runs)"
    echo "claude on PATH:  $claude (make a token with: claude setup-token)"
    echo ".env:            $envf"
    echo "image built:     $image ($IMAGE)"
    echo "stack running:   $stack"
  fi
}

# the dashboard's address: its public one when `tunnel dashboard` set it up (with its own login),
# else this machine's (DASHBOARD_PORT in .env, default 4020)
dashboard_port() { sed -n 's/^DASHBOARD_PORT=[[:space:]]*//p' .env 2>/dev/null | tr -d '"\r ' | tail -n 1 | grep . || echo 4020; }

dashboard_url() {
  local pub
  pub="$(sed -n 's/^DASHBOARD_PUBLIC_URL=[[:space:]]*//p' .env 2>/dev/null | tr -d '"\r ' | tail -n 1)"
  case "$pub" in https://*) printf '%s' "$pub"; return ;; esac
  printf 'http://localhost:%s' "$(dashboard_port)"
}

# the anonymous install id (docs/telemetry.md) for stacks set up before telemetry existed
ensure_install_id() {
  grep -q '^STUDIO_INSTALL_ID=[0-9a-f]\{32\}' .env 2>/dev/null && return 0
  local id
  # no .studio-id (telemetry off) is fine: a new id is made below. Without `|| true`, set -e ends up here, silently.
  id="$( { cat .studio-id 2>/dev/null || true; } | tr -dc '0-9a-f' | head -c 32)"
  [ "${#id}" = 32 ] || id="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
  [ -z "$(tail -c 1 .env)" ] || echo >> .env      # don't glue it onto a last line with no newline
  printf 'STUDIO_INSTALL_ID=%s\n' "$id" >> .env
}

# first run: the setup chat (./setup.sh) comes before the stack, so a new install always gets
# onboarded. Done = a .setup-done marker, or a channel other than the shipped demo already exists.
onboarded_before() {
  [ -f .setup-done ] && return 0
  local f
  for f in channels/*/channel.yaml; do
    [ -f "$f" ] && [ "$f" != channels/demo/channel.yaml ] && return 0
  done
  return 1
}

# The account the setup chat made (email + scrypt hash only, .studio-account): saved in the database as
# soon as the stack is up, not after doctor, so the dashboard never offers to make another one meanwhile.
import_held_account() {
  [ -f .studio-account ] || return 0
  local i
  for i in 1 2 3; do
    if docker compose run --rm -T orchestrator users import --json < .studio-account >/dev/null 2>&1; then
      rm -f .studio-account; say "your account is ready: sign in with it on your studio's address"; return 0
    fi
    [ "$i" = 3 ] || sleep 3
  done
  say "warning: could not save your account yet; ./studio.sh up tries again"
  return 1
}

host_up() {
  # checked before need_env, so a new install is sent to setup instead of "run init first"
  if ! has_flag --onboarded "$@" && ! onboarded_before; then
    fail "first run: set up your first channel with ./setup.sh (it opens the setup chat)" \
      "to start without it on purpose: ./studio.sh up --onboarded"
  fi
  need_env
  ensure_install_id
  docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is missing (the 'docker compose' command)"
  # during setup a working bridge stays: restarting it would cut off the chat's question in flight
  if has_flag --onboarded "$@" && bridge_wanted; then claude_bridge_ensure; else claude_bridge_up; fi
  # --rest (setup's last step): the helper runs the full up below, so it outlives setup; without it, here
  if has_flag --rest "$@" && ! has_flag --fast "$@" && up_in_background; then
    if [ "$JSON" = 1 ]; then echo '{"ok": true, "background": true}'; else echo "the rest is starting in the background (log: $CHOST_DIR/up.log)"; fi
    return 0
  fi
  local fast=0
  # --fast keeps a running helper: it may be in the middle of the full up that setup's early start asked for
  if has_flag --fast "$@"; then fast=1; STUDIO_KEEP_CHANNEL_HOST=1; fi
  channel_host_up
  if uses_skill; then
    say "a channel makes its videos with a skill: starting agent workers too (compose.agent.yaml)"
    with_agent_compose     # also for --fast: the dashboard's config stays the same, so the full up keeps it running
    if [ "$fast" = 0 ]; then ensure_agent_image; gpu_helper_up; fi
  else
    gpu_stop
  fi
  local build=--build
  image_pull && build=--no-build     # the ready-made image of this code: nothing to build
  if fresh_image; then build=--no-build; fi
  if [ "$fast" = 1 ]; then
    up_dashboard_only "$build" || return $?
    if has_flag --rest "$@"; then up_in_background || say "the voice and the workers: start them with ./studio.sh up"; fi
    if [ "$JSON" = 1 ]; then echo '{"ok": true, "checks": [], "fast": true}'; else echo "Dashboard: $(dashboard_url)"; fi
    return 0
  fi
  say "starting the stack (the first time builds the image and downloads the voice model: a few minutes)"
  docker compose up -d "$build" 1>&2 || fail "docker compose up failed" "see the output above"
  import_held_account || true
  if uses_skill; then gpu_reach_check; fi
  say "waiting for doctor (up to 5 minutes)..."
  local tmp i rc=1 flag=""
  tmp="$(mktemp)"
  [ "$JSON" = 0 ] || flag="--json"
  for i in $(seq 1 60); do
    if docker compose run --rm -T orchestrator doctor ${flag:+"$flag"} >"$tmp" 2>/dev/null; then rc=0; break; fi
    [ "$i" = 60 ] || sleep 5
  done
  if [ "$JSON" = 1 ]; then tail -n 1 "$tmp"
  else grep -E '^(OK|FAIL|WARN|      fix)' "$tmp" | sed 's/^/  /' || cat "$tmp"; fi
  rm -f "$tmp"
  if [ "$JSON" = 0 ] && [ "$rc" = 0 ]; then echo "reel-studio is running: ./studio.sh status"; echo "Dashboard: $(dashboard_url)"; fi
  if [ "$rc" = 0 ] && has_flag --onboarded "$@"; then touch .setup-done; fi   # setup ran: later plain ups are allowed
  import_held_account || true                         # once more, if the first try came too early
  return "$rc"
}

# --fast (setup): only the database and the dashboard, so a new user gets to the dashboard without waiting
# for the voice model, the workers and the agent image; `up --rest` starts those afterwards
up_dashboard_only() {
  local svcs="dashboard" i
  # bundled database (not `| grep -q`: it stops reading early, and pipefail counts that as a failure)
  case " $(docker compose config --services 2>/dev/null | tr '\n' ' ') " in *" postgres "*) svcs="postgres dashboard" ;; esac
  say "starting the dashboard first (the voice and the workers follow)"
  # shellcheck disable=SC2086
  docker compose up -d "$1" $svcs 1>&2 || fail "docker compose up failed" "see the output above"
  docker image inspect -f '{{.Id}}' "$IMAGE" >"$CHOST_DIR/fast-image" 2>/dev/null || true   # for `up --rest`
  import_held_account || true
  for i in $(seq 1 60); do
    if curl -fsS -o /dev/null --max-time 3 "http://localhost:$(dashboard_port)/" 2>/dev/null; then
      return 0
    fi
    [ "$i" = 60 ] || sleep 2
  done
  fail "the dashboard did not answer in 2 minutes" "docker compose logs dashboard"
}

up_in_background() { # ask the channel helper to run `./studio.sh up` (POST /v1/up); false when it can't
  chost_pid >/dev/null && [ -s "$CHOST_DIR/token" ] || return 1
  curl -fsS --max-time 10 -X POST -H "X-Channel-Token: $(cat "$CHOST_DIR/token")" \
    "http://$(gpu_bind):$CHOST_PORT/v1/up" >/dev/null 2>&1
}

host_down() {
  need_env
  if uses_skill || agent_running; then with_agent_compose; fi
  docker compose down 1>&2
  gpu_stop
  claude_bridge_stop
  [ "${STUDIO_KEEP_CHANNEL_HOST:-0}" = 1 ] || channel_host_stop
  if [ "$JSON" = 1 ]; then echo '{"ok": true}'; else echo "stopped (volumes kept)"; fi
}

# ---------- composite verbs: one JSON object per call ----------

cmd_init() {
  local start=1 out="" rc=0 ready up=""
  if has_flag --no-start "$@"; then start=0; fi
  if [ "$start" = 0 ] || [ "$JSON" = 0 ]; then
    run_plain init "$@" || return $?
    [ "$start" = 1 ] || return 0
  else
    out="$(INTERACTIVE=0 run_plain init "$@" | tr -d '\r' | grep '^{' | tail -n 1)" || { rc=$?; printf '%s\n' "$out"; return "$rc"; }
  fi
  ready="$(INTERACTIVE=0 run_plain auth status --json | tr -d '\r')" || true
  case "$ready" in
    *'"ready": true'*) ;;
    *) [ "$JSON" = 0 ] || printf '%s\n' "$out"
       say "not starting yet: add the missing secret(s) above, then run ./studio.sh up"
       return 0 ;;
  esac
  if [ "$JSON" = 0 ]; then host_up; return $?; fi
  up="$(host_up)" || rc=$?
  printf '{"ok": %s, "init": %s, "up": %s}\n' "$([ "$rc" = 0 ] && echo true || echo false)" "$out" "${up:-null}"
  return "$rc"
}

cmd_auth() {
  run_plain auth "$@" || return $?
  case "${1:-}" in status|check) return 0 ;; esac
  [ "${STUDIO_NO_APPLY:-0}" = 1 ] && return 0   # the channel helper applies later (dashboard Telegram setup)
  if stack_running; then
    say "applying the new settings to the running stack (docker compose up -d)"
    compose_env; if uses_skill || agent_running; then with_agent_compose; fi
    docker compose up -d 1>&2 || say "warning: docker compose up -d failed; run it yourself"
  fi
}

cmd_notify() { # linking or unlinking Telegram changes .env: the running stack picks it up
  run_plain notify "$@" || return $?
  case "${1:-}:${2:-}:${3:-}" in telegram:link:--wait|telegram:unlink:*) ;; *) return 0 ;; esac
  [ "${STUDIO_NO_APPLY:-0}" = 1 ] && return 0   # the channel helper applies later (dashboard Telegram setup)
  if stack_running; then
    say "applying the new settings to the running stack (docker compose up -d)"
    compose_env; if uses_skill || agent_running; then with_agent_compose; fi
    docker compose up -d 1>&2 || say "warning: docker compose up -d failed; run it yourself"
  fi
}

host_tunnel() { # tunnel auto/start/stop run on this computer; a new address goes to the running stack
  host_python "$@" || return $?
  if { [ "${2:-}" = auto ] || [ "${2:-}" = dashboard ]; } && stack_running; then
    say "applying the new address to the running stack (docker compose up -d)"
    compose_env; if uses_skill || agent_running; then with_agent_compose; fi
    docker compose up -d 1>&2 || say "warning: docker compose up -d failed; run it yourself"
  fi
}

cmd_tunnel() { # a new sign-in address goes into .env: the running stack picks it up
  run_plain tunnel "$@" || return $?
  case "${1:-}" in set|clear) ;; *) return 0 ;; esac
  if stack_running; then
    say "applying the new address to the running stack (docker compose up -d)"
    compose_env; if uses_skill || agent_running; then with_agent_compose; fi
    docker compose up -d 1>&2 || say "warning: docker compose up -d failed; run it yourself"
  fi
}

cmd_preview() { # preview in the stack, then export final.mp4 to previews/ as your user
  local out="" rc=0 id file exp="" erc=0
  out="$(CAPTURE=1 run_stack preview "$@" | tr -d '\r')" || rc=$?
  id="$(printf '%s\n' "$out" | sed -n -e 's/.*"story_id": \([0-9][0-9]*\).*/\1/p' -e 's/^story \([0-9][0-9]*\): .*/\1/p' | head -n 1)"
  if [ "$rc" != 0 ] || [ -z "$id" ]; then
    printf '%s\n' "$out"
    [ "$rc" != 0 ] || rc=1
    return "$rc"
  fi
  exp="$(CAPTURE=1 run_stack_write export "$id" --out /out --json | tr -d '\r' | grep '^{' | tail -n 1)" || erc=$?
  file="$(printf '%s\n' "$exp" | grep -o '"/out/[^"]*\.mp4"' | head -n 1 | tr -d '"' | sed 's#^/out/#previews/#')"
  if [ "$JSON" = 1 ]; then
    printf '{"ok": %s, "preview": %s, "export": %s, "file": %s}\n' "$([ "$erc" = 0 ] && echo true || echo false)" \
      "$(printf '%s\n' "$out" | grep '^{' | tail -n 1)" "${exp:-null}" "$(json_str "$file")"
  else
    printf '%s\n' "$out"
    if [ "$erc" = 0 ]; then echo "file: $file"; else printf '%s\n' "$exp" >&2; fi
  fi
  return "$erc"
}

cmd_video_add() { # video add SLUG --file PATH ...: the file's folder is mounted read-only at /in
  local args=() prev="" a file="" dir
  for a in "$@"; do
    if [ "$prev" = "--file" ]; then file="$a"; args+=("/in/$(basename "$a")"); prev=""; continue; fi
    case "$a" in --file=*) file="${a#--file=}"; args+=("--file=/in/$(basename "$file")"); prev=""; continue ;; esac
    args+=("$a"); prev="$a"
  done
  [ -n "$file" ] || { run_stack video add "$@"; return; }
  [ -f "$file" ] || fail "no file at $file" "give the path of the video on this computer"
  dir="$(cd "$(dirname "$file")" && pwd)"
  need_env; compose_env
  local t; t="$(compose_tty)"
  docker compose run --rm ${t:+"$t"} -v "$dir:/in:ro" orchestrator video add "${args[@]}"
}

# ---------- dispatch ----------

[ $# -gt 0 ] || set -- help
if [ "$1" = apply ]; then   # internal: hand changed .env values to the running stack (channel helper)
  if stack_running; then compose_env; docker compose up -d 1>&2; fi; exit $?
fi
if has_flag --help "$@" || has_flag -h "$@"; then run_plain "$@"; exit $?; fi   # usage needs no stack
if [ "${1:-}" = auth ] && [ "${2:-}" = claude ] && has_flag --create "$@"; then
  # the Claude token is made on this computer: its browser and the user's own `claude setup-token`
  host_python auth claude --env-file "$PWD/.env" "${@:3}" || exit $?
  if stack_running; then
    say "applying the new settings to the running stack (docker compose up -d)"
    compose_env; if uses_skill || agent_running; then with_agent_compose; fi
    docker compose up -d 1>&2 || say "warning: docker compose up -d failed; run it yourself"
  fi
  exit 0
fi
case "$(transport_of "$1" "${2:-}")" in
  host)
    case "$1" in
      detect) host_detect ;;
      up) host_up "$@" ;;
      down) host_down ;;
      tunnel) host_tunnel "$@" ;;
      *) host_python "$@" ;;
    esac ;;
  plain)
    case "$1" in
      init) shift; cmd_init "$@" ;;
      auth) shift; cmd_auth "$@" ;;
      notify) shift; cmd_notify "$@" ;;
      tunnel) shift; cmd_tunnel "$@" ;;
      channel) case "${2:-}" in create|look) a="$2"; shift 2; cmd_channel_with_skill "$a" "$@" ;; *) run_plain "$@" ;; esac ;;
      *) run_plain "$@" ;;
    esac ;;
  stack-write)
    case "$1:${2:-}" in
      export:*) shift; cmd_export "$@" ;;
      voices:sample|voices:design) run_out previews/voices "$@" ;;  # MP3s land in previews/voices
      *) run_stack_write "$@" ;;
    esac ;;
  *)
    if [ "$1" = preview ]; then shift; cmd_preview "$@"
    elif [ "$1:${2:-}" = video:add ]; then shift 2; cmd_video_add "$@"
    else run_stack "$@"; fi ;;
esac
