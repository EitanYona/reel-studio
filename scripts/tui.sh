# shellcheck shell=bash
# Terminal UI for ./setup.sh: a welcome box, arrow-key menus, a masked secret prompt that takes a
# paste, and spinners that hide long logs. Plain bash 3.2 (macOS) with no other tools.
# When stdin or stdout is not a terminal every widget falls back to its default and prints
# plain lines, so CI and `--yes` keep working.

if [ -t 0 ] && [ -t 1 ]; then TUI=1; else TUI=0; fi
if [ "$TUI" = 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C_ACC=$'\033[38;5;209m'; C_DIM=$'\033[2m'; C_B=$'\033[1m'; C_OK=$'\033[32m'
  C_ERR=$'\033[31m'; C_WARN=$'\033[33m'; C_0=$'\033[0m'
else
  C_ACC=""; C_DIM=""; C_B=""; C_OK=""; C_ERR=""; C_WARN=""; C_0=""
fi

# the terminal's size: asked of the terminal itself (tput inside $(...) reports 80x24 on macOS)
tui_cols() {
  local c; c="$( { stty size </dev/tty; } 2>/dev/null | cut -d' ' -f2)"
  [ "${c:-0}" -gt 10 ] 2>/dev/null || c="$(tput cols 2>/dev/null || echo 80)"
  [ "$c" -gt 10 ] 2>/dev/null || c=80; echo "$c"
}
tui_rows() {
  local r; r="$( { stty size </dev/tty; } 2>/dev/null | cut -d' ' -f1)"
  [ "${r:-0}" -gt 3 ] 2>/dev/null || r="$(tput lines 2>/dev/null || echo 24)"
  [ "$r" -gt 3 ] 2>/dev/null || r=24; echo "$r"
}
tui_cursor() { [ "$TUI" = 1 ] || return 0; if [ "$1" = off ]; then printf '\033[?25l'; else printf '\033[?25h'; fi; }
tui_restore() { [ "$TUI" = 1 ] || return 0; printf '\033[?2004l\033[?25h'; stty echo icanon 2>/dev/null || true; }

# UI_ROWS counts the lines printed so far, so run_steps can wipe the lines of the questions it
# goes back over (a count it cannot trust is pushed past the screen: nothing is wiped then).
UI_ROWS=0
_ui_count() { # _ui_count TEXT: add the screen rows TEXT takes
  [ "$TUI" = 1 ] || return 0
  local c w; c="$(tui_cols)"; w="$(_tui_width "$1")"; [ "$w" -gt 0 ] 2>/dev/null || w=1
  UI_ROWS=$(( UI_ROWS + (w + c - 1) / c ))
}
ui_ok()    { printf '  %s✓%s %s\n' "$C_OK" "$C_0" "$*"; _ui_count "  x $*"; }
ui_warn()  { printf '  %s!%s %s\n' "$C_WARN" "$C_0" "$*"; _ui_count "  x $*"; }
ui_err()   { printf '  %s✗%s %s\n' "$C_ERR" "$C_0" "$*"; _ui_count "  x $*"; }
ui_note()  { printf '    %s%s%s\n' "$C_DIM" "$*" "$C_0"; _ui_count "    $*"; }
ui_die()   { ui_err "$1"; [ -z "${2:-}" ] || ui_note "$2"; ui_note "Still stuck? Run ./studio.sh report and send the file it makes."; tui_restore; exit 1; }
ui_step()  { printf '\n%s●%s %s%s%s\n' "$C_ACC" "$C_0" "$C_B" "$*" "$C_0"; }

_tui_width() { # display width in characters, whatever the shell's locale
  local n; n="$(printf '%s' "$1" | LC_ALL=C.UTF-8 wc -m 2>/dev/null || printf '%s' "$1" | LC_ALL=en_US.UTF-8 wc -m 2>/dev/null | tr -d ' ')"
  [ -n "$n" ] || n="${#1}"; echo "$n"
}

# ui_box LINE...: rounded box, first line in the accent colour
ui_box() {
  local w line pad first=1
  w=$(( $(tui_cols) - 2 )); [ "$w" -gt 76 ] && w=76
  local inner=$(( w - 4 ))
  printf '%s╭%s╮%s\n' "$C_ACC" "$(printf '─%.0s' $(seq 1 $((w - 2))))" "$C_0"
  for line in "$@"; do
    if [ "$(_tui_width "$line")" -gt "$inner" ]; then
      case "$line" in cwd:*) line="…${line: -$((inner - 1))}" ;; *) line="${line:0:$((inner - 1))}…" ;; esac
    fi
    pad=$(( inner - $(_tui_width "$line") ))
    if [ "$first" = 1 ]; then
      printf '%s│%s %s%s%s%*s %s│%s\n' "$C_ACC" "$C_0" "$C_B" "$line" "$C_0" "$pad" "" "$C_ACC" "$C_0"; first=0
    else
      printf '%s│%s %s%s%s%*s %s│%s\n' "$C_ACC" "$C_0" "$C_DIM" "$line" "$C_0" "$pad" "" "$C_ACC" "$C_0"
    fi
  done
  printf '%s╰%s╯%s\n' "$C_ACC" "$(printf '─%.0s' $(seq 1 $((w - 2))))" "$C_0"
}

