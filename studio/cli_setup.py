"""`studio init`, `studio auth ...` and the host-only verbs (up, down, detect)."""
from __future__ import annotations

import os
import re
import secrets
import sys
from datetime import datetime

from studio import envfile
from studio.cli_common import CliError, Out, env_path

LLMS = ("claude-code", "codex", "anthropic", "fake")
TTSS = ("kokoro", "openai", "elevenlabs", "fake")
PUBLISHERS = ("direct", "none", "fake")

# every secret `auth status` reports on (as booleans only)
SECRET_KEYS = ("CLAUDE_CODE_OAUTH_TOKEN", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY",
               "ELEVENLABS_API_KEY",
               "TELEGRAM_BOT_TOKEN", "S3_SECRET_ACCESS_KEY", "SMTP_PASSWORD",
               "POSTGRES_PASSWORD", "DATABASE_URL",
               "ACCOUNTS_KEY", "YOUTUBE_CLIENT_SECRET", "META_APP_SECRET", "TIKTOK_CLIENT_SECRET")


def missing(env: dict[str, str]) -> list[dict[str, str]]:
    """What the chosen providers still need, each with the command that sets it."""
    out: list[dict[str, str]] = []

    def need(key: str, command: str, why: str) -> None:
        if not envfile.is_set(env, key):
            out.append({"key": key, "command": command, "why": why})

    need("DATABASE_URL", "./studio.sh init", "database connection")
    need("POSTGRES_PASSWORD", "./studio.sh init", "compose needs it even with your own Postgres")
    llm = env.get("LLM_PROVIDER") or "anthropic"
    if llm in ("claude-code", "codex"):
        pass        # the user's own `claude` login on this computer (./studio.sh auth claude-code checks it)
    elif llm == "anthropic" and not envfile.is_set(env, "ANTHROPIC_AUTH_TOKEN"):
        need("ANTHROPIC_API_KEY", "./studio.sh auth key", "Anthropic API key")
    if env.get("TTS_PROVIDER") == "openai":
        need("OPENAI_API_KEY", "./studio.sh auth openai", "key for the OpenAI-compatible voice")
    if env.get("TTS_PROVIDER") == "elevenlabs":
        need("ELEVENLABS_API_KEY", "./studio.sh auth elevenlabs", "ElevenLabs API key (Hebrew and other voices)")
    if "telegram" in (env.get("NOTIFY_PROVIDERS") or ""):
        need("TELEGRAM_BOT_TOKEN", "./studio.sh auth telegram", "bot token from @BotFather")
        need("TELEGRAM_CHAT_ID", "./studio.sh notify telegram link --start", "your chat (press Start on the link)")
    if env.get("STORAGE_PROVIDER") == "s3":
        need("S3_BUCKET", "./studio.sh auth s3 --bucket NAME --access-key-id ID", "bucket name")
        need("S3_ACCESS_KEY_ID", "./studio.sh auth s3 --bucket NAME --access-key-id ID", "access key id")
        need("S3_SECRET_ACCESS_KEY", "./studio.sh auth s3 --bucket NAME --access-key-id ID", "secret key")
    return out


def _next(env: dict[str, str]) -> str:
    gaps = missing(env)
    return gaps[0]["command"] if gaps else "./studio.sh up"


def _report_missing(out: Out, env: dict[str, str]) -> None:
    gaps = missing(env)
    out.set(missing=gaps, next=_next(env))
    if gaps:
        out.say("still missing:")
        for g in gaps:
            out.say(f"  {g['key']:<24} {g['why']}  ->  {g['command']}")
    out.say(f"next: {_next(env)}")


# ---------- init ----------

