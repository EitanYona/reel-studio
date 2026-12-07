"""Who may use the setup chat: the studio account, the same sign-in as the dashboard.

The chat shares the dashboard's cookie (`rs_session`; cookies ignore the port), so one sign-in covers
both for 24 hours. Who knows the account depends on how far setup is:

  .studio-account   the account made here, until `./studio.sh up` saves it in the database. Its
                    sessions (token hashes only) are kept in it and go along (auth.import_held).
  the dashboard     once this folder's stack runs: the chat asks it, signs in and out through it.
  .studio-signin    hashes of the sessions seen here, so a stopped stack doesn't sign you out. With no
                    session and the stack stopped, signing in needs `./studio.sh up` first.

With no account anywhere the chat is open, and its first screen makes one."""
from __future__ import annotations

import http.client
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit

from studio.dashboard import auth
from studio.onboard import actions

SEEN = ".studio-signin"
OFFLINE = "your studio isn't running, so I can't check the password"
OFFLINE_HINT = "start it with ./studio.sh up, then try again"
UP_CACHE = 10.0


class SignInError(Exception):
    def __init__(self, code: int, message: str, hint: str = ""):
        super().__init__(message)
        self.code, self.hint = code, hint


def running_dashboard(root: Path) -> Callable[[], Optional[str]]:
    """The address of THIS folder's dashboard while it runs (never another install's on the same port)."""
    cache: Dict[str, Any] = {"at": -UP_CACHE, "url": None}

    def url() -> Optional[str]:
        if time.monotonic() - cache["at"] >= UP_CACHE:
            try:
                up = subprocess.run(["docker", "compose", "ps", "--status", "running", "-q", "dashboard"],
                                    cwd=root, capture_output=True, text=True, timeout=20)
                running = up.returncode == 0 and bool(up.stdout.strip())
            except (OSError, subprocess.SubprocessError):
                running = False
            cache.update(at=time.monotonic(), url="http://127.0.0.1:%s" % actions.dashboard_port(root)
                         if running else None)
        return cache["url"]
    return url


def _read(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class Gate:
    def __init__(self, root: Path, dashboard: Callable[[], Optional[str]]):
        self.root = Path(root)
        self.dashboard = dashboard
        self.limiter = auth.Limiter()
        self._lock = threading.Lock()

    # ---------- what is known ----------

    def _held(self) -> Dict[str, Any]:
        return _read(self.root / auth.HELD)

    def _seen(self) -> Dict[str, Any]:
        now = time.time()
        return {k: v for k, v in _read(self.root / SEEN).items()
                if isinstance(v, dict) and v.get("expires_at", 0) > now}

    def _remember(self, digest: str, email: str, expires_at: float) -> None:
        with self._lock:
            seen = self._seen()
            if digest not in seen:
                seen[digest] = {"email": email, "expires_at": int(expires_at)}
                auth.write_private(self.root / SEEN, seen)

    def _forget(self, digest: str) -> None:
        with self._lock:
            seen = self._seen()
            if seen.pop(digest, None) is not None:
                auth.write_private(self.root / SEEN, seen)
            held = self._held()
            left = [s for s in held.get("sessions") or [] if s.get("token_hash") != digest]
            if len(left) != len(held.get("sessions") or []):
                auth.write_private(self.root / auth.HELD, {**held, "sessions": left})

    def _ask(self, method: str, path: str, body: Any = None, token: str = "") -> Optional[Tuple[int, Any, str]]:
        """(status, JSON, Set-Cookie) from this folder's running dashboard, else None."""
        url = self.dashboard()
        if not url:
            return None
        at = urlsplit(url)
        headers = {"Host": "localhost:%s" % at.port, "Content-Type": "application/json"}
        if token:
            headers["Cookie"] = f"{auth.COOKIE}={token}"
        try:
            c = http.client.HTTPConnection(at.hostname, at.port, timeout=10)
            try:
                c.request(method, path, body=None if body is None else json.dumps(body).encode(), headers=headers)
                r = c.getresponse()
                return r.status, json.loads(r.read() or b"{}"), r.getheader("Set-Cookie") or ""
            finally:
                c.close()
        except (OSError, ValueError, http.client.HTTPException):
            return None

    def waiting(self) -> bool:
        """Is the account still only on this computer (not in the studio's database yet)?"""
        return bool(self._held())

    def state(self, token: str) -> Dict[str, Any]:
        """{"account": is there one, "signed_in": does this cookie hold, "email": whose, if known}."""
        digest = auth.token_hash(token) if token else ""
        held = self._held()
        if digest and any(s.get("token_hash") == digest and s.get("expires_at", 0) > time.time()
                          for s in held.get("sessions") or []):
            return {"account": True, "signed_in": True, "email": held.get("email")}
        got = self._ask("GET", "/auth/state", token=token)
        if got and got[0] == 200:
            data = got[1]
            if data.get("signed_in"):
                left = min(data.get("expires_in") or 0, auth.SESSION_HOURS * 3600)
                self._remember(digest, data.get("email") or "", time.time() + left)
                return {"account": True, "signed_in": True, "email": data.get("email")}
            if data.get("users"):
                if digest:
                    self._forget(digest)       # signed out, reset or expired there
                return {"account": True, "signed_in": False, "email": None}
            return {"account": bool(held), "signed_in": False, "email": None}
        seen = self._seen()
        if digest in seen:
            return {"account": True, "signed_in": True, "email": seen[digest].get("email") or None}
        # stopped: a studio that was set up before has its account in the database, out of reach
        account = bool(held or seen or self._set_up_before())
        return {"account": account, "signed_in": False, "email": None}

    def _set_up_before(self) -> bool:
        """As studio.sh's onboarded_before: the marker, or a channel other than the shipped demo."""
        return (self.root / ".setup-done").exists() or any(
            f.parent.name != "demo" for f in self.root.glob("channels/*/channel.yaml"))

    # ---------- sign in / out ----------

    def sign_in(self, email: str, password: str) -> str:
        """The new cookie value, or SignInError."""
        email = (email or "").strip().lower()
        held = self._held()
        if held.get("email") == email and held.get("password_hash"):
            key = "email:" + email
            if self.limiter.blocked(key):
                raise SignInError(429, "too many tries: wait 15 minutes and try again")
            if not auth.check_password(password, held["password_hash"]):
                self.limiter.fail(key)
                raise SignInError(401, "wrong email or password")
            self.limiter.clear(key)
            token, session = auth.new_session()
            with self._lock:
                live = [s for s in held.get("sessions") or [] if s.get("expires_at", 0) > time.time()]
                auth.write_private(self.root / auth.HELD, {**held, "sessions": live[-9:] + [session]})
            self._remember(session["token_hash"], email, session["expires_at"])
            return token
        got = self._ask("POST", "/auth/login", {"email": email, "password": password})
        if got is None:
            if held.get("password_hash"):    # the only account known is the one kept here, and it isn't this
                raise SignInError(401, "wrong email or password")
            raise SignInError(503, OFFLINE, OFFLINE_HINT)
        code, data, cookie = got
        token = auth.token_from(cookie.split(";")[0])
        if code != 200 or not token:
            raise SignInError(code if code != 200 else 502, data.get("error") or "that didn't work", data.get("hint", ""))
        self._remember(auth.token_hash(token), email, time.time() + auth.SESSION_HOURS * 3600)
        return token

    def sign_out(self, token: str) -> None:
        if not token:
            return
        self._ask("POST", "/auth/logout", {}, token=token)
        self._forget(auth.token_hash(token))