# UI_CAN_BACK=1 (set by run_steps): Esc, the left arrow or Backspace in a menu, or Esc in a typed
# answer, goes back one question: the function clears itself and returns 3.
UI_CAN_BACK=0

# _tui_key -> KEY: up down back enter esc quit(Ctrl-C) digit(0-9) other. Reads one key press, arrow sequences included.
_tui_key() {
  local k rest
  IFS= read -rsn1 k || { KEY=quit; return; }
  case "$k" in
    "") KEY=enter ;;
    $'\033') IFS= read -rsn2 -t 1 rest || rest=""
             case "$rest" in "[A"|"OA") KEY=up ;; "[B"|"OB") KEY=down ;; "[D"|"OD") KEY=back ;; "") KEY=esc ;; *) KEY=other ;; esac ;;
    $'\177'|$'\b') KEY=back ;;
    k) KEY=up ;; j) KEY=down ;;
    [0-9]) KEY="$k" ;;
    $'\003') KEY=quit ;;
    *) KEY=other ;;
  esac
}

# ui_select VAR "Question" DEFAULT_INDEX "Label|hint" ...   -> VAR=chosen index (1-based)
# With --yes (YES=1) or no terminal it takes the default. The answered menu collapses to one line.
ui_select() {
  local __var="$1" q="$2" sel="$3"; shift 3
  local n=$# i lab hint opt
  local -a opts=("$@")
  local wide=1; [ "$(tui_cols)" -ge 80 ] || wide=0
  if [ "$TUI" = 0 ] || [ "${YES:-0}" = 1 ]; then
    lab="${opts[$((sel - 1))]%%|*}"
    printf '  %s %s%s%s\n' "$q" "$C_DIM" "$lab" "$C_0"
    eval "$__var=$sel"; return 0
  fi
  tui_cursor off; stty -echo 2>/dev/null || true    # keys pressed early must not echo into the menu
  printf '  %s%s%s\n' "$C_B" "$q" "$C_0"
  while :; do
    i=1
    for opt in "${opts[@]}"; do
      lab="${opt%%|*}"; hint=""; [ "$opt" = "$lab" ] || [ "$wide" = 0 ] || hint="${opt#*|}"
      if [ "$i" = "$sel" ]; then
        printf '\r\033[K  %s❯ %d. %-34s%s %s%s%s\n' "$C_ACC" "$i" "$lab" "$C_0" "$C_DIM" "$hint" "$C_0"
      else
        printf '\r\033[K    %d. %-34s %s%s%s\n' "$i" "$lab" "$C_DIM" "$hint" "$C_0"
      fi
      i=$((i + 1))
    done
    if [ "$wide" = 1 ]; then printf '\r\033[K  %s↑/↓ to move · Enter to choose · or press a number%s%s' "$C_DIM" \
      "$([ "$UI_CAN_BACK" = 1 ] && echo ' · Esc to go back')" "$C_0"
    else printf '\r\033[K  %s↑/↓ · Enter · number%s%s' "$C_DIM" "$([ "$UI_CAN_BACK" = 1 ] && echo ' · Esc back')" "$C_0"; fi
    _tui_key
    case "$KEY" in
      up) sel=$(( sel > 1 ? sel - 1 : n )) ;;
      down) sel=$(( sel < n ? sel + 1 : 1 )) ;;
      enter) break ;;
      esc|back|quit)
        if [ "$UI_CAN_BACK" = 1 ] && [ "$KEY" != quit ]; then          # clear the menu and its question, go back
          printf '\r\033[%dA\033[J\033[1A\r\033[K' "$n"; tui_cursor on; stty echo 2>/dev/null || true; return 3
        fi
        if [ "$KEY" = quit ]; then printf '\n'; tui_cursor on; stty echo 2>/dev/null || true; ui_die "setup cancelled" "run ./setup.sh again any time"; fi ;;
      [1-9]) if [ "$KEY" -le "$n" ]; then sel="$KEY"; break; fi ;;
    esac
    printf '\r\033[%dA' "$n"
  done
  # collapse: back to the question line, clear, print the answer
  printf '\r\033[%dA\033[J' "$n"
  printf '\033[1A\r\033[K  %s✓%s %s %s%s%s\n' "$C_OK" "$C_0" "$q" "$C_ACC" "${opts[$((sel - 1))]%%|*}" "$C_0"
  _ui_count "  x $q ${opts[$((sel - 1))]%%|*}"
  tui_cursor on; stty echo 2>/dev/null || true
  eval "$__var=$sel"
}

