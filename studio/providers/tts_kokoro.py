"""Client for a self-hosted Kokoro-FastAPI server (OpenAI-compatible)."""
from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Any

import httpx

from studio.contracts import ProviderError, Word

log = logging.getLogger(__name__)
TIMEOUT = httpx.Timeout(300.0, connect=10.0)

_WORD_KEYS = ("word", "text", "token")
_START_KEYS = ("start_time", "start", "start_ts", "begin")
_END_KEYS = ("end_time", "end", "end_ts", "stop")


def _first(d: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    raise ProviderError(f"kokoro timestamp has none of {keys}: {d}", retryable=False)


def normalize_timestamps(raw: Any) -> list[Word]:
    """Kokoro returns [{"word", "start_time", "end_time"}] in seconds; accept close variants
    (text/token, start/end, start_ts/end_ts, or a {"words": [...]} wrapper)."""
    if isinstance(raw, dict):
        raw = raw.get("words") or raw.get("timestamps")
    if not isinstance(raw, list):
        raise ProviderError(f"kokoro timestamps are not a list: {type(raw).__name__}", retryable=False)
    words: list[Word] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ProviderError(f"kokoro timestamp is not an object: {item!r}", retryable=False)
        text = str(_first(item, _WORD_KEYS)).strip()
        if not text:
            continue
        end = float(_first(item, _END_KEYS))
        # Kokoro returns punctuation as its own token; glue it to the previous word
        if words and not any(ch.isalnum() for ch in text):
            words[-1] = Word(word=words[-1]["word"] + text, start=words[-1]["start"], end=end)
            continue
        words.append(Word(word=text, start=float(_first(item, _START_KEYS)), end=end))
    return words


def even_timings(text: str, duration: float) -> list[Word]:
    """Spread words over duration, proportionally to character count."""
    tokens = text.split()
    total = sum(len(t) for t in tokens) or 1
    out: list[Word] = []
    t = 0.0
    for tok in tokens:
        d = duration * len(tok) / total
        out.append(Word(word=tok, start=round(t, 3), end=round(t + d, 3)))
        t += d
    return out


def _mp3_duration(path: Path) -> float:
    import subprocess
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError as e:
        raise ProviderError(f"could not read audio duration of {path}") from e


class KokoroTTS:
    def __init__(self, url: str, client: httpx.Client | None = None):
        self.url = url.rstrip("/")
        self.http = client or httpx.Client(timeout=TIMEOUT)

    def _post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        try:
            return self.http.post(f"{self.url}{path}", json=body)
        except httpx.RemoteProtocolError as e:
            # The server took the request and then vanished: Kokoro died while speaking. On Docker
            # this is almost always the kernel killing it for memory (OOMKilled stays false when the
            # whole Docker VM is short, not just this container), so say so instead of "unreachable".
            raise ProviderError(
                f"kokoro unreachable at {self.url}: {e} Kokoro stopped while speaking, most likely "
                "killed for memory; run ./studio.sh doctor (memory check) and give Docker more memory "
                "or stop other stacks", retryable=True) from e
        except httpx.HTTPError as e:
            raise ProviderError(f"kokoro unreachable at {self.url}: {e}", retryable=True) from e

    @staticmethod
    def _raise_for(r: httpx.Response) -> None:
        if r.status_code >= 400:
            raise ProviderError(f"kokoro {r.status_code}: {r.text[:300]}",
                                retryable=r.status_code >= 500 or r.status_code == 429)

    def synthesize(self, *, text: str, voice: str, speed: float, out_path: Path) -> list[Word]:
        body = {"model": "kokoro", "input": text, "voice": voice, "speed": speed,
                "response_format": "mp3", "stream": False}
        out_path.parent.mkdir(parents=True, exist_ok=True)
        r = self._post("/dev/captioned_speech", body)
        if r.status_code == 404:
            log.warning("kokoro /dev/captioned_speech not found; using /v1/audio/speech with even timings")
            r = self._post("/v1/audio/speech", {k: v for k, v in body.items() if k != "stream"})
            self._raise_for(r)
            out_path.write_bytes(r.content)
            return even_timings(text, _mp3_duration(out_path))
        self._raise_for(r)
        try:
            payload = r.json()
            out_path.write_bytes(base64.b64decode(payload["audio"]))
        except (ValueError, KeyError, TypeError) as e:
            raise ProviderError(f"kokoro returned an unexpected body: {e}", retryable=False) from e
        return normalize_timestamps(payload.get("timestamps"))

    def check(self) -> str:
        try:
            r = self.http.get(f"{self.url}/v1/audio/voices", timeout=10.0)
        except httpx.HTTPError as e:
            raise ProviderError(f"kokoro unreachable at {self.url}: {e}") from e
        self._raise_for(r)
        voices = r.json().get("voices", [])
        return f"kokoro at {self.url}, {len(voices)} voices"
