"""Direct Connect: reel-studio signs in to YouTube, Facebook Pages, Instagram and TikTok itself and
posts there itself (docs/providers/direct.md).

Each user brings their own developer app per platform (`./studio.sh auth youtube-app`, `meta-app`,
`tiktok-app`). Sign-in runs through the dashboard's /oauth/<app>/callback (or a pasted redirect URL),
tokens go into the encrypted token store, never into the database or a page.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
from typing import Any

import httpx

PLATFORMS = ("youtube", "facebook", "instagram", "tiktok")
# platform -> developer app it signs in with (facebook and instagram share one Meta app and sign-in)
APP_OF = {"youtube": "youtube", "facebook": "meta", "instagram": "meta", "tiktok": "tiktok"}
APP_KEYS = {"youtube": ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"),
            "meta": ("META_APP_ID", "META_APP_SECRET"),
            "tiktok": ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET")}
DEFAULT_BASE = "http://localhost:4020"     # the dashboard; Meta accepts http only for localhost
TIMEOUT = httpx.Timeout(600.0, connect=15.0)


class ConnectError(Exception):
    """A sign-in problem the user can act on. kind: cancelled | personal_instagram | no_page |
    permission_missing | already_connected | wrong_account | no_app | expired | bad_state | platform."""

    def __init__(self, kind: str, message: str, hint: str = ""):
        super().__init__(message)
        self.kind, self.hint = kind, hint

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "error": str(self), "hint": self.hint}


class AccountExpired(Exception):
    """The platform refused the account's token and a refresh did not help: sign in again."""


class TargetError(Exception):
    """One platform refused one post. message = the platform's words. retry_at: try this step again
    then (quota, daily limits) instead of failing."""

    def __init__(self, message: str, retryable: bool = False, retry_at=None):
        super().__init__(message)
        self.retryable, self.retry_at = retryable, retry_at


# Analytics permissions on Meta and TikTok are asked at sign-in only once the owner has added them to
# their app (`studio analytics access meta|tiktok --on`): both refuse the whole sign-in for a permission
# the app doesn't have. Google doesn't, so YouTube always asks.
ANALYTICS_KEYS = {"meta": "META_ANALYTICS", "tiktok": "TIKTOK_ANALYTICS"}


def analytics_on(app: str, env: dict[str, str] | None = None) -> bool:
    if app not in ANALYTICS_KEYS:
        return True
    env = os.environ if env is None else env
    return str(env.get(ANALYTICS_KEYS[app]) or "").strip().lower() in ("1", "on", "true", "yes")


def app_creds(app: str, env: dict[str, str] | None = None) -> tuple[str, str]:
    env = os.environ if env is None else env
    cid, secret = (str(env.get(k) or "").strip() for k in APP_KEYS[app])
    if not cid or not secret:
        err = ConnectError("no_app", f"no {app} developer app saved",
                           f"./studio.sh auth {app}-app (docs/providers/direct.md#{app})")
        err.app = app          # the dashboard shows that app's setup steps
        raise err
    return cid, secret


def base_url(settings: dict[str, Any] | None = None) -> str:
    """Where the platforms send the browser back: dashboard.public_url, DASHBOARD_PUBLIC_URL, else
    http://localhost:4020. Register <base>/oauth/<app>/callback in each developer app."""
    conf = (settings or {}).get("dashboard") or {}
    url = conf.get("public_url") or os.environ.get("DASHBOARD_PUBLIC_URL") or DEFAULT_BASE
    return str(url).rstrip("/")


TUNNEL_APPS = ("youtube", "meta", "tiktok")   # none accept a localhost redirect in practice (owner, 2026-12-05)


def tunnel_url(settings: dict[str, Any] | None = None, env: dict[str, str] | None = None) -> str:
    """The public https address of the sign-in port (4021), set by `./studio.sh tunnel set`
    (SIGNIN_PUBLIC_URL), else an https DASHBOARD_PUBLIC_URL / dashboard.public_url. "" when none."""
    env = os.environ if env is None else env
    conf = (settings or {}).get("dashboard") or {}
    for url in (env.get("SIGNIN_PUBLIC_URL"), conf.get("public_url"), env.get("DASHBOARD_PUBLIC_URL")):
        if url and str(url).lower().startswith("https://"):
            return str(url).rstrip("/")
    return ""


def redirect_uri(app: str, settings: dict[str, Any] | None = None, env: dict[str, str] | None = None) -> str:
    """Where the platform sends the browser back: the tunnel's public https address (the sign-in port,
    4021). The platforms don't accept a localhost redirect, so without a tunnel this raises no_tunnel."""
    if app in TUNNEL_APPS:
        url = tunnel_url(settings, env)
        if not url:
            err = ConnectError("no_tunnel", "the sign-in needs a public https address (a tunnel) first",
                               "./studio.sh tunnel set https://<your-address> (docs/providers/direct.md#tunnel)")
            err.app = app
            raise err
        return f"{url}/oauth/{app}/callback"
    return f"{base_url(settings)}/oauth/{app}/callback"


def pkce_pair(hex_challenge: bool = False) -> tuple[str, str]:
    """(verifier, S256 challenge). RFC 7636 uses base64url; TikTok's desktop doc asks for hex."""
    verifier = secrets.token_urlsafe(48)[:64]
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = digest.hex() if hex_challenge else base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return verifier, challenge


def new_state() -> str:
    return secrets.token_hex(24)   # hex: never starts with '-', so it is safe as a CLI argument


def http_client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, follow_redirects=False)