# ui_confirm "Question" y|n -> 0 for yes
ui_confirm() {
  local a d=1; [ "$2" = y ] || d=2
  ui_select a "$1" "$d" "Yes" "No" || return 3
  [ "$a" = 1 ]
}

# ui_input VAR "Label" [default]: one visible line, default shown dimmed. Backspace and Ctrl-U edit,
# a paste arrives whole; with UI_CAN_BACK=1, Esc goes back (returns 3).
ui_input() {
  local __var="$1" label="$2" def="${3:-}" v="" ch seq pasting=0 d w
  if [ "$TUI" = 0 ] || [ "${YES:-0}" = 1 ]; then eval "$__var=\$def"; return 0; fi
  printf '  %s%s%s %s%s%s%s\n' "$C_B" "$label" "$C_0" "$C_DIM" "${def:+(Enter for $def)}" \
    "$([ "$UI_CAN_BACK" = 1 ] && echo '  Esc to go back')" "$C_0"
  stty -echo 2>/dev/null || true; printf '\033[?2004h'
  w=$(( $(tui_cols) - 6 )); [ "$w" -ge 20 ] || w=20
  while :; do
    if [ "$pasting" = 0 ]; then
      d="$v"; [ "${#d}" -le "$w" ] || d="…${d: -$((w - 1))}"
      printf '\r\033[K  %s›%s %s' "$C_ACC" "$C_0" "$d"
    fi
    IFS= read -rsn1 ch || break
    case "$ch" in
      $'\033')
        IFS= read -rsn1 -t 1 seq || seq=""
        if [ "$seq" = "[" ]; then                  # CSI: read up to the final byte
          seq=""
          while IFS= read -rsn1 -t 1 ch; do seq="$seq$ch"; case "$ch" in [0-9]|";"|"<"|"="|">"|"?") ;; *) break ;; esac; done
          case "$seq" in "200~") pasting=1 ;; "201~") pasting=0 ;; esac
        elif [ "$seq" = "O" ]; then
          IFS= read -rsn1 -t 1 ch || true            # SS3 arrow: ignored
        elif [ -z "$seq" ] && [ "$UI_CAN_BACK" = 1 ]; then
          printf '\033[?2004l\r\033[K\033[1A\r\033[K'; stty echo 2>/dev/null || true; return 3
        fi ;;
      "") [ "$pasting" = 1 ] && continue; break ;;
      $'\177'|$'\b') v="${v%?}" ;;
      $'\025') v="" ;;                             # Ctrl-U
      $'\r'|$'\t') : ;;
      *) v="$v$ch" ;;
    esac
  done
  printf '\033[?2004l\n'; stty echo 2>/dev/null || true
  _ui_count "  $label ${def:+(Enter for $def)}  Esc to go back"; UI_ROWS=$((UI_ROWS + 1))
  v="$(printf '%s' "$v" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
  [ -n "$v" ] || v="$def"
  eval "$__var=\$v"
}