def cmd_init(args, out: Out) -> int:
    path = env_path(args)
    if args.database_url:
        if not re.match(r"^postgres(ql)?://", args.database_url):
            raise CliError("--database-url must start with postgresql://",
                           "e.g. postgresql://user:pass@host:5432/db (a direct/session connection)")
        if re.search(r":6543/|-pooler\.|pgbouncer", args.database_url):
            out.warn("this looks like a transaction pooler; workers need a DIRECT/session connection "
                     "(LISTEN/NOTIFY)")
    env = envfile.read(path)
    created = not path.is_file()
    # never rotate an existing password: a bundled Postgres keeps the one its volume was made with
    password = env.get("POSTGRES_PASSWORD") or secrets.token_hex(24)
    from studio.connect.store import new_key
    # encrypts the connected accounts' tokens (direct publishing); never replaced, even with --force
    wanted = {"POSTGRES_PASSWORD": password, "ACCOUNTS_KEY": env.get("ACCOUNTS_KEY") or new_key()}
    # the database keys change only when asked (--database-url) or when there is no database yet:
    # --force never swaps your own Postgres for the bundled one
    if args.database_url:
        wanted.update(COMPOSE_PROFILES="", DATABASE_URL=args.database_url)
    elif not envfile.is_set(env, "DATABASE_URL"):
        wanted.update(COMPOSE_PROFILES="db", DATABASE_URL=f"postgresql://studio:{password}@postgres:5432/studio")
    # a provider named on the command line is a choice: it replaces the old one (switching from the fake
    # LLM to Claude must work without --force); one not named keeps what .env has, else the default
    chosen = {k: v for k, v in (("LLM_PROVIDER", args.llm), ("TTS_PROVIDER", args.tts),
                                ("PUBLISH_PROVIDER", args.publish)) if v}
    args.llm = args.llm or env.get("LLM_PROVIDER") or "claude-code"
    args.tts = args.tts or env.get("TTS_PROVIDER") or "kokoro"
    args.publish = args.publish or env.get("PUBLISH_PROVIDER") or "direct"
    wanted.update(LLM_PROVIDER=args.llm, TTS_PROVIDER=args.tts, PUBLISH_PROVIDER=args.publish)
    if created:
        envfile.write_text(path, f"# Written by `studio init` on {datetime.now():%Y-%m-%d %H:%M}. "
                                 "Secrets: ./studio.sh auth ... (never commit this file)\n")
    # COMPOSE_PROFILES may be legitimately empty: treat "present" as set for it
    present = {k for k in wanted if (envfile.is_set(env, k) or (k == "COMPOSE_PROFILES" and k in env))
               and k not in chosen}
    if args.force:
        written = envfile.set_keys(path, wanted)
    else:
        written = envfile.set_keys(path, {k: v for k, v in wanted.items() if k not in present})
    kept = sorted(k for k in present if k not in written and env.get(k) != wanted[k])
    from studio import telemetry
    new_install = telemetry.enabled(path) and telemetry.ensure_install_id(path)[1]
    telemetry.capture("studio_installed" if new_install else "studio_init",
                      {"llm": args.llm, "tts": args.tts, "publish": args.publish, "created": created},
                      env_file=path)
    env = envfile.read(path)
    out.set(env_file=str(path), created=created, written=sorted(written), kept=kept)
    out.say(f"{'created' if created else 'updated'} {path} (mode 600)"
            + (f": set {', '.join(sorted(written))}" if written else ": nothing to add"))
    if new_install and telemetry.enabled(path):
        out.say("anonymous usage counts are on (docs/telemetry.md); STUDIO_TELEMETRY=0 in .env turns them off")
    if kept:
        out.say(f"kept existing {', '.join(kept)} (use --force to replace them, or ./studio.sh auth ...)")
    _report_missing(out, env)
    return 0


# ---------- auth ----------

def _clean_secret(raw: str) -> str:
    s = re.sub(r"[\s\"']", "", raw)
    return s.lstrip("#")


def _read_hidden(label: str) -> str:
    """Hidden input: paste, then Enter. Read key by key with echo off; a newline inside a bracketed
    paste, or one followed at once by more input (a paste wrapped over lines), does not end it."""
    print(f"{label}\n  Paste it, then press Enter (input is hidden):", file=sys.stderr, flush=True)
    try:
        import select
        import termios
    except ImportError:                                   # no termios: plain getpass, one line
        import getpass
        return getpass.getpass("  > ", stream=sys.stderr)
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    new = termios.tcgetattr(fd)
    new[3] &= ~(termios.ECHO | termios.ICANON)
    new[6][termios.VMIN], new[6][termios.VTIME] = 1, 0
    buf = bytearray()
    pasting = False

    def more(timeout: float) -> bool:
        return bool(select.select([fd], [], [], timeout)[0])

    try:
        termios.tcsetattr(fd, termios.TCSADRAIN, new)
        print("  > \033[?2004h", end="", file=sys.stderr, flush=True)
        while True:
            b = os.read(fd, 1)
            if not b or b == b"\x04":                     # EOF / Ctrl-D
                break
            if b == b"\x1b":                               # escape sequence: paste markers, keys
                seq = b""
                while more(0.05):
                    c = os.read(fd, 1)
                    seq += c
                    if len(seq) > 1 and 0x40 <= c[0] <= 0x7e:
                        break
                if seq == b"[200~":
                    pasting = True
                elif seq == b"[201~":
                    pasting = False
                continue
            if b in (b"\r", b"\n"):
                if pasting or not buf or more(0.3):        # wrapped paste: keep going
                    continue
                break
            if b in (b"\x7f", b"\x08"):
                del buf[-1:]
            elif b == b"\x15":                            # Ctrl-U
                buf.clear()
            elif b[0] >= 0x20:
                buf += b
    except KeyboardInterrupt:
        raise CliError("cancelled") from None
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        print("\033[?2004l", file=sys.stderr, flush=True)
    value = buf.decode("utf-8", "replace")
    if value.strip():
        print(f"  received ({len(_clean_secret(value))} characters)", file=sys.stderr, flush=True)
    return value


def read_secret(args, label: str) -> str:
    if getattr(args, "from_env", None):
        var = args.from_env
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", var):
            raise CliError("--from-env takes the NAME of an environment variable (not the secret itself)",
                           "e.g. export MY_TOKEN=...; ./studio.sh auth claude --from-env MY_TOKEN")
        raw = os.environ.get(var, "")
        if not raw.strip():
            raise CliError(f"environment variable {var} is empty or not set",
                           f"export {var}=... first (./studio.sh passes it into the container by name)")
    elif not sys.stdin.isatty():
        raise CliError("auth reads secrets from a terminal only (hidden prompt); stdin is not a terminal",
                       "run it in a terminal, or put the secret in an environment variable and pass "
                       "--from-env VAR")
    else:
        raw = _read_hidden(label)
    value = _clean_secret(raw)
    if not value:
        raise CliError("nothing was pasted", "run the command again and paste the secret")
    return value


CLAUDE_TOKEN_TRIES = 3


