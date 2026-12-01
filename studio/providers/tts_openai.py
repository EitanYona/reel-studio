"""Any OpenAI-compatible speech endpoint (OpenAI, or a self-hosted server), plus an alignment step
for word timings, since /audio/speech returns audio only."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import httpx

from studio.align import Aligner, check_status, make_aligner
from studio.contracts import ProviderError, Word

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini-tts"
DEFAULT_VOICE = "alloy"
MAX_CHARS = 4000  # OpenAI's limit is 4096 characters per request
TIMEOUT = httpx.Timeout(300.0, connect=10.0)


def split_text(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Chunks under `limit` chars, cut on sentence ends (on spaces for an overlong sentence)."""
    text = " ".join(text.split())
    if len(text) < limit:
        return [text] if text else []
    pieces: list[str] = []
    for sentence in re.split(r"(?<=[.!?…])\s+", text):
        if len(sentence) < limit:
            pieces.append(sentence)
            continue
        cur = ""
        for word in sentence.split(" "):
            if cur and len(cur) + 1 + len(word) >= limit:
                pieces.append(cur)
                cur = word
            else:
                cur = f"{cur} {word}" if cur else word
        if cur:
            pieces.append(cur)
    chunks: list[str] = []
    for p in pieces:
        if chunks and len(chunks[-1]) + 1 + len(p) < limit:
            chunks[-1] += " " + p
        else:
            chunks.append(p)
    return chunks


def concat_mp3(parts: list[Path], out_path: Path) -> None:
    listing = out_path.with_name(out_path.stem + ".parts.txt")
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    try:
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                            "-i", str(listing), "-c:a", "libmp3lame", "-q:a", "2", str(out_path)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise ProviderError(f"ffmpeg concat failed: {r.stderr[-300:]}", retryable=False)
    finally:
        listing.unlink(missing_ok=True)


class OpenAITTS:
    def __init__(self, conf: dict[str, Any], client: httpx.Client | None = None,
                 aligner: Aligner | None = None):
        self.base_url = (conf.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.api_key = conf.get("api_key") or ""
        self.model = conf.get("model") or DEFAULT_MODEL
        self.instructions = conf.get("instructions") or ""
        self.http = client or httpx.Client(timeout=TIMEOUT)
        if aligner is None:
            align = dict(conf.get("align") or {})
            align["base_url"] = align.get("base_url") or self.base_url
            align["api_key"] = align.get("api_key") or self.api_key
            aligner = make_aligner(align)
        self.aligner = aligner

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def _speech(self, text: str, voice: str, speed: float, out_path: Path) -> None:
        body: dict[str, Any] = {"model": self.model, "input": text, "voice": voice or DEFAULT_VOICE,
                                "speed": speed, "response_format": "mp3"}
        if self.instructions:
            body["instructions"] = self.instructions
        try:
            r = self.http.post(f"{self.base_url}/audio/speech", json=body, headers=self._headers())
        except httpx.HTTPError as e:
            raise ProviderError(f"TTS unreachable at {self.base_url}: {e}", retryable=True) from e
        check_status(r, "openai-compatible TTS", self.api_key)
        if not r.content:
            raise ProviderError("openai-compatible TTS returned no audio", retryable=True)
        out_path.write_bytes(r.content)

    def synthesize(self, *, text: str, voice: str, speed: float, out_path: Path) -> list[Word]:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        chunks = split_text(text)
        if not chunks:
            raise ProviderError("nothing to synthesize: empty text", retryable=False)
        if len(chunks) == 1:
            self._speech(chunks[0], voice, speed, out_path)
        else:
            parts = [out_path.with_name(f"{out_path.stem}.part{i}.mp3") for i in range(len(chunks))]
            try:
                for chunk, part in zip(chunks, parts):
                    self._speech(chunk, voice, speed, part)
                concat_mp3(parts, out_path)
            finally:
                for p in parts:
                    p.unlink(missing_ok=True)
        return self.aligner.align(out_path, text)

    def check(self) -> str:
        align = getattr(self.aligner, "name", type(self.aligner).__name__)
        try:
            r = self.http.get(f"{self.base_url}/models", headers=self._headers(), timeout=10.0)
        except httpx.HTTPError as e:
            raise ProviderError(f"TTS unreachable at {self.base_url}: {e}") from e
        if r.status_code == 404:
            return (f"openai-compatible TTS at {self.base_url}, model {self.model}, align {align}"
                    " (models list not available)")
        check_status(r, "openai-compatible TTS", self.api_key)
        return f"openai-compatible TTS at {self.base_url}, model {self.model}, align {align}"
