"""Word timings for narration audio whose text is already known.

A TTS that returns only audio (OpenAI-compatible speech endpoints) needs this step so captions
follow the voice. Every aligner returns one Word per `text.split()` token, spelled as in the script.
"""
from __future__ import annotations

import logging
import os
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Protocol

import httpx

from studio.contracts import ProviderError, Word
from studio.providers.tts_kokoro import _mp3_duration, even_timings

log = logging.getLogger(__name__)
TIMEOUT = httpx.Timeout(300.0, connect=10.0)
ALIGN_PROVIDERS = ("auto", "whisper", "openai", "even")
WHISPER_HINT = "pip install 'reel-studio[whisper]'"


class Aligner(Protocol):
    def align(self, audio: Path, text: str) -> list[Word]: ...


# ---------- mapping recognised words onto the script ----------

def _norm(token: str) -> str:
    return re.sub(r"[^\w]", "", token.lower()).replace("_", "")


def _weight(token: str) -> int:
    return max(len(_norm(token)), 1)


def _spread(tokens: list[str], start: float, end: float) -> list[tuple[float, float]]:
    """Split [start, end] over tokens, proportionally to their length."""
    total = sum(_weight(t) for t in tokens)
    span = max(end - start, 0.0)
    out, t = [], start
    for tok in tokens:
        d = span * _weight(tok) / total
        out.append((t, t + d))
        t += d
    return out


def _finish(script_words: list[str], times: list[tuple[float, float]], duration: float) -> list[Word]:
    """Round, force monotonic order, clamp to the audio length."""
    out: list[Word] = []
    prev_end = 0.0
    limit = max(duration, 0.0)
    for tok, (s, e) in zip(script_words, times):
        s = min(max(round(s, 3), prev_end), limit)
        e = min(max(round(e, 3), s), limit)
        out.append(Word(word=tok, start=s, end=e))
        prev_end = e
    return out


def map_to_script(script_words: list[str], heard: list[Word], duration: float) -> list[Word]:
    """Give each script token a time taken from what the recogniser heard.

    Matched tokens take the heard timing; merged or split words share the heard span by length;
    script tokens the recogniser missed are spread between their timed neighbours. Falls back to
    even timings when nothing matched."""
    if not script_words:
        return []
    heard = [h for h in heard if _norm(str(h["word"]))]
    ns = [_norm(w) for w in script_words]
    nh = [_norm(str(h["word"])) for h in heard]
    times: list[tuple[float, float] | None] = [None] * len(script_words)
    matched = False
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, ns, nh, autojunk=False).get_opcodes():
        if tag == "equal":
            matched = True
            for k in range(i2 - i1):
                times[i1 + k] = (float(heard[j1 + k]["start"]), float(heard[j1 + k]["end"]))
        elif tag == "replace":
            span = _spread(script_words[i1:i2], float(heard[j1]["start"]), float(heard[j2 - 1]["end"]))
            times[i1:i2] = span
    if not matched:
        return _finish(script_words, [(w["start"], w["end"]) for w in
                                      even_timings(" ".join(script_words), duration)], duration)

    i = 0
    while i < len(times):
        if times[i] is not None:
            i += 1
            continue
        j = i
        while j < len(times) and times[j] is None:
            j += 1
        lo = times[i - 1][1] if i > 0 else 0.0  # type: ignore[index]
        hi = times[j][0] if j < len(times) else duration  # type: ignore[index]
        times[i:j] = _spread(script_words[i:j], lo, max(hi, lo))
        i = j
    return _finish(script_words, times, duration)  # type: ignore[arg-type]


# ---------- aligners ----------

class EvenAligner:
    """No recogniser: words spread over the audio by length."""
    name = "even"

    def align(self, audio: Path, text: str) -> list[Word]:
        duration = _mp3_duration(audio)
        return _finish(text.split(), [(w["start"], w["end"]) for w in even_timings(text, duration)],
                       duration)


def _faster_whisper() -> Any:
    try:
        import faster_whisper
    except ImportError as e:
        raise ProviderError(f"local Whisper alignment needs faster-whisper: {WHISPER_HINT}",
                            retryable=False) from e
    return faster_whisper


def _decode_16k(audio: Path) -> Any:
    """16 kHz mono float32 samples via ffmpeg (already needed by the renderer). Passing samples
    instead of a path keeps faster-whisper's PyAV decoder, and its version quirks, out of it."""
    import subprocess

    import numpy as np
    r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(audio), "-f", "f32le",
                        "-ac", "1", "-ar", "16000", "-"], capture_output=True)
    if r.returncode != 0:
        raise ProviderError(f"ffmpeg could not decode {audio}: {r.stderr.decode(errors='replace')[-300:]}",
                            retryable=False)
    return np.frombuffer(r.stdout, dtype=np.float32)