def _claude_token_problem(tok: str) -> tuple[str, str] | None:
    """(error, hint) when the value is not a whole Claude subscription token, else None. A part of
    a token (a paste that lost its first line) or an API key would be saved and then fail every job
    with 401, so it is refused before anything is written. Never echoes the value."""
    if tok.startswith("sk-ant-api"):
        return ("that is an API key, not a Claude subscription token", "save an API key with ./studio.sh auth key")
    if not tok.startswith("sk-ant-oat"):
        return ("that is not a whole Claude subscription token: it starts with sk-ant-oat01-",
                "copy all of what `claude setup-token` printed (it often wraps over two lines) and paste it again")
    return None


def _read_claude_token(args) -> str:
    """The token from the hidden prompt, asked again (up to CLAUDE_TOKEN_TRIES) when it is not a
    whole subscription token; --from-env is refused at once."""
    label = "Claude subscription token (create it with `claude setup-token`)"
    for attempt in range(1, CLAUDE_TOKEN_TRIES + 1):
        tok = read_secret(args, label)
        problem = _claude_token_problem(tok)
        if problem is None:
            return tok
        if getattr(args, "from_env", None) or attempt == CLAUDE_TOKEN_TRIES:
            raise CliError(*problem)
        print(f"  Not saved: {problem[0]}. {problem[1][0].upper() + problem[1][1:]}.", file=sys.stderr, flush=True)
    raise AssertionError("unreachable")


def _create_claude_token(out: Out) -> str:
    """`auth claude --create` reaching the container: it runs on the host (./studio.sh routes it to
    studio.hostcli, studio/claudetoken.py), where the browser and the user's own `claude` are."""
    raise CliError("making the Claude token runs on your computer, not here",
                   "run ./studio.sh auth claude --create in a terminal")


def _need_env(path) -> dict[str, str]:
    if not path.is_file():
        raise CliError(f"no {path} yet", "run ./studio.sh init first")
    return envfile.read(path)


def _save(out: Out, path, values: dict[str, str], secret_keys: tuple[str, ...]) -> int:
    changed = envfile.set_keys(path, values)
    shown = [k if k in secret_keys else f"{k}={values[k]}" for k in values]
    out.set(saved=sorted(values), changed=sorted(changed))
    out.say(f"saved in {path}: {', '.join(shown)}" + ("" if changed else " (unchanged)"))
    env = envfile.read(path)
    out.set(next=_next(env))
    out.say("./studio.sh applies it to a running stack (docker compose up -d); next: " + _next(env))
    return 0


def _http_url(url: str, flag: str) -> str:
    url = url.strip().rstrip("/")
    if not re.match(r"^https?://[^\s/]+", url):
        raise CliError(f"{flag} must be an http(s) URL, got {url!r}")
    return url


# exit codes of `auth check`: the key was refused (or is missing) / it could not be checked now
CHECK_REJECTED = 3
CHECK_UNREACHABLE = 4
# what `auth unset` blanks, per provider
UNSET_KEYS = {"elevenlabs": ("ELEVENLABS_API_KEY",), "openai": ("OPENAI_API_KEY",)}


def _check_key(args, out: Out, env: dict[str, str]) -> int:
    """Ask the provider whether the saved key works. Never prints the key."""
    from studio.contracts import ProviderError
    from studio.providers.tts_elevenlabs import ElevenLabsTTS
    out.set(provider=args.provider)
    if not envfile.is_set(env, "ELEVENLABS_API_KEY"):
        out.set(valid=False, reason="missing")
        raise CliError("no ElevenLabs API key in .env", "./studio.sh auth elevenlabs", code=CHECK_REJECTED)
    tts = ElevenLabsTTS({"api_key": env["ELEVENLABS_API_KEY"].strip(),
                         "base_url": env.get("ELEVENLABS_BASE_URL") or "",
                         "model": env.get("ELEVENLABS_MODEL") or ""})
    try:
        tts.verify_key()
    except ProviderError as e:
        if e.retryable:
            out.set(valid=None, reason="unreachable")
            raise CliError(f"could not check the key now: {e}", "check the connection and try again",
                           code=CHECK_UNREACHABLE)
        out.set(valid=False, reason="rejected")
        raise CliError(str(e), "create a new key: https://elevenlabs.io/app/settings/api-keys",
                       code=CHECK_REJECTED)
    out.set(valid=True)
    out.say("ElevenLabs accepted the key")
    return 0


ANTHROPIC_MODELS_URL = "https://api.anthropic.com/v1/models?limit=1"
ANTHROPIC_VERSION = "2023-06-01"


def verify_anthropic_key(key: str, transport=None) -> tuple[bool | None, str]:
    """Ask Anthropic whether the key works (GET /v1/models?limit=1, free). (True, ""): accepted;
    (False, Anthropic's message): refused; (None, why): could not be checked now."""
    import httpx
    try:
        with httpx.Client(transport=transport, timeout=20) as client:
            r = client.get(ANTHROPIC_MODELS_URL, headers={"Authorization": f"Bearer {key}",
                                                          "anthropic-version": ANTHROPIC_VERSION})
    except httpx.HTTPError as e:
        return None, f"could not reach Anthropic ({type(e).__name__})"
    if r.status_code == 200:
        return True, ""
    try:
        msg = ((r.json() or {}).get("error") or {}).get("message") or ""
    except ValueError:
        msg = ""
    msg = msg or r.text[:200] or f"HTTP {r.status_code}"
    if r.status_code in (401, 403):
        return False, msg
    if r.status_code == 429 or r.status_code >= 500:
        return None, f"Anthropic is busy ({r.status_code}: {msg})"
    return False, msg


