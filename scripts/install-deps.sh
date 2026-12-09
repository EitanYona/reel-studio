#!/usr/bin/env bash
# shellcheck shell=bash
# What reel-studio needs on this computer, installed when it is missing: Docker (engine and Compose v2,
# started) and Claude Code. No yes/no question. Only the vendors' own installers are used:
#   Linux   Docker   https://get.docker.com        (Compose alone: Docker's release on github.com/docker/compose)
#   macOS   Docker   Docker Desktop's .dmg from desktop.docker.com
#   both    Claude   https://claude.ai/install.sh
#
#   bash scripts/install-deps.sh [docker] [claude] [--json]     (default: both)
#     progress goes to stderr; --json adds one result object on stdout.
#     exit 0 ready, 1 Docker is not ready, 3 only Claude Code failed,
#          4 Docker is ready for a new session only (the user was just added to the docker group)
#   . scripts/install-deps.sh      the same as functions (setup.sh, studio.sh)
#
# STUDIO_SKIP_INSTALL=1 checks only: nothing is installed or started.
# STUDIO_DOCKER_WAIT    seconds to wait for Docker Desktop to come up (default 600).
# Without a terminal (STUDIO_NO_TTY=1, or no tty) sudo never prompts: the step fails with the command.

STUDIO_DOCKER_URL="https://get.docker.com"
STUDIO_CLAUDE_URL="https://claude.ai/install.sh"
STUDIO_APPS_DIR="${STUDIO_APPS_DIR:-/Applications}"
STUDIO_WIN_DOCKER="${STUDIO_WIN_DOCKER:-/mnt/c/Program Files/Docker/Docker}"
STUDIO_DEPS_ERROR=""; STUDIO_DEPS_HINT=""

_deps_say() { printf '%s\n' "$*" >&2; }
_deps_fail() { # _deps_fail "what went wrong" "what to do by hand"
  STUDIO_DEPS_ERROR="$1"; STUDIO_DEPS_HINT="$2"
  _deps_say "error: $1"; [ -z "$2" ] || _deps_say "  $2"
  return 1
}

studio_os() { # mac | linux | wsl | other
  case "$(uname -s 2>/dev/null)" in
    Darwin) echo mac ;;
    Linux) if grep -qi microsoft "${STUDIO_PROC_VERSION:-/proc/version}" 2>/dev/null; then echo wsl; else echo linux; fi ;;
    *) echo other ;;
  esac
}

# Claude Code's installer puts `claude` in ~/.local/bin, and Docker Desktop's `docker` may only be in
# ~/.docker/bin or inside the app: a shell that was open before the install has none of them on PATH.
studio_paths() {
  local d
  case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) [ ! -d "$HOME/.local/bin" ] || PATH="$HOME/.local/bin:$PATH" ;; esac
  if ! command -v docker >/dev/null 2>&1; then    # appended: never shadows a docker already on PATH
    for d in "$HOME/.docker/bin" "$STUDIO_APPS_DIR/Docker.app/Contents/Resources/bin"; do
      [ ! -x "$d/docker" ] || PATH="$PATH:$d"
    done
  fi
  export PATH
}

studio_docker_state() { # ok | missing | no_compose | stopped | no_permission | wsl_off
  local out
  if ! command -v docker >/dev/null 2>&1; then
    if [ "$(studio_os)" = wsl ] && [ -d "$STUDIO_WIN_DOCKER" ]; then echo wsl_off
    elif [ "$(studio_os)" = mac ] && [ -d "$STUDIO_APPS_DIR/Docker.app" ]; then echo stopped
    else echo missing; fi
    return 0
  fi
  if out="$(docker info 2>&1)"; then
    if docker compose version >/dev/null 2>&1; then echo ok; else echo no_compose; fi
    return 0
  fi
  case "$out" in
    *"permission denied"*) echo no_permission ;;
    *"WSL 2 distro"*|*"WSL integration"*) echo wsl_off ;;
    *) echo stopped ;;
  esac
}