# run_steps STEP...: run question functions in order. A step returns 3 to go back one step (it was
# asked to by the person), 4 when it does not apply (skipped in the direction we are going).
run_steps() {
  local -a steps=("$@") start=() answered=()
  local i=0 j n=$# rc k rows
  while [ "$i" -lt "$n" ]; do
    UI_CAN_BACK=0; j=$((i - 1))
    while [ "$j" -ge 0 ]; do [ "${answered[$j]:-0}" = 1 ] && { UI_CAN_BACK=1; break; }; j=$((j - 1)); done
    start[$i]=$UI_ROWS
    rc=0; "${steps[$i]}" || rc=$?
    case "$rc" in
      0) answered[$i]=1; i=$((i + 1)) ;;
      4) answered[$i]=0; i=$((i + 1)) ;;
      3) j=$((i - 1))                                 # back to the last question answered
         while [ "$j" -ge 0 ] && [ "${answered[$j]:-0}" != 1 ]; do j=$((j - 1)); done
         [ "$j" -ge 0 ] || j=$i
         k=$(( UI_ROWS - ${start[$j]} )); rows="$(tui_rows)"
         if [ "$TUI" = 1 ] && [ "$k" -gt 0 ] && [ "$k" -lt $((rows - 2)) ]; then
           printf '\033[%dA\r\033[J' "$k"           # wipe what those questions printed
         fi
         UI_ROWS=${start[$j]}; answered[$j]=0; i=$j ;;
      *) UI_CAN_BACK=0; return "$rc" ;;
    esac
  done
  UI_CAN_BACK=0
}

