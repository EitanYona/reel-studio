"""Encrypted token store: one file per account in secrets/accounts/<ref>.json, mode 0600.

The key is ACCOUNTS_KEY (32 random bytes, urlsafe base64) from .env; `auth youtube-app` and the
other app commands generate it the first time. The folder and the key belong together: a backup
needs both (docs/providers/direct.md).

The image has no `cryptography` package, so this uses the standard library only: encrypt-then-MAC
with keys derived from ACCOUNTS_KEY (HKDF-SHA256), a keystream from HMAC-SHA256 in counter mode
over a random 16-byte nonce, and an HMAC-SHA256 tag over version, nonce and ciphertext. A file that
was changed or written with another key does not open (TokenStoreError).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Any

VERSION = b"rs1"
_REF = re.compile(r"^[a-z0-9][a-z0-9_-]{2,80}$")


class TokenStoreError(Exception):
    pass


def new_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def default_dir() -> Path:
    """ACCOUNTS_DIR, else secrets/accounts under the stack's data volume (STORAGE_PATH), else ./secrets."""
    if os.environ.get("ACCOUNTS_DIR"):
        return Path(os.environ["ACCOUNTS_DIR"])
    base = os.environ.get("STORAGE_PATH")
    return Path(base) / "secrets" / "accounts" if base else Path("secrets") / "accounts"


def _hkdf(key: bytes, info: bytes) -> bytes:
    prk = hmac.new(b"reel-studio accounts", key, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < n:
        out += hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:n])


class TokenStore:
    def __init__(self, key: str | None = None, folder: str | Path | None = None):
        raw = key if key is not None else os.environ.get("ACCOUNTS_KEY", "")
        if not raw or not raw.strip():
            raise TokenStoreError("ACCOUNTS_KEY is not set")
        try:
            k = base64.urlsafe_b64decode(raw.strip() + "=" * (-len(raw.strip()) % 4))
        except (ValueError, TypeError):
            raise TokenStoreError("ACCOUNTS_KEY is not valid base64") from None
        if len(k) < 32:
            raise TokenStoreError("ACCOUNTS_KEY is too short (32 bytes, urlsafe base64)")
        self._enc, self._mac = _hkdf(k, b"enc"), _hkdf(k, b"mac")
        self.dir = Path(folder) if folder is not None else default_dir()

    def _path(self, ref: str) -> Path:
        if not _REF.match(ref):
            raise TokenStoreError(f"bad token ref {ref!r}")
        return self.dir / f"{ref}.json"

    def seal(self, data: dict[str, Any]) -> dict[str, str]:
        plain = json.dumps(data, separators=(",", ":")).encode()
        nonce = secrets.token_bytes(16)
        ct = bytes(a ^ b for a, b in zip(plain, _stream(self._enc, nonce, len(plain))))
        tag = hmac.new(self._mac, VERSION + nonce + ct, hashlib.sha256).digest()
        b64 = lambda b: base64.urlsafe_b64encode(b).decode()  # noqa: E731
        return {"v": VERSION.decode(), "nonce": b64(nonce), "data": b64(ct), "tag": b64(tag)}

    def open(self, box: dict[str, str]) -> dict[str, Any]:
        try:
            nonce, ct, tag = (base64.urlsafe_b64decode(box[k]) for k in ("nonce", "data", "tag"))
        except (KeyError, ValueError, TypeError):
            raise TokenStoreError("token file is damaged") from None
        want = hmac.new(self._mac, VERSION + nonce + ct, hashlib.sha256).digest()
        if box.get("v") != VERSION.decode() or not hmac.compare_digest(want, tag):
            raise TokenStoreError("token file does not open with this ACCOUNTS_KEY (changed key or file)")
        plain = bytes(a ^ b for a, b in zip(ct, _stream(self._enc, nonce, len(ct))))
        return json.loads(plain)

    def put(self, ref: str, data: dict[str, Any]) -> None:
        path = self._path(ref)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tok-")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self.seal(data), f)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def get(self, ref: str) -> dict[str, Any]:
        path = self._path(ref)
        if not path.is_file():
            raise TokenStoreError(f"no token file for {ref}")
        try:
            box = json.loads(path.read_text())
        except ValueError:
            raise TokenStoreError("token file is damaged") from None
        return self.open(box)

    def delete(self, ref: str) -> None:
        self._path(ref).unlink(missing_ok=True)

    def has(self, ref: str) -> bool:
        return self._path(ref).is_file()