studio_docker_error() { # studio_docker_error STATE: one line saying what is wrong
  case "$1" in
    missing) echo "Docker is not installed" ;;
    no_compose) echo "Docker Compose v2 is missing (the 'docker compose' command)" ;;
    stopped) echo "Docker is installed but not running" ;;
    no_permission) echo "Docker is running, but your user may not use it yet" ;;
    wsl_off) echo "Docker Desktop is on Windows but not connected to this Linux (WSL)" ;;
  esac
}

studio_docker_hint() { # studio_docker_hint STATE: what to do by hand, for this platform
  local os; os="$(studio_os)"
  case "$1:$os" in
    missing:mac) echo "install Docker Desktop: https://docs.docker.com/desktop/setup/install/mac-install/" ;;
    missing:linux|missing:wsl) echo "run: curl -fsSL $STUDIO_DOCKER_URL | sudo sh" ;;
    missing:*) echo "install Docker: https://docs.docker.com/get-docker/" ;;
    no_compose:mac) echo "update Docker Desktop, or see https://docs.docker.com/compose/install/" ;;
    no_compose:*) echo "see https://docs.docker.com/compose/install/linux/" ;;
    stopped:mac) echo "open Docker Desktop, accept its terms if it asks, and wait until it says it is running" ;;
    stopped:wsl) echo "run: sudo service docker start   (or start Docker Desktop on Windows)" ;;
    stopped:*) echo "run: sudo systemctl start docker" ;;
    no_permission:*) echo "run: sudo usermod -aG docker \$USER   then log out and log in" ;;
    wsl_off:*) echo "Docker Desktop > Settings > Resources > WSL integration: turn it on for this distro" ;;
  esac
}

_deps_tty() { [ -z "${STUDIO_NO_TTY:-}" ] && [ -t 0 ]; }

_deps_root() { # run a command as root: directly, or with sudo (which asks only in a terminal)
  if [ "$(id -u)" = 0 ]; then "$@"
  elif ! command -v sudo >/dev/null 2>&1; then _deps_say "this step needs root and there is no sudo"; return 1
  elif _deps_tty || sudo -n true >/dev/null 2>&1; then sudo "$@"
  else _deps_say "this step needs your password, and there is no terminal to ask in: run ./setup.sh in one"; return 1
  fi
}

_deps_curl() { # make sure curl is there (a minimal Linux may not have it)
  command -v curl >/dev/null 2>&1 && return 0
  _deps_say "Installing curl"
  if command -v apt-get >/dev/null 2>&1; then
    _deps_root apt-get update -qq >&2 && _deps_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl ca-certificates >&2
  elif command -v dnf >/dev/null 2>&1; then _deps_root dnf install -y -q curl >&2
  elif command -v yum >/dev/null 2>&1; then _deps_root yum install -y -q curl >&2
  else return 1; fi
  command -v curl >/dev/null 2>&1
}

_deps_docker_linux() {
  local tmp rc=0
  _deps_say "Installing Docker with Docker's installer ($STUDIO_DOCKER_URL). A few minutes."
  _deps_curl || return 1
  tmp="$(mktemp -d)" || return 1
  curl -fsSL "$STUDIO_DOCKER_URL" -o "$tmp/get-docker.sh" && _deps_root sh "$tmp/get-docker.sh" >&2 || rc=1
  rm -rf "$tmp"
  return "$rc"
}

_deps_compose_linux() {
  local tmp rc=0 dir=/usr/local/lib/docker/cli-plugins
  _deps_say "Installing Docker Compose v2 from Docker's releases (github.com/docker/compose)"
  _deps_curl || return 1
  tmp="$(mktemp -d)" || return 1
  curl -fsSL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-$(uname -m)" \
    -o "$tmp/docker-compose" \
    && _deps_root mkdir -p "$dir" && _deps_root install -m 755 "$tmp/docker-compose" "$dir/docker-compose" || rc=1
  rm -rf "$tmp"
  return "$rc"
}

