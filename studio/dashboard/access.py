"""Cloudflare Access in front of the dashboard (stdlib only).

The dashboard has no login of its own. To open it on a domain (`./studio.sh tunnel dashboard`), a
Cloudflare Access application guards that hostname: Cloudflare signs the user in (an email code, Google,
...) and adds a signed token, the `Cf-Access-Jwt-Assertion` header, to every request it lets through.
This module checks that token here too, so a request on the public hostname without a valid one is
refused even if the Access application is missing or misconfigured.

Settings (.env, written by `tunnel dashboard`):
    DASHBOARD_PUBLIC_URL   https://app.yourdomain.com   the dashboard's public address
    CF_ACCESS_TEAM         yourteam.cloudflareaccess.com the Zero Trust team domain
    CF_ACCESS_AUD          the Access application's Audience (AUD) tag
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
import urllib.request
from typing import Any, Callable, Optional
from urllib.parse import urlparse

# DER prefix of a SHA-256 DigestInfo (RFC 8017 9.2): what an RS256 signature wraps around the hash
_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")
CERTS_TTL = 3600.0
LEEWAY = 60  # seconds of clock skew allowed on exp / nbf


def _b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _int(s: str) -> int:
    return int.from_bytes(_b64(s), "big")


def team_domain(value: str) -> str:
    """yourteam / yourteam.cloudflareaccess.com / https://yourteam.cloudflareaccess.com → the host."""
    v = (value or "").strip().lower()
    if "://" in v:
        v = urlparse(v).hostname or ""
    v = v.split("/")[0]
    if v and "." not in v:
        v += ".cloudflareaccess.com"
    return v


def public_host(env: Optional[dict[str, str]] = None) -> str:
    """The dashboard's public hostname when Access is configured, else "". Both are needed: a public
    address without Access must never open the dashboard."""
    env = os.environ if env is None else env
    url = (env.get("DASHBOARD_PUBLIC_URL") or "").strip()
    if not (url.lower().startswith("https://") and env.get("CF_ACCESS_TEAM") and env.get("CF_ACCESS_AUD")):
        return ""
    return (urlparse(url).hostname or "").lower()


def rs256_ok(signing_input: bytes, sig: bytes, n: int, e: int) -> bool:
    """RSASSA-PKCS1-v1_5 with SHA-256 (RFC 8017 8.2.2), with the public key (n, e)."""
    k = (n.bit_length() + 7) // 8
    if len(sig) != k:
        return False
    s = int.from_bytes(sig, "big")
    if s >= n:
        return False
    em = pow(s, e, n).to_bytes(k, "big")
    t = _SHA256_PREFIX + hashlib.sha256(signing_input).digest()
    if k < len(t) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return em == expected


class Verifier:
    """Checks Cf-Access-Jwt-Assertion tokens for one team and one application (AUD)."""

    def __init__(self, team: str, aud: str, fetch: Optional[Callable[[str], bytes]] = None,
                 now: Callable[[], float] = time.time):
        self.team = team_domain(team)
        self.aud = aud.strip()
        self.issuer = f"https://{self.team}"
        self._fetch = fetch or _fetch
        self._now = now
        self._keys: dict[str, tuple[int, int]] = {}
        self._loaded = 0.0
        self._lock = threading.Lock()

    def _load(self, force: bool = False) -> None:
        with self._lock:
            if not force and self._keys and self._now() - self._loaded < CERTS_TTL:
                return
            data = json.loads(self._fetch(f"{self.issuer}/cdn-cgi/access/certs"))
            keys = {}
            for k in data.get("keys") or []:
                if k.get("kty") == "RSA" and k.get("kid") and k.get("n") and k.get("e"):
                    keys[k["kid"]] = (_int(k["n"]), _int(k["e"]))
            self._keys, self._loaded = keys, self._now()

    def claims(self, token: str) -> Optional[dict[str, Any]]:
        """The token's claims when it is valid for this application, else None."""
        try:
            h64, p64, s64 = (token or "").strip().split(".")
            header, claims = json.loads(_b64(h64)), json.loads(_b64(p64))
            sig = _b64(s64)
        except (ValueError, TypeError):
            return None
        if header.get("alg") != "RS256" or not isinstance(claims, dict):
            return None
        kid = header.get("kid")
        try:
            self._load()
            if kid not in self._keys:   # Cloudflare rotates its keys: fetch once more
                self._load(force=True)
        except Exception:  # noqa: BLE001 - no keys means no entry, never an open door
            return None
        key = self._keys.get(kid)
        if not key or not rs256_ok(f"{h64}.{p64}".encode(), sig, *key):
            return None
        aud = claims.get("aud")
        auds = aud if isinstance(aud, list) else [aud]
        now = self._now()
        if self.aud not in auds or claims.get("iss") != self.issuer:
            return None
        if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] + LEEWAY < now:
            return None
        if isinstance(claims.get("nbf"), (int, float)) and claims["nbf"] - LEEWAY > now:
            return None
        return claims


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "reel-studio-dashboard"})
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 - https to the team domain
        return r.read(256 * 1024)


_verifier: Optional[Verifier] = None
_verifier_key: tuple[str, str] = ("", "")


def verifier(env: Optional[dict[str, str]] = None) -> Optional[Verifier]:
    """The process-wide verifier for the configured team and AUD (None when Access is not set)."""
    global _verifier, _verifier_key
    env = os.environ if env is None else env
    team, aud = env.get("CF_ACCESS_TEAM") or "", env.get("CF_ACCESS_AUD") or ""
    if not (team and aud):
        return None
    if _verifier is None or _verifier_key != (team, aud):
        _verifier, _verifier_key = Verifier(team, aud), (team, aud)
    return _verifier