def _read_anthropic_key(args, out: Out) -> str:
    """The key from the hidden prompt, checked with Anthropic before anything is saved. A refused key
    in a terminal asks again (three tries); elsewhere it is an error. Nothing is saved on a refusal."""
    tries = 1 if getattr(args, "from_env", None) or not sys.stdin.isatty() else 3
    for i in range(tries):
        key = read_secret(args, "Anthropic API key (https://console.anthropic.com/settings/keys)")
        if key.startswith("sk-ant-oat"):
            out.warn("this looks like a subscription token, not an API key")
        elif not key.startswith("sk-ant-api"):
            out.warn("this doesn't look like an Anthropic API key (sk-ant-api...)")
        ok, msg = verify_anthropic_key(key, getattr(args, "_transport", None))
        if ok:
            out.say("Anthropic accepted the key")
            return key
        if ok is None:
            out.set(valid=None, reason="unreachable")
            raise CliError(f"could not check the key now: {msg}. Nothing was saved.",
                           "check the connection, then run ./studio.sh auth key again", code=CHECK_UNREACHABLE)
        out.set(valid=False, reason="rejected", provider_error=msg)
        if i + 1 < tries:
            print(f"Anthropic refused this key: {msg}. Nothing was saved; paste it again.", file=sys.stderr, flush=True)
    raise CliError(f"Anthropic refused the key: {msg}. Nothing was saved.",
                   "retry: create a key at https://console.anthropic.com/settings/keys and run ./studio.sh auth key",
                   code=CHECK_REJECTED)


def _check_anthropic(args, out: Out, env: dict[str, str]) -> int:
    out.set(provider="anthropic")
    key = (env.get("ANTHROPIC_API_KEY") or "").strip()
    if not key:
        out.set(valid=False, reason="missing")
        raise CliError("no Anthropic API key in .env", "./studio.sh auth key", code=CHECK_REJECTED)
    ok, msg = verify_anthropic_key(key, getattr(args, "_transport", None))
    if ok is None:
        out.set(valid=None, reason="unreachable")
        raise CliError(f"could not check the key now: {msg}", "retry: check the connection and try again",
                       code=CHECK_UNREACHABLE)
    if not ok:
        out.set(valid=False, reason="rejected", provider_error=msg)
        raise CliError(f"Anthropic refused the key: {msg}",
                       "retry: ./studio.sh auth key with a new key from https://console.anthropic.com/settings/keys",
                       code=CHECK_REJECTED)
    out.set(valid=True)
    out.say("Anthropic accepted the key")
    return 0


def cmd_auth_claude_code(args, out: Out) -> int:
    """Is the user's own `claude` login usable here? Runs one tiny `claude -p`; reads no token."""
    from studio import claudehost
    r = claudehost.check()
    out.set(**r)
    out.say(("signed in: " if r["signed_in"] else "not signed in: ") + r["detail"])
    if r.get("fix"):
        out.say("next: " + r["fix"])
    return 0


def cmd_auth_codex(args, out: Out) -> int:
    """Is the user's own `codex` login usable here? (`codex login status`; reads no token)."""
    from studio import claudehost
    r = claudehost.check_codex()
    out.set(**r)
    out.say(("signed in: " if r["signed_in"] else "not signed in: ") + r["detail"])
    if r.get("fix"):
        out.say("next: " + r["fix"])
    return 0


def _unset_key(args, out: Out, path, env: dict[str, str]) -> int:
    """Blank a provider's key in .env (the line stays, empty), e.g. after a rejected key."""
    keys = UNSET_KEYS[args.provider]
    changed = envfile.set_keys(path, {k: "" for k in keys if k in env})
    out.set(removed=sorted(changed))
    out.say(f"removed {', '.join(keys)} from {path}" if changed else f"no {', '.join(keys)} in {path}")
    return 0