_deps_docker_mac() { # Docker Desktop, the way its docs say: open the .dmg, copy the app to Applications
  local tmp arch=amd64 rc=0
  if [ "$(uname -m)" = arm64 ] || [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ]; then arch=arm64; fi
  _deps_say "Downloading Docker Desktop from desktop.docker.com (about 600 MB, a few minutes)"
  tmp="$(mktemp -d)" || return 1
  if curl -fsSL "https://desktop.docker.com/mac/main/$arch/Docker.dmg" -o "$tmp/Docker.dmg" \
     && hdiutil attach -nobrowse -quiet -mountpoint "$tmp/mnt" "$tmp/Docker.dmg" >&2; then
    _deps_say "Copying Docker to your Applications folder"
    if [ -w "$STUDIO_APPS_DIR" ]; then cp -R "$tmp/mnt/Docker.app" "$STUDIO_APPS_DIR/" || rc=1
    else _deps_root cp -R "$tmp/mnt/Docker.app" "$STUDIO_APPS_DIR/" || rc=1; fi
    hdiutil detach -quiet "$tmp/mnt" >&2 || true
  else
    rc=1
  fi
  rm -rf "$tmp"
  return "$rc"
}

_deps_mac_app() { # the Docker engine app this Mac has, if any
  local a
  for a in Docker OrbStack "Rancher Desktop"; do
    [ ! -d "$STUDIO_APPS_DIR/$a.app" ] || { echo "$a"; return 0; }
  done
  return 1
}

_deps_wait_docker() { # _deps_wait_docker SECONDS: until the engine answers
  local limit="$1" t=0 s
  while :; do
    studio_paths; s="$(studio_docker_state)"
    case "$s" in ok|no_compose|no_permission) return 0 ;; esac
    [ "$t" -lt "$limit" ] || return 1
    sleep 3; t=$((t + 3))
    [ $((t % 30)) != 0 ] || _deps_say "  still waiting for Docker ($t s)"
  done
}

_deps_start_docker() {
  local app=""
  _deps_say "Starting Docker"
  case "$(studio_os)" in
    mac)
      if app="$(_deps_mac_app)"; then open -a "$app" >&2 || return 1
      elif command -v colima >/dev/null 2>&1; then colima start >&2 || return 1
      else return 1; fi
      if [ "$app" = Docker ]; then
        _deps_say ">>> One step is yours: in the Docker window, accept Docker's terms (and give your Mac"
        _deps_say ">>> password if it asks). Signing in to Docker is optional. Setup goes on by itself."
      fi
      _deps_wait_docker "${STUDIO_DOCKER_WAIT:-600}" ;;
    *)
      if command -v systemctl >/dev/null 2>&1 && systemctl --user cat docker-desktop >/dev/null 2>&1; then
        systemctl --user start docker-desktop >&2 || return 1
      elif command -v systemctl >/dev/null 2>&1 && [ -d "${STUDIO_SYSTEMD_DIR:-/run/systemd/system}" ]; then
        _deps_root systemctl enable --now docker >&2 || return 1
      elif command -v service >/dev/null 2>&1; then
        _deps_root service docker start >&2 || return 1
      else return 1; fi
      _deps_wait_docker 60 ;;
  esac
}

studio_ensure_docker() { # 0 ready, 1 not ready (STUDIO_DEPS_ERROR/HINT), 4 ready after a new session
  local os s user
  STUDIO_DEPS_ERROR=""; STUDIO_DEPS_HINT=""
  studio_paths
  os="$(studio_os)"; s="$(studio_docker_state)"
  [ "$s" != ok ] || return 0
  if [ -n "${STUDIO_SKIP_INSTALL:-}" ] || [ "$os" = other ] || [ "$s" = wsl_off ]; then
    _deps_fail "$(studio_docker_error "$s")" "$(studio_docker_hint "$s")"; return 1
  fi
  # a Mac with only the `docker` command (no engine behind it) needs Docker Desktop too
  if [ "$s" = stopped ] && [ "$os" = mac ] && [ -z "${DOCKER_HOST:-}" ] && ! _deps_mac_app >/dev/null \
     && ! command -v colima >/dev/null 2>&1; then
    s=missing
  fi
  if [ "$s" = missing ]; then
    if [ "$os" = mac ]; then _deps_docker_mac || { _deps_fail "Docker didn't install" "$(studio_docker_hint missing)"; return 1; }
    else _deps_docker_linux || { _deps_fail "Docker didn't install" "$(studio_docker_hint missing)"; return 1; }; fi
    studio_paths; hash -r
    s="$(studio_docker_state)"      # not running yet (a Mac, Fedora): started below
  fi
  if [ "$s" = stopped ]; then _deps_start_docker || true; s="$(studio_docker_state)"; fi
  if [ "$s" = no_compose ] && [ "$os" != mac ]; then
    _deps_compose_linux || true; s="$(studio_docker_state)"
  fi
  if [ "$s" = no_permission ]; then
    user="$(id -un)"
    _deps_say "Adding $user to the docker group, so you can use Docker without sudo"
    if _deps_root usermod -aG docker "$user" >&2; then
      STUDIO_DEPS_ERROR="Docker is installed; your user was just added to the docker group"
      STUDIO_DEPS_HINT="stop setup (Ctrl-C), log out and log in, then run ./setup.sh"
      return 4
    fi
  fi
  [ "$s" != ok ] || { _deps_say "Docker is ready"; return 0; }
  _deps_fail "$(studio_docker_error "$s")" "$(studio_docker_hint "$s")"
}