# ui_path VAR "Label": one line for a file or folder path. Tab completes it (a second Tab lists the
# choices), ~ is expanded, a paste arrives whole; with UI_CAN_BACK=1, Esc goes back (returns 3).
ui_path() {
  local __var="$1" label="$2" v="" ch seq pasting=0 d w
  if [ "$TUI" = 0 ] || [ "${YES:-0}" = 1 ]; then eval "$__var=''"; return 0; fi
  printf '  %s%s%s %s(Tab completes%s)%s\n' "$C_B" "$label" "$C_0" "$C_DIM" \
    "$([ "$UI_CAN_BACK" = 1 ] && echo ' · Esc to go back')" "$C_0"
  stty -echo 2>/dev/null || true; printf '\033[?2004h'
  w=$(( $(tui_cols) - 6 )); [ "$w" -ge 20 ] || w=20
  while :; do
    if [ "$pasting" = 0 ]; then
      d="$v"; [ "${#d}" -le "$w" ] || d="…${d: -$((w - 1))}"
      printf '\r\033[K  %s›%s %s' "$C_ACC" "$C_0" "$d"
    fi
    IFS= read -rsn1 ch || break
    case "$ch" in
      $'\033')
        IFS= read -rsn1 -t 1 seq || seq=""
        if [ "$seq" = "[" ]; then
          seq=""
          while IFS= read -rsn1 -t 1 ch; do seq="$seq$ch"; case "$ch" in [0-9]|";"|"<"|"="|">"|"?") ;; *) break ;; esac; done
          case "$seq" in "200~") pasting=1 ;; "201~") pasting=0 ;; esac
        elif [ "$seq" = "O" ]; then
          IFS= read -rsn1 -t 1 ch || true
        elif [ -z "$seq" ] && [ "$UI_CAN_BACK" = 1 ]; then
          printf '\033[?2004l\r\033[K\033[1A\r\033[K'; stty echo 2>/dev/null || true; return 3
        fi ;;
      "") [ "$pasting" = 1 ] && continue; break ;;
      $'\t') [ "$pasting" = 1 ] || _ui_complete ;;
      $'\177'|$'\b') v="${v%?}" ;;
      $'\025') v="" ;;
      $'\r'|$'\n') : ;;
      *) v="$v$ch" ;;
    esac
  done
  printf '\033[?2004l\n'; stty echo 2>/dev/null || true
  _ui_count "  $label (Tab completes)"; UI_ROWS=$((UI_ROWS + 1))
  v="$(printf '%s' "$v" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
  case "$v" in "~") v="$HOME" ;; "~/"*) v="$HOME/${v#??}" ;; esac
  [ "$v" = / ] || v="${v%/}"
  eval "$__var=\$v"
}

