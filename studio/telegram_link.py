"""Link Telegram to reel-studio with a deep link: no chat id to copy.

1. `start_link`: asks the bot its @username (getMe), makes a one-time code (32 chars, base64url) and
   keeps only its SHA-256, a 15-minute expiry and the last update_id in .studio/telegram-link.json
   (mode 600, next to .env). Returns https://t.me/<bot>?start=<code> and a QR code of it as SVG.
2. The user opens the link (or scans the QR) and presses Start; Telegram sends "/start <code>".
3. `wait_link`: deleteWebhook, then long polls getUpdates until the matching /start arrives, saves
   its chat id as TELEGRAM_CHAT_ID in .env, adds telegram to NOTIFY_PROVIDERS, answers "Linked to
   reel-studio" and deletes the pending file.

The token comes from .env (`./studio.sh auth telegram`) and is never printed or returned.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from studio import envfile
from studio.contracts import ProviderError
from studio.providers.notify_telegram import TIMEOUT, TelegramNotifier

CODE_TTL = 15 * 60
POLL = 50                     # getUpdates long-poll seconds (Telegram allows up to 50)
LINKED_TEXT = "Linked to reel-studio. You'll get a message here when a video is made, posted, or needs you."
_START = re.compile(r"^/start(?:@\w+)?\s+([A-Za-z0-9_-]{1,64})\s*$")


class LinkError(Exception):
    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


# ---------- files ----------
def state_dir(env_path: str | Path) -> Path:
    return Path(env_path).resolve().parent / ".studio"


def link_file(env_path: str | Path) -> Path:
    return state_dir(env_path) / "telegram-link.json"


def _write_private(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(prefix=".tg.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_pending(env_path: str | Path) -> dict[str, Any] | None:
    p = link_file(env_path)
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _drop_pending(env_path: str | Path) -> None:
    try:
        link_file(env_path).unlink()
    except OSError:
        pass


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).replace(microsecond=0).isoformat()


def _providers(env: dict[str, str]) -> list[str]:
    return [n.strip() for n in (env.get("NOTIFY_PROVIDERS") or "").split(",") if n.strip()]


_KEYS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "NOTIFY_PROVIDERS")


def _env(env_path: str | Path) -> dict[str, str]:
    """.env's values; inside the stack there is no .env file, so the container's environment."""
    if Path(env_path).is_file():
        return envfile.read(env_path)
    return {k: os.environ[k] for k in _KEYS if k in os.environ}


def _bot(env_path: str | Path, client: httpx.Client | None = None) -> TelegramNotifier:
    env = _env(env_path)
    token = (env.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        raise LinkError("no Telegram bot yet",
                        "make one with @BotFather (/newbot), then run ./studio.sh auth telegram")
    return TelegramNotifier({"bot_token": token, "chat_id": env.get("TELEGRAM_CHAT_ID", "")},
                            client=client or httpx.Client(timeout=TIMEOUT))


def _api_error(e: ProviderError) -> LinkError:
    status = getattr(e, "status_code", 0)
    if status in (401, 404):
        return LinkError("Telegram does not accept the bot token",
                         "copy it again from @BotFather and run ./studio.sh auth telegram")
    if status == 409:
        return LinkError("another program is reading this bot's updates",
                         "close the other link window (or webhook user) and run this again")
    return LinkError(str(e), "check the network and run this again")


# ---------- the link ----------
def start_link(env_path: str | Path, client: httpx.Client | None = None,
               now: Callable[[], float] = time.time) -> dict[str, Any]:
    bot = _bot(env_path, client)
    try:
        me = bot.call("getMe")
    except ProviderError as e:
        raise _api_error(e) from None
    username = me.get("username") or ""
    if not username:
        raise LinkError("the bot has no @username", "give it one in @BotFather")
    code = secrets.token_urlsafe(24)                # 24 bytes -> 32 base64url characters
    expires = now() + CODE_TTL
    _write_private(link_file(env_path), {"code_sha256": _hash(code), "expires_at": expires,
                                         "last_update_id": 0, "bot": username})
    url = f"https://t.me/{username}?start={code}"
    return {"url": url, "qr_svg": qr_svg(url), "bot": username, "expires_at": _iso(expires)}


def _chat_view(chat: dict[str, Any]) -> dict[str, Any]:
    name = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)
    return {"id": chat.get("id"), "name": name or (chat.get("username") or ""),
            "username": chat.get("username") or "", "type": chat.get("type") or ""}


def _save_chat(env_path: str | Path, chat_id: Any) -> None:
    env = envfile.read(env_path)
    names = _providers(env)
    if "telegram" not in names:
        names.append("telegram")
    envfile.set_keys(env_path, {"TELEGRAM_CHAT_ID": str(chat_id), "NOTIFY_PROVIDERS": ",".join(names)})


def wait_link(env_path: str | Path, timeout: float = 600, client: httpx.Client | None = None,
              now: Callable[[], float] = time.time) -> dict[str, Any]:
    pending = _read_pending(env_path)
    if not pending:
        raise LinkError("no link is waiting", "run ./studio.sh notify telegram link --start first")
    if now() >= float(pending.get("expires_at") or 0):
        _drop_pending(env_path)
        raise LinkError("the link expired (15 minutes)", "run ./studio.sh notify telegram link --start again")
    bot = _bot(env_path, client)
    want = str(pending.get("code_sha256") or "")
    offset = int(pending.get("last_update_id") or 0) + 1
    deadline = min(now() + max(0.0, timeout), float(pending["expires_at"]))
    try:
        bot.call("deleteWebhook", data={"drop_pending_updates": "false"})
        while True:
            left = deadline - now()
            if left <= 0:
                break
            poll = int(max(0, min(POLL, left)))
            updates = bot.call("getUpdates", timeout=poll + 15,
                               data={"offset": str(offset), "timeout": str(poll),
                                     "allowed_updates": json.dumps(["message"])}) or []
            match = None
            for u in updates:
                offset = max(offset, int(u.get("update_id", 0)) + 1)
                msg = u.get("message") or {}
                m = _START.match(str(msg.get("text") or ""))
                if match is None and m and hmac.compare_digest(_hash(m.group(1)), want):
                    match = msg.get("chat") or {}
            if updates:
                pending["last_update_id"] = offset - 1
                _write_private(link_file(env_path), pending)
            if match and match.get("id") is not None:
                _save_chat(env_path, match["id"])
                _drop_pending(env_path)
                bot.call("getUpdates", data={"offset": str(offset), "timeout": "0"})   # confirm them
                try:
                    bot.chat_id = str(match["id"])
                    bot.call("sendMessage", data={"chat_id": bot.chat_id, "text": LINKED_TEXT})
                except ProviderError:
                    pass                    # linked anyway; `notify test` shows if sending works
                return {"linked": True, "chat": _chat_view(match)}
            if poll == 0:
                break
    except ProviderError as e:
        raise _api_error(e) from None
    if now() >= float(pending["expires_at"]):
        _drop_pending(env_path)
        raise LinkError("the link expired before Start was pressed",
                        "run ./studio.sh notify telegram link --start again")
    raise LinkError("no Start yet", "open the link, press Start, then run "
                    "./studio.sh notify telegram link --wait again (the same link works for 15 minutes)")


def unlink(env_path: str | Path) -> dict[str, Any]:
    """Forget the chat (the bot token stays, so linking again is one QR scan)."""
    _drop_pending(env_path)
    p = Path(env_path)
    if p.is_file():
        env = envfile.read(p)
        names = [n for n in _providers(env) if n != "telegram"]
        values = {"NOTIFY_PROVIDERS": ",".join(names)}
        if "TELEGRAM_CHAT_ID" in env:
            values["TELEGRAM_CHAT_ID"] = ""
        envfile.set_keys(p, values)
    return {"linked": False}


def status(env_path: str | Path, client: httpx.Client | None = None, live: bool = True) -> dict[str, Any]:
    """{linked, chat, bot, ...}; never the token. `live` asks Telegram (getMe, and a typing action
    to the chat, which fails with 403 when the user blocked the bot)."""
    env = _env(env_path)
    token_set = envfile.is_set(env, "TELEGRAM_BOT_TOKEN")
    chat_id = (env.get("TELEGRAM_CHAT_ID") or "").strip()
    on = "telegram" in _providers(env)
    pending = _read_pending(env_path)
    out: dict[str, Any] = {"linked": bool(token_set and chat_id and on), "token": token_set,
                           "chat": {"id": chat_id} if chat_id else None, "bot": None,
                           "waiting": bool(pending and time.time() < float(pending.get("expires_at") or 0))}
    if not token_set or not live:
        return out
    bot = _bot(env_path, client)
    try:
        me = bot.call("getMe", timeout=15)
        out["bot"] = me.get("username") if isinstance(me, dict) else None
        if chat_id:
            try:
                chat = bot.call("getChat", timeout=15, data={"chat_id": chat_id})
                chat = chat if isinstance(chat, dict) else {}
                out["chat"] = _chat_view(chat) | {"id": chat.get("id", chat_id)}
                bot.call("sendChatAction", timeout=15, data={"chat_id": chat_id, "action": "typing"})
            except ProviderError as e:
                code = getattr(e, "status_code", 0)
                if code == 403:
                    out.update(linked=False, blocked=True,
                               error="the bot was blocked in Telegram; unblock it or link again")
                elif code == 400:
                    out.update(linked=False, error="Telegram does not know this chat; link again")
                else:
                    raise
    except ProviderError as e:
        out["reachable"] = False
        out["error"] = _api_error(e).args[0]
    return out


# ---------- QR code (byte mode, versions 1-10, pure Python) ----------
# Follows ISO/IEC 18004 as laid out in Project Nayuki's reference encoder (MIT).
_ECC = {"L": (7, 10, 15, 20, 26, 18, 20, 24, 30, 18), "M": (10, 16, 26, 18, 24, 16, 18, 22, 22, 26),
        "Q": (13, 22, 18, 26, 18, 24, 18, 22, 20, 24), "H": (17, 28, 22, 16, 22, 28, 26, 26, 24, 28)}
_BLOCKS = {"L": (1, 1, 1, 1, 1, 2, 2, 2, 2, 4), "M": (1, 1, 1, 2, 2, 4, 4, 4, 5, 5),
           "Q": (1, 1, 2, 2, 4, 4, 6, 6, 8, 8), "H": (1, 1, 2, 4, 4, 4, 5, 6, 8, 8)}
_FORMAT = {"L": 1, "M": 0, "Q": 3, "H": 2}
_MASKS = (lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0,
          lambda x, y: (x + y) % 3 == 0, lambda x, y: (x // 3 + y // 2) % 2 == 0,
          lambda x, y: x * y % 2 + x * y % 3 == 0, lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
          lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0)


def _raw_modules(ver: int) -> int:
    n = (16 * ver + 128) * ver + 64
    if ver >= 2:
        k = ver // 7 + 2
        n -= (25 * k - 10) * k - 55
        if ver >= 7:
            n -= 36
    return n


def _data_codewords(ver: int, ecl: str) -> int:
    return _raw_modules(ver) // 8 - _ECC[ecl][ver - 1] * _BLOCKS[ecl][ver - 1]


def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 2)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, c in enumerate(divisor):
            result[i] ^= _gf_mul(c, factor)
    return result


def _alignment(ver: int, size: int) -> list[int]:
    if ver == 1:
        return []
    k = ver // 7 + 2
    step = (ver * 4 + k * 2 + 1) // (k * 2 - 2) * 2
    return [6] + sorted(size - 7 - i * step for i in range(k - 1))


def qr_matrix(data: bytes | str, ecl: str = "M", mask: int | None = None,
              version: int | None = None) -> list[list[bool]]:
    """QR code modules (True = dark), rows top to bottom. Byte mode, versions 1-10."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    ecl = ecl.upper()
    for ver in ([version] if version else range(1, 11)):
        cbits = 8 if ver < 10 else 16
        if 4 + cbits + 8 * len(data) <= _data_codewords(ver, ecl) * 8:
            break
    else:
        raise ValueError(f"too long for a version 1-10 QR code ({len(data)} bytes)")
    # data codewords
    bits: list[int] = []

    def put(val: int, n: int) -> None:
        bits.extend((val >> i) & 1 for i in reversed(range(n)))

    put(0b0100, 4)
    put(len(data), cbits)
    for b in data:
        put(b, 8)
    cap = _data_codewords(ver, ecl) * 8
    put(0, min(4, cap - len(bits)))
    put(0, -len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(words) < cap // 8:
        words.append(pad)
        pad ^= 0xEC ^ 0x11
    # error correction and interleaving
    nblocks, ecclen = _BLOCKS[ecl][ver - 1], _ECC[ecl][ver - 1]
    raw = _raw_modules(ver) // 8
    nshort, shortlen = nblocks - raw % nblocks, raw // nblocks
    div = _rs_divisor(ecclen)
    blocks, k = [], 0
    for i in range(nblocks):
        dat = words[k:k + shortlen - ecclen + (0 if i < nshort else 1)]
        k += len(dat)
        ecc = _rs_remainder(dat, div)
        if i < nshort:
            dat = dat + [0]
        blocks.append(dat + ecc)
    stream = [blk[i] for i in range(len(blocks[0])) for j, blk in enumerate(blocks)
              if i != shortlen - ecclen or j >= nshort]
    # function patterns
    size = ver * 4 + 17
    mod = [[False] * size for _ in range(size)]
    fn = [[False] * size for _ in range(size)]

    def setf(x: int, y: int, dark: bool) -> None:
        mod[y][x], fn[y][x] = dark, True

    for i in range(size):
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    setf(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    pos = _alignment(ver, size)
    last = len(pos) - 1
    for i, ax in enumerate(pos):
        for j, ay in enumerate(pos):
            if (i, j) in ((0, 0), (0, last), (last, 0)):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    setf(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(m: int) -> None:
        d = _FORMAT[ecl] << 3 | m
        rem = d
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        b = (d << 10 | rem) ^ 0x5412
        bit = lambda i: (b >> i) & 1 == 1  # noqa: E731
        for i in range(6):
            setf(8, i, bit(i))
        setf(8, 7, bit(6))
        setf(8, 8, bit(7))
        setf(7, 8, bit(8))
        for i in range(9, 15):
            setf(14 - i, 8, bit(i))
        for i in range(8):
            setf(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            setf(8, size - 15 + i, bit(i))
        setf(8, size - 8, True)

    draw_format(0)
    if ver >= 7:
        rem = ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        b = ver << 12 | rem
        for i in range(18):
            a, c = size - 11 + i % 3, i // 3
            setf(a, c, (b >> i) & 1 == 1)
            setf(c, a, (b >> i) & 1 == 1)
    # data, zigzag
    i, total = 0, len(stream) * 8
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                y = size - 1 - vert if ((right + 1) & 2) == 0 else vert
                if not fn[y][x] and i < total:
                    mod[y][x] = (stream[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1
        right -= 2

    def masked(m: int) -> list[list[bool]]:
        f = _MASKS[m]
        out = [[mod[y][x] ^ (not fn[y][x] and f(x, y)) for x in range(size)] for y in range(size)]
        saved = [row[:] for row in mod]
        draw_format(m)
        for y in range(size):
            for x in range(size):
                if fn[y][x]:
                    out[y][x] = mod[y][x]
        mod[:] = saved
        return out

    if mask is not None:
        return masked(mask)
    return min((masked(m) for m in range(8)), key=_penalty)


def _penalty(m: list[list[bool]]) -> int:
    size, score = len(m), 0
    lines = m + [list(col) for col in zip(*m)]
    finder = ([True, False, True, True, True, False, True, False, False, False, False],
              [False, False, False, False, True, False, True, True, True, False, True])
    for line in lines:
        run, prev = 0, None
        for v in line:
            run = run + 1 if v == prev else 1
            prev = v
            if run == 5:
                score += 3
            elif run > 5:
                score += 1
        for s in range(size - 10):
            if line[s:s + 11] in finder:
                score += 40
    for y in range(size - 1):
        for x in range(size - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, m))
    score += abs(dark * 20 - size * size * 10) // (size * size) * 10
    return score


def qr_svg(data: bytes | str, ecl: str = "M", border: int = 4) -> str:
    """An SVG of the QR code: one path, black on white, 1 unit per module."""
    m = qr_matrix(data, ecl)
    n = len(m) + 2 * border
    parts = []
    for y, row in enumerate(m):
        x = 0
        while x < len(row):
            if row[x]:
                start = x
                while x < len(row) and row[x]:
                    x += 1
                parts.append(f"M{start + border} {y + border}h{x - start}v1h-{x - start}z")
            else:
                x += 1
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges">'
            f'<rect width="{n}" height="{n}" fill="#fff"/><path fill="#000" d="{"".join(parts)}"/></svg>')
