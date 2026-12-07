# shellcheck shell=bash
# Find (and, in setup, install) a Python 3.9+ for the parts of reel-studio that run on this computer:
# the setup chat (studio.onboard) and the host helpers in studio.sh. The first `python3` on PATH is
# often too old (Anaconda's base, an old python.org install) while a newer one sits next to it, so
# this looks at every likely interpreter instead of trusting `python3`.
#
#   studio_find_python      prints the path of the newest usable interpreter; status 1 if none.
#                           STUDIO_PYTHON (a path or a command name) wins when it is usable.
#                           Usable: new enough and with hashlib.scrypt (account passwords; macOS's own
#                           /usr/bin/python3 lacks it). `studio_find_python any` skips the scrypt test,
#                           for the helpers that don't need it.
#   studio_install_python   installs Python 3.12 without admin rights and without touching the
#                           system or conda Python: with uv (`uv python install`, kept under
#                           ~/.local/share/uv), else Homebrew. Prints the new interpreter's path.

STUDIO_PY_MIN_MINOR=9
STUDIO_PY_INSTALL_VERSION=3.12

studio_python_ok() { # studio_python_ok CMD [any]: is CMD a Python 3.9+ with hashlib.scrypt (any: 3.9+)?
  [ -n "${1:-}" ] || return 1
  "$1" -c "import sys, hashlib; sys.exit(0 if sys.version_info >= (3, $STUDIO_PY_MIN_MINOR) and ('${2:-}' == 'any' or hasattr(hashlib, 'scrypt')) else 1)" >/dev/null 2>&1
}

studio_find_python() { # studio_find_python [any]
  local c p need="${1:-}"
  if [ -n "${STUDIO_PYTHON:-}" ] && p="$(command -v "$STUDIO_PYTHON" 2>/dev/null)" && studio_python_ok "$p" "$need"; then
    printf '%s\n' "$p"; return 0
  fi
  for c in python3.14 python3.13 python3.12 python3.11 python3.10 python3.9 python3 \
           /usr/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    p="$(command -v "$c" 2>/dev/null)" || continue
    if studio_python_ok "$p" "$need"; then printf '%s\n' "$p"; return 0; fi
  done
  # a Python uv installed earlier (setup's own install lands here) that is not on PATH
  if command -v uv >/dev/null 2>&1 && p="$(uv python find ">=3.$STUDIO_PY_MIN_MINOR" 2>/dev/null)" && studio_python_ok "$p" "$need"; then
    printf '%s\n' "$p"; return 0
  fi
  if [ -x "$HOME/.local/bin/uv" ] && p="$("$HOME/.local/bin/uv" python find ">=3.$STUDIO_PY_MIN_MINOR" 2>/dev/null)" && studio_python_ok "$p" "$need"; then
    printf '%s\n' "$p"; return 0
  fi
  return 1
}

studio_install_python() { # progress goes to stderr; the interpreter's path to stdout
  local uv="" p
  if command -v uv >/dev/null 2>&1; then uv="$(command -v uv)"
  elif [ -x "$HOME/.local/bin/uv" ]; then uv="$HOME/.local/bin/uv"
  elif command -v brew >/dev/null 2>&1; then
    echo "installing Python $STUDIO_PY_INSTALL_VERSION with Homebrew" >&2
    brew install "python@$STUDIO_PY_INSTALL_VERSION" >&2 || return 1
    p="$(brew --prefix "python@$STUDIO_PY_INSTALL_VERSION" 2>/dev/null)/bin/python$STUDIO_PY_INSTALL_VERSION"
    studio_python_ok "$p" && { printf '%s\n' "$p"; return 0; }
    studio_find_python; return
  elif command -v curl >/dev/null 2>&1; then
    echo "installing uv (astral.sh/uv, Python's installer; no admin rights needed)" >&2
    curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh >&2 || return 1
    uv="$HOME/.local/bin/uv"
    [ -x "$uv" ] || return 1
  else
    return 1
  fi
  echo "installing Python $STUDIO_PY_INSTALL_VERSION with uv (your system and conda Python are not changed)" >&2
  "$uv" python install "$STUDIO_PY_INSTALL_VERSION" >&2 || return 1
  p="$("$uv" python find "$STUDIO_PY_INSTALL_VERSION" 2>/dev/null)" || return 1
  studio_python_ok "$p" || return 1
  printf '%s\n' "$p"
}
