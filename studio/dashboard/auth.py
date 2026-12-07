"""The dashboard's own login: email and password, for its public address (`./studio.sh tunnel dashboard`).

Once an account exists every request needs a session, on this computer (localhost) and on the public
address (DASHBOARD_PUBLIC_URL) alike: the login page (/login) checks the email and password and sets an
HttpOnly, SameSite cookie (`rs_session`, Secure on the public address). A session lasts 24 hours from
sign-in. Only the sha256 of the cookie value is stored. The setup chat shares the cookie
(studio/onboard/signin.py).

Passwords: scrypt (n=2**14, r=8, p=1, 16-byte salt), compared in constant time. At least 10 characters.
Failed logins: after 5 in 15 minutes from one address, or for one email, more tries wait 15 minutes.

Accounts: the first one is made in the setup chat, before anything else (held as a hash in
.studio-account until `./studio.sh up` imports it), or in the browser on this computer
(http://localhost:4020/login, only while there are none); the others with `./studio.sh users add <email>`
(hidden password prompt).
Tables: migrations/011_dashboard_users.sql.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import urlparse

COOKIE = "rs_session"
SESSION_HOURS = 24          # counted from sign-in, not from the last visit
MIN_PASSWORD = 10
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,63}$")
N, R, P = 2 ** 14, 8, 1
MAX_FAILS, WINDOW = 5, 15 * 60


class AuthError(ValueError):
    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


def public_host(env: Optional[dict[str, str]] = None) -> str:
    """The dashboard's public hostname (DASHBOARD_PUBLIC_URL, https only), else ""."""
    env = os.environ if env is None else env
    url = (env.get("DASHBOARD_PUBLIC_URL") or "").strip()
    return (urlparse(url).hostname or "").lower() if url.lower().startswith("https://") else ""


def email_ok(email: str) -> str:
    e = (email or "").strip().lower()
    if not EMAIL_RE.match(e):
        raise AuthError(f"{email!r} is not an email address", "e.g. you@example.com")
    return e