# _ui_complete: Tab in ui_path (uses its v). One match is filled in (a folder gets a /), several
# are filled in up to their common start and listed under the line.
_ui_complete() {
  local x="$v" m p i home=0 line=""
  local -a ms=()
  case "$x" in "~") x="$HOME/"; home=1 ;; "~/"*) x="$HOME/${x#??}"; home=1 ;; esac
  while IFS= read -r m; do ms+=("$m"); done < <(compgen -f -- "$x" 2>/dev/null | LC_ALL=C sort | head -n 200)
  [ "${#ms[@]}" -gt 0 ] || { printf '\a'; return 0; }
  if [ "${#ms[@]}" = 1 ]; then
    p="${ms[0]}"; [ -d "$p" ] && p="$p/"
  else
    p="${ms[0]}"
    for m in "${ms[@]}"; do
      i=0; while [ "$i" -lt "${#p}" ] && [ "${p:$i:1}" = "${m:$i:1}" ]; do i=$((i + 1)); done
      p="${p:0:$i}"
    done
    if [ "${#p}" -le "${#x}" ]; then              # nothing more to fill in: list them
      printf '\r\033[K'
      for m in "${ms[@]:0:24}"; do
        m="${m%/}"; m="${m##*/}"; [ -d "${ms[0]%/*}/$m" ] && m="$m/"
        if [ $(( ${#line} + ${#m} + 2 )) -gt "$w" ]; then printf '    %s%s%s\n' "$C_DIM" "$line" "$C_0"; line=""; fi
        line="$line$m  "
      done
      [ -z "$line" ] || printf '    %s%s%s\n' "$C_DIM" "$line" "$C_0"
      [ "${#ms[@]}" -le 24 ] || printf '    %s… and %d more%s\n' "$C_DIM" $(( ${#ms[@]} - 24 )) "$C_0"
      return 0
    fi
  fi
  [ "$home" = 1 ] && case "$p" in "$HOME"/*) p="~/${p#"$HOME"/}" ;; esac
  v="$p"
}

# ui_secret VAR "Label" [prefix]: masked input. Takes a paste (bracketed paste, newlines inside the
# paste are dropped), Enter submits, Backspace and Ctrl-U edit, Esc/Ctrl-C cancels. Shows one dot per
# character and the count, so you can see the paste arrived. With a prefix, a wrong one is flagged.
ui_secret() {
  local __var="$1" label="$2" prefix="${3:-}" s="" ch seq pasting=0 shown msg
  [ "$TUI" = 1 ] || ui_die "a secret is needed but this is not a terminal" \
    "set it in an environment variable (STUDIO_LLM_TOKEN, STUDIO_TTS_KEY) or run ./setup.sh in a terminal"
  printf '  %s%s%s\n' "$C_B" "$label" "$C_0"
  printf '\033[?2004h'
  while :; do
    if [ "$pasting" = 1 ]; then IFS= read -rsn1 ch || break; else
    shown="${#s}"; msg=""
    if [ "$shown" -gt 0 ]; then
      msg="$(printf '%*s' "$(( shown > 40 ? 40 : shown ))" '' | sed 's/ /•/g')"
      [ "$shown" -le 40 ] || msg="${msg}…"
      msg="${msg} ${C_DIM}(${shown} characters)${C_0}"
    else
      msg="${C_DIM}paste it here, then press Enter$C_0"
    fi
    printf '\r\033[K  %s›%s %s' "$C_ACC" "$C_0" "$msg"
    IFS= read -rsn1 ch || break
    fi
    case "$ch" in
      $'\033')
        IFS= read -rsn1 -t 1 seq || seq=""
        if [ "$seq" = "[" ]; then                  # CSI: read up to the final byte
          seq=""
          while IFS= read -rsn1 -t 1 ch; do seq="$seq$ch"; case "$ch" in [0-9]|";"|"<"|"="|">"|"?") ;; *) break ;; esac; done
          case "$seq" in "200~") pasting=1 ;; "201~") pasting=0 ;; esac
        elif [ "$seq" = "O" ]; then
          IFS= read -rsn1 -t 1 ch || true            # SS3 arrow: ignored
        elif [ -z "$seq" ]; then
          printf '\033[?2004l\n'; ui_die "setup cancelled" "run ./setup.sh again any time"
        fi ;;
      "") [ "$pasting" = 1 ] && continue          # newline inside a paste: a wrapped token
          [ -n "$s" ] && break ;;
      $'\177'|$'\b') s="${s%?}" ;;
      $'\025') s="" ;;                             # Ctrl-U
      $'\003') printf '\033[?2004l\n'; ui_die "setup cancelled" ;;
      $'\r'|$'\t'|' '|'"'|"'") : ;;                # never part of a key; a paste often brings them
      *) s="$s$ch" ;;
    esac
  done
  printf '\033[?2004l'
  if [ -n "$prefix" ] && [ "${s#"$prefix"}" = "$s" ]; then
    printf '\r\033[K  %s✗%s that does not start with %s%s%s\n' "$C_ERR" "$C_0" "$C_B" "$prefix" "$C_0"
    eval "$__var=''"; return 1
  fi
  printf '\r\033[K  %s✓%s received (%d characters)\n' "$C_OK" "$C_0" "${#s}"
  eval "$__var=\$s"
}

UI_PID=""; UI_BG_PID=""
ui_stop_job() { # stop running background jobs and their children (on Ctrl-C or exit)
  local p
  for p in "${UI_PID:-}" "${UI_BG_PID:-}"; do
    [ -n "$p" ] || continue
    pkill -TERM -P "$p" 2>/dev/null || true; kill -TERM "$p" 2>/dev/null || true
  done
  UI_PID=""; UI_BG_PID=""
}

# ui_bg LOG cmd args...: start a command in the background (output to LOG) -> UI_BG_PID, UI_BG_T0.
# Finish it later with ui_wait. Used to start the stack while the channel questions are asked.
ui_bg() {
  local log="$1"; shift
  "$@" >"$log" 2>&1 </dev/null &
  UI_BG_PID=$!; UI_BG_T0=$(date +%s)
}

# _ui_spin "Message" PID T0 [LOG]: spinner until PID exits, with the last line of LOG under it
# (what is happening right now); returns its exit status.
_ui_spin() {
  local msg="$1" pid="$2" t0="$3" log="${4:-}" rc el i=0 now="" w
  local -a frames=('✻' '✶' '✳' '✢' '·' '✢' '✳' '✶')
  if [ "$TUI" = 1 ]; then
    tui_cursor off; w=$(( $(tui_cols) - 8 ))
    while kill -0 "$pid" 2>/dev/null; do
      el=$(( $(date +%s) - t0 ))
      [ $((i % 4)) != 0 ] || [ -z "$log" ] || now="$(_ui_now "$log" "$w")"
      printf '\r\033[K  %s%s%s %s %s(%ds)%s' "$C_ACC" "${frames[$((i % 8))]}" "$C_0" "$msg" "$C_DIM" "$el" "$C_0"
      if [ -n "$log" ]; then                         # second line: what it is doing right now
        printf '\n\r\033[K    %s└ %s%s\033[1A' "$C_DIM" "${now:-starting}" "$C_0"
      fi
      i=$((i + 1)); sleep 0.15
    done
    if [ -n "$log" ]; then printf '\n\r\033[K\033[1A'; fi
    printf '\r\033[K'; tui_cursor on
  else
    printf '  … %s\n' "$msg"
  fi
  wait "$pid" && rc=0 || rc=$?
  return "$rc"
}

# _ui_now LOG WIDTH: the last thing LOG says, as one short plain line (no colours, no \r progress)
_ui_now() {
  [ -s "$1" ] || return 0
  tail -c 3000 "$1" 2>/dev/null | tr '\r' '\n' | sed $'s/\033\\[[0-9;?]*[A-Za-z]//g' \
    | tr '\t' ' ' | grep -v '^[[:space:]]*$' | tail -n 1 | sed 's/^[[:space:]]*//; s/^… //' \
    | awk -v w="$2" '{ if (length($0) > w) print substr($0, 1, w - 1) "…"; else print }'
}

# _ui_result "Message" LOG RC T0: the ✓ / ✗ line (with the end of LOG on failure)
_ui_result() {
  local msg="$1" log="$2" rc="$3" el=$(( $(date +%s) - $4 ))
  if [ "$rc" = 0 ]; then
    printf '  %s✓%s %s %s(%ds)%s\n' "$C_OK" "$C_0" "$msg" "$C_DIM" "$el" "$C_0"
    _ui_count "  x $msg (${el}s)"
  else
    UI_ROWS=$((UI_ROWS + 9999))                     # a log tail: too many lines to wipe safely
    printf '  %s✗%s %s\n' "$C_ERR" "$C_0" "$msg"
    tail -n 15 "$log" | sed "s/^/    ${C_DIM}│${C_0} /"
    ui_note "full log: $log"
  fi
}

# ui_wait "Message" LOG: wait for the ui_bg job with a spinner. Returns its exit status.
ui_wait() {
  local msg="$1" log="$2" rc=0
  [ -n "${UI_BG_PID:-}" ] || return 0
  _ui_spin "$msg" "$UI_BG_PID" "$UI_BG_T0" "$log" && rc=0 || rc=$?
  UI_BG_PID=""
  _ui_result "$msg" "$log" "$rc" "$UI_BG_T0"
  return "$rc"
}

# ui_run "Message" LOG cmd args...: run with a spinner, output to LOG. On failure the last lines of
# LOG are shown. Returns the command's exit status.
ui_run() {
  local msg="$1" log="$2" rc=0 t0; shift 2
  t0=$(date +%s)
  "$@" >"$log" 2>&1 </dev/null &
  UI_PID=$!
  _ui_spin "$msg" "$UI_PID" "$t0" "$log" && rc=0 || rc=$?
  UI_PID=""
  _ui_result "$msg" "$log" "$rc" "$t0"
  return "$rc"
}