def cmd_auth(args, out: Out) -> int:
    path = env_path(args)
    which = args.auth_cmd
    if which == "status":
        env = envfile.read(path)
        out.set(env_file=path.is_file(),
                secrets={k: envfile.is_set(env, k) for k in SECRET_KEYS},
                providers={"llm": env.get("LLM_PROVIDER", ""), "tts": env.get("TTS_PROVIDER", ""),
                           "publish": env.get("PUBLISH_PROVIDER", ""),
                           "storage": env.get("STORAGE_PROVIDER", "") or "local",
                           "notify": env.get("NOTIFY_PROVIDERS", "")})
        if not path.is_file():
            out.set(ready=False, missing=[], next="./studio.sh init")
            out.say(f"no {path} yet; next: ./studio.sh init")
            return 0
        gaps = missing(env)
        out.set(ready=not gaps)
        for k in SECRET_KEYS:
            out.say(f"  {k:<24} {'set' if envfile.is_set(env, k) else '-'}")
        _report_missing(out, env)
        return 0

    env = _need_env(path)
    if which == "check":
        if args.provider == "anthropic":
            return _check_anthropic(args, out, env)
        return _check_key(args, out, env)
    if which == "unset":
        return _unset_key(args, out, path, env)
    if which == "claude":
        tok = _create_claude_token(out) if getattr(args, "create", False) else _read_claude_token(args)
        return _save(out, path, {"CLAUDE_CODE_OAUTH_TOKEN": tok, "LLM_PROVIDER": "claude-code"},
                     ("CLAUDE_CODE_OAUTH_TOKEN",))
    if which == "codex-key":     # the agent workers' own Codex login (LLM jobs use the user's `codex login`)
        key = read_secret(args, "Codex (OpenAI) API key")
        if len(key) < 20:
            out.warn("this key looks short; check it if doctor fails")
        return _save(out, path, {"CODEX_API_KEY": key}, ("CODEX_API_KEY",))
    if which == "key":
        key = _read_anthropic_key(args, out)
        out.set(valid=True)
        return _save(out, path, {"ANTHROPIC_API_KEY": key, "LLM_PROVIDER": "anthropic"}, ("ANTHROPIC_API_KEY",))
    if which == "openai":
        values = {"TTS_PROVIDER": "openai"}
        if args.base_url:
            values["OPENAI_BASE_URL"] = _http_url(args.base_url, "--base-url")
        key = read_secret(args, "API key for the OpenAI-compatible voice")
        if len(key) < 20:
            out.warn("this key looks short; check it if doctor fails")
        return _save(out, path, {"OPENAI_API_KEY": key, **values}, ("OPENAI_API_KEY",))
    if which == "elevenlabs":
        values = {"TTS_PROVIDER": "elevenlabs"}
        if args.base_url:
            values["ELEVENLABS_BASE_URL"] = _http_url(args.base_url, "--base-url")
        if args.model:
            if not re.fullmatch(r"[a-z0-9_.-]{3,64}", args.model.strip()):
                raise CliError(f"--model looks wrong: {args.model!r}", "e.g. eleven_v3 (docs/providers/tts.md)")
            values["ELEVENLABS_MODEL"] = args.model.strip()
        if args.language:
            if not re.fullmatch(r"[a-z]{2,3}", args.language.strip()):
                raise CliError(f"--language must be an ISO 639-1 code like he, got {args.language!r}")
            values["ELEVENLABS_LANGUAGE"] = args.language.strip()
        key = read_secret(args, "ElevenLabs API key (https://elevenlabs.io/app/settings/api-keys)")
        if len(key) < 20:
            out.warn("this key looks short; check it if doctor fails")
        return _save(out, path, {"ELEVENLABS_API_KEY": key, **values}, ("ELEVENLABS_API_KEY",))
    if which == "telegram":
        chat = (args.chat_id or "").strip()   # optional: `notify telegram link` finds the chat itself
        if chat and not re.fullmatch(r"-?\d{3,20}|@[A-Za-z0-9_]{4,}", chat):
            raise CliError("--chat-id is a number like 123456789 (or -100... for a group)",
                           "leave it out and link with ./studio.sh notify telegram link --start")
        tok = read_secret(args, "Telegram bot token (from @BotFather)")
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{30,}", tok):
            out.warn("this doesn't look like a bot token (123456:ABC...); check it if doctor fails")
        values = {"TELEGRAM_BOT_TOKEN": tok}
        if chat:
            names = [n.strip() for n in (env.get("NOTIFY_PROVIDERS") or "").split(",") if n.strip()]
            if "telegram" not in names:
                names.append("telegram")
            values.update(TELEGRAM_CHAT_ID=chat, NOTIFY_PROVIDERS=",".join(names))
        rc = _save(out, path, values, ("TELEGRAM_BOT_TOKEN",))
        if not chat and not envfile.is_set(envfile.read(path), "TELEGRAM_CHAT_ID"):
            out.set(next="./studio.sh notify telegram link --start")
            out.say("next: ./studio.sh notify telegram link --start (open the link, press Start)")
        return rc
    if which == "s3":
        values = {"STORAGE_PROVIDER": "s3"}
        for flag, key in (("bucket", "S3_BUCKET"), ("access_key_id", "S3_ACCESS_KEY_ID")):
            v = (getattr(args, flag) or "").strip()
            if v:
                values[key] = v
            elif not envfile.is_set(env, key):
                raise CliError(f"--{flag.replace('_', '-')} is needed", "docs/providers/s3.md")
        if args.endpoint:
            values["S3_ENDPOINT"] = _http_url(args.endpoint, "--endpoint")
        if args.region:
            values["S3_REGION"] = args.region.strip()
        key = read_secret(args, "S3 secret access key")
        return _save(out, path, {"S3_SECRET_ACCESS_KEY": key, **values}, ("S3_SECRET_ACCESS_KEY",))
    raise CliError(f"unknown auth command {which}")


# ---------- voices ----------

def voice_rows(settings) -> list[dict[str, str]]:
    """[{id, name, description}] for the configured TTS provider."""
    from studio import voices
    if voices.provider(settings) == "elevenlabs":
        from studio.providers.tts_elevenlabs import ElevenLabsTTS
        return ElevenLabsTTS((settings.get("tts") or {}).get("elevenlabs") or {}).list_voices()
    rows = []
    for vid, desc in voices.available(settings).items():
        rows.append({"id": vid, "name": vid, "description": desc})
    return rows