def password_ok(password: str) -> str:
    if len(password or "") < MIN_PASSWORD:
        raise AuthError(f"the password needs at least {MIN_PASSWORD} characters")
    if len(password) > 1024:
        raise AuthError("the password is too long")
    return password


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, dklen=32, maxmem=64 * 1024 * 1024)
    return f"scrypt${N}${R}${P}${salt.hex()}${h.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, want = stored.split("$")
        if kind != "scrypt":
            return False
        got = hashlib.scrypt((password or "").encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(want) // 2, maxmem=64 * 1024 * 1024)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got.hex(), want)


# a stored hash to compare against when the email is unknown, so both cases take the same time
_DUMMY = hash_password(secrets.token_hex(16))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------- accounts (a psycopg connection with dict rows) ----------

def count(conn) -> int:
    return conn.execute("select count(*) as n from dashboard_users").fetchone()["n"]


def list_users(conn) -> list[dict[str, Any]]:
    return list(conn.execute("select email, created_at, last_login_at from dashboard_users order by created_at"))


def add_user(conn, email: str, password: str) -> str:
    email, password = email_ok(email), password_ok(password)
    if conn.execute("select 1 from dashboard_users where email = %s", (email,)).fetchone():
        raise AuthError(f"{email} already has an account", f"./studio.sh users password {email}")
    conn.execute("insert into dashboard_users (email, password_hash) values (%s, %s)", (email, hash_password(password)))
    return email


def set_password(conn, email: str, password: str) -> str:
    email, password = email_ok(email), password_ok(password)
    cur = conn.execute("update dashboard_users set password_hash = %s where email = %s", (hash_password(password), email))
    if cur.rowcount == 0:
        raise AuthError(f"no account for {email}", f"./studio.sh users add {email}")
    conn.execute("delete from dashboard_sessions where email = %s", (email,))   # signed out everywhere
    return email


def remove_user(conn, email: str) -> bool:
    email = (email or "").strip().lower()
    return conn.execute("delete from dashboard_users where email = %s", (email,)).rowcount > 0


def first_user(conn, email: str, password: str) -> str:
    """The first account (the browser on this computer). Refused once any account exists."""
    with conn.transaction():
        conn.execute("lock table dashboard_users in exclusive mode")
        if count(conn):
            raise AuthError("the first account is already made", "sign in, or ask its owner to add you")
        return add_user(conn, email, password)


# ---------- the account made in the setup chat, before the database runs ----------
# The setup chat asks for it first, while the studio isn't running yet: the host keeps only the email
# and the scrypt hash in HELD (mode 600, gitignored), and `./studio.sh up` hands it to `users import`.

HELD = ".studio-account"


def new_session() -> tuple[str, dict[str, Any]]:
    """A cookie value and what is kept of it: its hash and when it ends (epoch seconds)."""
    token = secrets.token_urlsafe(32)
    return token, {"token_hash": token_hash(token), "expires_at": int(time.time()) + SESSION_HOURS * 3600}


def write_private(path, data: dict[str, Any]) -> None:
    """Write JSON only this user can read (mode 600), all at once."""
    import json
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def hold(root, email: str, password: str) -> str:
    """Keep the first account for `up` to import: the email and the hash, never the password."""
    from pathlib import Path
    email, password = email_ok(email), password_ok(password)
    write_private(Path(root) / HELD, {"email": email, "password_hash": hash_password(password)})
    return email


def import_held(conn, data: dict[str, Any]) -> tuple[str, bool]:
    """Add the held account, or give an existing one this password. (email, added). The setup chat's
    sessions in it (`sessions`: token hashes) go along, so that browser stays signed in."""
    email = email_ok(str(data.get("email") or ""))
    h = str(data.get("password_hash") or "")
    if not re.fullmatch(r"scrypt\$\d+\$\d+\$\d+\$[0-9a-f]{32}\$[0-9a-f]{64}", h):
        raise AuthError("the held account has no valid password hash", "make the account again in the setup chat")
    with conn.transaction():
        cur = conn.execute("update dashboard_users set password_hash = %s where email = %s", (h, email))
        added = not cur.rowcount
        if added:
            conn.execute("insert into dashboard_users (email, password_hash) values (%s, %s)", (email, h))
        else:
            conn.execute("delete from dashboard_sessions where email = %s", (email,))
        _import_sessions(conn, email, data.get("sessions"))
    return email, added


def _import_sessions(conn, email: str, sessions: Any) -> None:
    for s in sessions if isinstance(sessions, list) else []:
        if not isinstance(s, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(s.get("token_hash") or "")):
            continue
        left = min(int(s.get("expires_at") or 0) - int(time.time()), SESSION_HOURS * 3600)   # never longer
        if left > 0:
            conn.execute("insert into dashboard_sessions (token_hash, email, expires_at) "
                         "values (%s, %s, now() + make_interval(secs => %s)) on conflict (token_hash) do nothing",
                         (s["token_hash"], email, left))


# ---------- sign in / sessions ----------

class Limiter:
    """Failed logins per key (an address or an email) in the last WINDOW seconds."""

    def __init__(self, now: Callable[[], float] = time.monotonic):
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._now = now

    def blocked(self, *keys: str) -> bool:
        cut = self._now() - WINDOW
        with self._lock:
            return any(len([t for t in self._fails.get(k, []) if t > cut]) >= MAX_FAILS for k in keys if k)

    def fail(self, *keys: str) -> None:
        cut = self._now() - WINDOW
        with self._lock:
            for k in keys:
                if k:
                    self._fails[k] = [t for t in self._fails.get(k, []) if t > cut] + [self._now()]
            if len(self._fails) > 10000:   # bounded memory
                self._fails = {k: v for k, v in self._fails.items() if v and v[-1] > cut}

    def clear(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


def sign_in(conn, email: str, password: str) -> Optional[str]:
    """A new session token when the email and password match, else None."""
    email = (email or "").strip().lower()
    row = conn.execute("select password_hash from dashboard_users where email = %s", (email,)).fetchone()
    if not check_password(password, row["password_hash"] if row else _DUMMY) or not row:
        return None
    token = secrets.token_urlsafe(32)
    conn.execute("insert into dashboard_sessions (token_hash, email, expires_at) "
                 "values (%s, %s, now() + make_interval(hours => %s))", (token_hash(token), email, SESSION_HOURS))
    conn.execute("update dashboard_users set last_login_at = now() where email = %s", (email,))
    conn.execute("delete from dashboard_sessions where expires_at < now()")
    return token


def session(conn, token: str) -> Optional[tuple[str, float]]:
    """(email, seconds left) of a live session, else None. The age check also ends sessions made with
    a longer life than today's."""
    if not token or len(token) > 200:
        return None
    row = conn.execute(
        "select email, extract(epoch from least(expires_at, created_at + make_interval(hours => %s)) - now()) "
        "as left_s from dashboard_sessions where token_hash = %s", (SESSION_HOURS, token_hash(token))).fetchone()
    return (row["email"], float(row["left_s"])) if row and row["left_s"] > 0 else None


def session_email(conn, token: str) -> Optional[str]:
    found = session(conn, token)
    return found[0] if found else None


def sign_out(conn, token: str) -> None:
    if token:
        conn.execute("delete from dashboard_sessions where token_hash = %s", (token_hash(token),))


def cookie(token: str, max_age: int = SESSION_HOURS * 3600, secure: bool = True) -> str:
    """`secure=False` only for http://localhost (Safari drops a Secure cookie there). Cookies ignore the
    port, so one sign-in covers the dashboard and the setup chat on the same host name."""
    return f"{COOKIE}={token}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax" + ("; Secure" if secure else "")


def token_from(cookie_header: str) -> str:
    m = re.search(rf"(?:^|;\s*){COOKIE}=([A-Za-z0-9_\-]{{20,200}})", cookie_header or "")
    return m.group(1) if m else ""