class WhisperAligner:
    """Local Whisper (faster-whisper) with word timestamps. The model loads once per process."""
    name = "whisper"
    _models: dict[tuple[str, str, str, str | None], Any] = {}

    def __init__(self, model: str = "base", device: str = "cpu", compute_type: str = "int8",
                 download_root: str | None = None):
        _faster_whisper()  # fail early when the extra is not installed
        self.model, self.device, self.compute_type = model, device, compute_type
        if download_root is None and os.environ.get("STORAGE_PATH"):
            download_root = str(Path(os.environ["STORAGE_PATH"]) / "models" / "whisper")
        self.download_root = download_root  # None = faster-whisper's default (~/.cache)

    def _load(self) -> Any:
        key = (self.model, self.device, self.compute_type, self.download_root)
        if key not in self._models:
            log.info("loading whisper model %s (first use downloads it)", self.model)
            self._models[key] = _faster_whisper().WhisperModel(
                self.model, device=self.device, compute_type=self.compute_type,
                download_root=self.download_root)
        return self._models[key]

    def align(self, audio: Path, text: str) -> list[Word]:
        try:
            model = self._load()
        except Exception as e:  # first use downloads the model: a network hiccup may pass
            raise ProviderError(f"could not load whisper model {self.model}: {e}") from e
        try:
            segments, _info = model.transcribe(_decode_16k(audio), word_timestamps=True)
            heard = [Word(word=w.word.strip(), start=float(w.start), end=float(w.end))
                     for seg in segments for w in (seg.words or [])]
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f"whisper alignment failed: {e}", retryable=False) from e
        return map_to_script(text.split(), heard, _mp3_duration(audio))


def check_status(r: httpx.Response, label: str, secret: str = "") -> None:
    """Raise ProviderError for an error response. 429/5xx retryable; the key never appears."""
    if r.status_code < 400:
        return
    if r.status_code == 401:
        raise ProviderError(f"{label} rejected the API key (401); check OPENAI_API_KEY",
                            retryable=False)
    body = r.text[:300]
    if secret:
        body = body.replace(secret, "***")
    raise ProviderError(f"{label} {r.status_code}: {body}",
                        retryable=r.status_code >= 500 or r.status_code == 429)


class OpenAIAligner:
    """OpenAI-compatible /audio/transcriptions with word timestamps."""
    name = "openai"

    def __init__(self, base_url: str, api_key: str = "", model: str = "whisper-1",
                 client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.http = client or httpx.Client(timeout=TIMEOUT)

    def align(self, audio: Path, text: str) -> list[Word]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        data = {"model": self.model, "response_format": "verbose_json",
                "timestamp_granularities[]": "word"}
        try:
            with audio.open("rb") as f:
                r = self.http.post(f"{self.base_url}/audio/transcriptions", headers=headers,
                                   data=data, files={"file": (audio.name, f, "audio/mpeg")})
        except httpx.HTTPError as e:
            raise ProviderError(f"transcription endpoint unreachable at {self.base_url}: {e}") from e
        check_status(r, "transcription", self.api_key)
        try:
            heard = [Word(word=str(w["word"]).strip(), start=float(w["start"]), end=float(w["end"]))
                     for w in r.json().get("words") or []]
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ProviderError(f"transcription returned an unexpected body: {e}",
                                retryable=False) from e
        return map_to_script(text.split(), heard, _mp3_duration(audio))


def _whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def make_aligner(conf: dict[str, Any]) -> Aligner:
    """conf = settings["tts"]["align"]: {provider: auto|whisper|openai|even, model, base_url, api_key}."""
    conf = conf or {}
    name = (conf.get("provider") or "auto").strip().lower()
    if name not in ALIGN_PROVIDERS:
        raise ValueError(f"unknown tts.align.provider {name!r}; valid: {', '.join(ALIGN_PROVIDERS)}")
    if name == "auto":
        name = "whisper" if _whisper_available() else "even"
        if name == "even":
            log.info("faster-whisper not installed; using even word timings (%s)", WHISPER_HINT)
    if name == "whisper":
        return WhisperAligner(model=conf.get("model") or "base",
                              download_root=conf.get("download_root") or None)
    if name == "openai":
        return OpenAIAligner(conf.get("base_url") or "https://api.openai.com/v1",
                             conf.get("api_key") or "", conf.get("model") or "whisper-1")
    return EvenAligner()