def cmd_voices(args, out: Out) -> int:
    from studio import config, voices
    from studio.contracts import ProviderError
    settings = config.load_settings(args.config)
    name = voices.provider(settings)
    try:
        rows = voice_rows(settings)
    except ProviderError as e:
        raise CliError(f"could not list the {name} voices: {e}",
                       "./studio.sh auth elevenlabs" if name == "elevenlabs" else "./studio.sh doctor")
    out.set(provider=name, voices=rows)
    for r in rows:
        out.say("\t".join(" ".join(str(r[k]).split()) for k in ("id", "name", "description")))
    return 0


SAMPLE_TEXT = "Hi! This is how I would sound telling your stories. Short, clear, and easy to follow."
VOICES_DIR = "previews/voices"
DESCRIBE_RANGE = (20, 1000)


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", name) or "voice"


def _elevenlabs(settings, what: str):
    from studio import voices
    name = voices.provider(settings)
    if name != "elevenlabs":
        raise CliError(f"`voices {what}` needs ElevenLabs; the voice provider is {name}",
                       "./studio.sh auth elevenlabs")
    from studio.providers.tts_elevenlabs import ElevenLabsTTS
    return ElevenLabsTTS((settings.get("tts") or {}).get("elevenlabs") or {})


def _provider_error(e, name: str) -> CliError:
    return CliError(f"{name}: {e}", "./studio.sh auth elevenlabs" if name == "elevenlabs" else "./studio.sh doctor")


def cmd_voices_sample(args, out: Out) -> int:
    from pathlib import Path

    from studio import config, voices
    from studio.cli_common import rel
    from studio.contracts import ProviderError
    from studio.providers import make_tts
    settings = config.load_settings(args.config)
    name = voices.provider(settings)
    text = " ".join((args.text if args.text is not None else SAMPLE_TEXT).split())
    if not text:
        raise CliError("--text is empty", "give a sentence to read, or leave --text out")
    try:
        known = {r["id"] for r in voice_rows(settings)}
    except ProviderError as e:
        raise _provider_error(f"could not list the voices: {e}", name)
    unknown = [v for v in args.voice if v not in known]
    if unknown:
        raise CliError(f"unknown {name} voice{'s' if len(unknown) > 1 else ''}: {', '.join(unknown)}",
                       "./studio.sh voices list")
    outdir = Path(args.out)
    samples, tts = [], None
    for v in dict.fromkeys(args.voice):
        f = outdir / f"{_safe(name)}-{_safe(v)}.mp3"
        made = False
        if args.force or not (f.is_file() and f.stat().st_size > 0):
            tts = tts or make_tts(settings)
            try:
                tts.synthesize(text=text, voice=v, speed=1.0, out_path=f)
            except ProviderError as e:
                raise _provider_error(f"could not voice {v}: {e}", name)
            made = True
        samples.append({"voice": v, "file": rel(f)})
        out.say(f"{v}\t{rel(f)}{'' if made else ' (kept)'}")
    out.set(provider=name, samples=samples)
    return 0


def cmd_voices_design(args, out: Out) -> int:
    from pathlib import Path

    from studio import config
    from studio.cli_common import rel
    from studio.contracts import ProviderError
    from studio.providers.tts_elevenlabs import DESIGN_TEXT_RANGE
    desc = " ".join((args.describe or "").split())
    if not DESCRIBE_RANGE[0] <= len(desc) <= DESCRIBE_RANGE[1]:
        raise CliError(f"--describe must be {DESCRIBE_RANGE[0]} to {DESCRIBE_RANGE[1]} characters "
                       f"(it has {len(desc)})", 'e.g. --describe "a warm, calm woman in her forties, '
                       'slow and clear, like a bedtime story"')
    text = " ".join((args.text or "").split()) or None
    if text and not DESIGN_TEXT_RANGE[0] <= len(text) <= DESIGN_TEXT_RANGE[1]:
        raise CliError(f"--text must be {DESIGN_TEXT_RANGE[0]} to {DESIGN_TEXT_RANGE[1]} characters "
                       f"(it has {len(text)})", "leave --text out to let ElevenLabs write the sample")
    tts = _elevenlabs(config.load_settings(args.config), "design")
    try:
        res = tts.design(desc, text)
    except ProviderError as e:
        raise _provider_error(f"could not design the voice: {e}", "elevenlabs")
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    previews = []
    for p in res["previews"]:
        f = outdir / f"design-{_safe(p['id'])}.mp3"
        f.write_bytes(p["audio"])
        secs = round(float(p["seconds"]), 2) if p.get("seconds") is not None else None
        previews.append({"id": p["id"], "file": rel(f), "seconds": secs})
        out.say(f"{p['id']}\t{rel(f)}")
    out.set(text=res["text"], previews=previews)
    return 0


def cmd_voices_save(args, out: Out) -> int:
    from studio import config, voices
    from studio.contracts import ProviderError
    name = " ".join((args.name or "").split())
    desc = " ".join((args.describe or "").split())
    if not name:
        raise CliError("--name is empty", 'e.g. --name "Bedtime narrator"')
    if not DESCRIBE_RANGE[0] <= len(desc) <= DESCRIBE_RANGE[1]:
        raise CliError(f"--describe must be {DESCRIBE_RANGE[0]} to {DESCRIBE_RANGE[1]} characters "
                       f"(it has {len(desc)})", "use the description the voice was designed from")
    tts = _elevenlabs(config.load_settings(args.config), "save")
    try:
        vid = tts.save_design(args.generated_id.strip(), name, desc)
    except ProviderError as e:
        raise _provider_error(f"could not save the voice: {e}", "elevenlabs")
    voices.clear_cache()
    out.set(voice_id=vid, name=name)
    out.say(f"{vid}\t{name}  (use: ./studio.sh channel create <slug> ... --voice {vid} --update)")
    return 0