studio_ensure_claude() {
  local tmp rc=0 hint="run: curl -fsSL $STUDIO_CLAUDE_URL | bash"
  STUDIO_DEPS_ERROR=""; STUDIO_DEPS_HINT=""
  studio_paths
  command -v claude >/dev/null 2>&1 && return 0
  [ -z "${STUDIO_SKIP_INSTALL:-}" ] || { _deps_fail "Claude Code is not installed" "$hint"; return 1; }
  _deps_say "Installing Claude Code with Anthropic's installer (claude.ai). About a minute."
  _deps_curl || { _deps_fail "curl is missing" "install curl, then $hint"; return 1; }
  tmp="$(mktemp -d)" || return 1
  local log="${STUDIO_LOG_DIR:-.setup-logs}/install-claude.log"   # the installer's own words, for ./studio.sh report
  mkdir -p "$(dirname "$log")"
  if curl -fsSL "$STUDIO_CLAUDE_URL" -o "$tmp/install.sh" 2>"$log"; then
    bash "$tmp/install.sh" </dev/null 2>&1 | tee "$log" >&2
    [ "${PIPESTATUS[0]}" = 0 ] || rc=1
  else rc=1; cat "$log" >&2; fi
  rm -rf "$tmp"
  studio_paths; hash -r
  if [ "$rc" != 0 ] || ! command -v claude >/dev/null 2>&1; then _deps_fail "Claude Code didn't install" "$hint"; return 1; fi
  _deps_say "Claude Code is installed: $(command -v claude)"
}

_deps_json() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }

studio_install_deps() { # studio_install_deps [docker] [claude] [--json]
  local json=0 want_docker=0 want_claude=0 drc=0 crc=0 err="" hint="" a
  for a in "$@"; do
    case "$a" in
      --json) json=1 ;;
      docker) want_docker=1 ;;
      claude) want_claude=1 ;;
      *) _deps_say "usage: install-deps.sh [docker] [claude] [--json]"; return 2 ;;
    esac
  done
  [ "$want_docker$want_claude" != 00 ] || { want_docker=1; want_claude=1; }
  if [ "$want_claude" = 1 ]; then      # first: quick, and it never needs a password
    studio_ensure_claude || { crc=3; err="$STUDIO_DEPS_ERROR"; hint="$STUDIO_DEPS_HINT"; }
  fi
  if [ "$want_docker" = 1 ]; then
    studio_ensure_docker || { drc=$?; err="$STUDIO_DEPS_ERROR"; hint="$STUDIO_DEPS_HINT"; }
  fi
  [ "$drc" != 0 ] || drc="$crc"
  if [ "$json" = 1 ]; then
    if [ "$drc" = 0 ]; then printf '{"ok": true}\n'
    else printf '{"ok": false, "error": "%s", "hint": "%s"}\n' "$(_deps_json "$err")" "$(_deps_json "$hint")"; fi
  fi
  return "$drc"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  studio_install_deps "$@"
  exit $?
fi