# ---------- host-only verbs ----------

def cmd_host_only(args, out: Out) -> int:
    raise CliError(f"`{args.cmd}` runs on the host", f"run ./studio.sh {args.cmd} on the host", code=2)


def add_parsers(sub, leaf) -> None:
    p = leaf(sub, "init", cmd_init, "Write .env: generated database password and URL, provider choices",
             "Creates .env (mode 600) or adds the keys it lacks. Existing values are kept and never "
             "printed unless --force. Reports which secrets are still missing and the command for each.")
    p.add_argument("--llm", choices=LLMS, default=None, help="LLM provider (default: what .env has, else claude-code); naming one switches to it")
    p.add_argument("--tts", choices=TTSS, default=None, help="voice provider (default: what .env has, else kokoro); naming one switches to it")
    p.add_argument("--publish", choices=PUBLISHERS, default=None, help="publishing provider (default: what .env has, else none); naming one switches to it")
    p.add_argument("--database-url", help="your own Postgres (direct/session URL); default: bundled Postgres")
    p.add_argument("--force", action="store_true", help="replace the values init manages (the database "
                   "password is kept)")
    p.add_argument("--no-start", action="store_true", help="./studio.sh only: do not run `up` afterwards")
    p.add_argument("--env-file", default=".env", help="the .env file to write")

    auth = sub.add_parser("auth", help="Save secrets in .env (hidden prompt)",
                          description="Save a secret in .env through a hidden prompt (a paste wrapped "
                          "over lines is fine; press Enter after it). Scripts: --from-env VAR.")
    asub = auth.add_subparsers(dest="auth_cmd", required=True, metavar="{claude-code,codex,codex-key,key,claude,openai,elevenlabs,telegram,s3,status,check,unset}")

    def auth_leaf(name, summary, desc):
        a = leaf(asub, name, cmd_auth, summary, desc)
        a.add_argument("--env-file", default=".env", help="the .env file to update")
        if name not in ("status", "check", "unset"):
            a.add_argument("--from-env", metavar="VAR", help="read the secret from this environment "
                           "variable instead of a prompt (scripts, CI)")
        return a

    a = auth_leaf("claude", "Claude subscription token (CLAUDE_CODE_OAUTH_TOKEN), LLM_PROVIDER=claude-code",
                  "The agent workers' own Claude login, needed by channels whose videos a skill makes. "
                  "--create runs your own `claude setup-token` here (one approval in the browser) and saves "
                  "the token it prints, checked first; the setup chat does this once. Without --create, "
                  "paste a token from `claude setup-token` at the hidden prompt.")
    a.add_argument("--create", action="store_true",
                   help="make the token with `claude setup-token` in this terminal and save it (no paste)")
    auth_leaf("key", "Anthropic API key (ANTHROPIC_API_KEY), LLM_PROVIDER=anthropic",
              "Create a key at https://console.anthropic.com/settings/keys. The key is checked with Anthropic "
              "(GET /v1/models) before it is saved; a refused key is not saved (in a terminal it asks again).")
    a = leaf(asub, "claude-code", cmd_auth_claude_code, "Is your own Claude Code login usable here? (host)",
             "Runs on your computer: one tiny `claude -p` with your own login. reel-studio never reads or "
             "stores a Claude token. With LLM_PROVIDER=claude-code, ./studio.sh up then runs the stack's "
             'Claude jobs through Claude Code on this computer. --json: {"signed_in", "detail", "fix"}.')
    leaf(asub, "codex", cmd_auth_codex, "Is your own Codex login usable here? (host)",
         "Runs `codex login status` on your computer. With LLM_PROVIDER=codex, ./studio.sh up runs the "
         "stack's LLM jobs through Codex on this computer (the bridge). Agent workers need CODEX_API_KEY "
         'in .env. --json: {"signed_in", "detail", "fix"}.')
    auth_leaf("codex-key", "Codex API key for the agent workers (CODEX_API_KEY), LLM_PROVIDER=codex",
              "Skill channels on Codex: the agent workers run `codex` in their container and sign in with this "
              "key (create one at https://platform.openai.com/api-keys). LLM jobs use your own `codex login`.")
    a = auth_leaf("openai", "OpenAI-compatible voice key (OPENAI_API_KEY), TTS_PROVIDER=openai",
                  "Any OpenAI-compatible speech API (docs/providers/tts.md).")
    a.add_argument("--base-url", help="API base URL (default https://api.openai.com/v1)")
    a = auth_leaf("elevenlabs", "ElevenLabs voice key (ELEVENLABS_API_KEY), TTS_PROVIDER=elevenlabs",
                  "For Hebrew and other languages Kokoro does not speak (docs/providers/tts.md). "
                  "Costs are billed by ElevenLabs to your account.")
    a.add_argument("--base-url", help="API host (default https://api.elevenlabs.io; regional hosts work)")
    a.add_argument("--model", help="model id (default eleven_v3, the text-to-speech model with Hebrew)")
    a.add_argument("--language", help="ISO 639-1 language code sent with each request, e.g. he")
    a = auth_leaf("telegram", "Telegram bot token (hidden); then `notify telegram link` finds your chat",
                  "Create a bot with @BotFather (/newbot) and paste its token. Then run "
                  "./studio.sh notify telegram link --start and press Start: no chat id to copy.")
    a.add_argument("--chat-id", help="optional: your Telegram chat id, if you already know it")
    a = auth_leaf("s3", "S3 secret key (hidden), bucket and key id, STORAGE_PROVIDER=s3",
                  "Any S3-compatible bucket (docs/providers/s3.md).")
    a.add_argument("--bucket", help="bucket name")
    a.add_argument("--access-key-id", help="access key id")
    a.add_argument("--endpoint", help="endpoint URL (empty for AWS)")
    a.add_argument("--region", help="region (empty = auto)")
    auth_leaf("status", "Which secrets are set (booleans only) and what is still missing",
              "Never prints a secret value.")
    a = auth_leaf("check", "Ask the provider whether the saved key works (never prints it)",
                  "Exit 0: accepted. Exit 3: missing or rejected. Exit 4: could not be checked now "
                  "(network, busy). setup.sh uses it to fall back to Kokoro on a bad ElevenLabs key.")
    a.add_argument("provider", choices=("elevenlabs", "anthropic"), help="the provider whose key to check")
    a = auth_leaf("unset", "Remove a provider's key from .env",
                  "Blanks the key's line; the provider choice is changed with ./studio.sh init --force.")
    a.add_argument("provider", choices=tuple(UNSET_KEYS), help="the provider whose key to remove")

    vo = sub.add_parser("voices", help="Voices of the configured TTS provider")
    vsub = vo.add_subparsers(dest="voices_cmd", required=True, metavar="{list,sample,design,save}")
    leaf(vsub, "list", cmd_voices, "List the voices of the configured TTS provider (for voice.name)",
         "One line per voice: <id>TAB<name>TAB<description>. Kokoro and OpenAI lists are built in; "
         "ElevenLabs lists the account's voices (needs ELEVENLABS_API_KEY). --json: "
         '{"provider": ..., "voices": [{"id", "name", "description"}]}.')
    p = leaf(vsub, "sample", cmd_voices_sample, "Voice a short sample per voice (MP3s to listen to)",
             f"Writes <provider>-<voice>.mp3 into --out (default {VOICES_DIR}) with the configured TTS "
             "provider; a sample already there is kept unless --force. Each voice must be in `voices list`. "
             '--json: {"provider": ..., "samples": [{"voice", "file"}]}.')
    p.add_argument("voice", nargs="+", help="voice ids from ./studio.sh voices list")
    p.add_argument("--text", help="what the sample says (default: a short hello; write numbers in words)")
    p.add_argument("--out", default=VOICES_DIR, help=f"folder for the MP3s (default {VOICES_DIR})")
    p.add_argument("--force", action="store_true", help="voice the sample again even if the file exists")
    p = leaf(vsub, "design", cmd_voices_design, "ElevenLabs only: design new voices from a description",
             f"Text to voice design: ElevenLabs makes a few voices that fit --describe "
             f"({DESCRIBE_RANGE[0]} to {DESCRIBE_RANGE[1]} characters) and each reads --text (100 to 1000 "
             "characters; default: ElevenLabs writes one). Writes design-<id>.mp3 per preview into --out. "
             "Keep one with `voices save`. Costs ElevenLabs credits. "
             '--json: {"text": ..., "previews": [{"id", "file", "seconds"}]}.')
    p.add_argument("--describe", required=True, help="the voice in words: age, gender, accent, tone, pace")
    p.add_argument("--text", help="what the previews say (100 to 1000 characters)")
    p.add_argument("--out", default=VOICES_DIR, help=f"folder for the MP3s (default {VOICES_DIR})")
    p = leaf(vsub, "save", cmd_voices_save, "ElevenLabs only: keep a designed voice on the account",
             "Saves a preview from `voices design` as an account voice and prints its voice id, which "
             "works as `channel create --voice <voice_id>`. "
             '--json: {"voice_id": ..., "name": ...}.')
    p.add_argument("generated_id", metavar="GENERATED_ID", help="a preview id from `voices design`")
    p.add_argument("--name", required=True, help="the voice's name on the account")
    p.add_argument("--describe", required=True, help="the description the voice was designed from")

    leaf(sub, "up", cmd_host_only, "Host only: build and start the stack, wait for doctor",
         "docker compose up -d --build, then waits until `doctor` passes (up to 5 minutes).")
    leaf(sub, "down", cmd_host_only, "Host only: stop the stack (keeps volumes)", "docker compose down.")
    leaf(sub, "report", cmd_host_only, "Host only: a support report to send when something doesn't work",
         "Writes .setup-logs/report-<time>.txt and prints it: this computer, its tools, whether Claude "
         "Code answers, and the end of every reel-studio log. Never reads .env; tokens and passwords "
         "are hidden.")
    leaf(sub, "detect", cmd_host_only, "Host only: what this machine has (Docker, Compose, RAM, claude, .env)",
         "Reports docker present/running, compose version, RAM GB, CPUs, `claude` on PATH, .env "
         "exists, image built, stack running.")
