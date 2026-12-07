"""ElevenLabs text to speech, for languages Kokoro does not speak (Hebrew first).

POST {base}/v1/text-to-speech/{voice_id}/with-timestamps returns the audio (base64) and a
character alignment; the characters are grouped into words on whitespace, so any script (Hebrew,
Arabic, Cyrillic...) works and punctuation stays with its word. The key comes from
ELEVENLABS_API_KEY (studio.yaml tts.elevenlabs.api_key) and is sent in the xi-api-key header only.
"""
from __future__ import annotations

import base64
import copy
import binascii
import re
from pathlib import Path
from typing import Any

import httpx

from studio.contracts import ProviderError, Word
from studio.providers.tts_openai import concat_mp3, split_text

DEFAULT_BASE_URL = "https://api.elevenlabs.io"
# eleven_v3 is the model the docs list with Hebrew (he) that the text-to-speech API serves;
# eleven_multilingual_v2 and eleven_flash_v2_5 do not list Hebrew, and eleven_v4 is only offered
# through the Text to Dialogue API.
DEFAULT_MODEL = "eleven_v3"
OUTPUT_FORMAT = "mp3_44100_128"
MAX_CHARS = 4500            # eleven_v3 takes 5,000 characters per request
SPEED_RANGE = (0.7, 1.2)    # voice_settings.speed
TIMEOUT = httpx.Timeout(300.0, connect=10.0)
VOICE_ID = re.compile(r"[A-Za-z0-9]{20}")
DESIGN_MODEL = "eleven_multilingual_ttv_v2"   # text-to-voice design model
DESIGN_TEXT_RANGE = (100, 1000)              # the sample text the design reads, in characters
LABEL_KEYS = ("gender", "age", "accent", "language", "descriptive", "description", "use_case")


def words_from_alignment(alignment: dict[str, Any] | None, offset: float = 0.0) -> list[Word]:
    """Character timings -> word timings. A word is a run of non-space characters, so punctuation
    stays with its word and any script works; start of its first character, end of its last."""
    if not alignment:
        return []
    chars = alignment.get("characters") or []
    starts = alignment.get("character_start_times_seconds") or []
    ends = alignment.get("character_end_times_seconds") or []
    out: list[Word] = []
    cur, s, e = "", 0.0, 0.0
    for ch, cs, ce in zip(chars, starts, ends):
        if not ch or ch.isspace():
            if cur:
                out.append(Word(word=cur, start=round(s + offset, 3), end=round(e + offset, 3)))
                cur = ""
            continue
        if not cur:
            s = float(cs)
        cur += ch
        e = max(float(ce), s)
    if cur:
        out.append(Word(word=cur, start=round(s + offset, 3), end=round(e + offset, 3)))
    return out


def _detail(r: httpx.Response) -> tuple[str, str]:
    """(status code word, message) from an error body like {"detail": {"status": ..., "message": ...}}."""
    try:
        d = r.json().get("detail")
    except (ValueError, AttributeError):
        return "", r.text[:300]
    if isinstance(d, dict):
        return str(d.get("status") or d.get("code") or ""), str(d.get("message") or d)[:300]
    if isinstance(d, list):          # 422 validation errors
        return "validation", "; ".join(str(x.get("msg", x)) if isinstance(x, dict) else str(x) for x in d)[:300]
    return "", str(d or r.text)[:300]


def check_status(r: httpx.Response, voice: str = "", secret: str = "") -> None:
    """Raise ProviderError for an error response. Busy/429/5xx are retryable; key, quota, voice
    and request errors are not (running again would fail the same way). The key never appears."""
    if r.status_code < 400:
        return
    status, msg = _detail(r)
    if secret:
        msg = msg.replace(secret, "***")
    if status == "quota_exceeded" or r.status_code == 402:
        raise ProviderError(f"ElevenLabs quota used up: {msg} (add characters to the plan, or wait "
                            "for the monthly reset)", retryable=False)
    if status == "voice_not_found" or (r.status_code == 404 and voice):
        raise ProviderError(f"ElevenLabs has no voice {voice!r} on this account: {msg} "
                            "(see ./studio.sh voices list)", retryable=False)
    if r.status_code == 401 or status in ("invalid_api_key", "missing_permissions"):
        raise ProviderError(f"ElevenLabs rejected the API key ({r.status_code} {status or 'unauthorized'}): "
                            f"{msg}; check ELEVENLABS_API_KEY (./studio.sh auth elevenlabs)", retryable=False)
    retry = r.status_code == 429 or r.status_code >= 500 or status in (
        "too_many_concurrent_requests", "system_busy")
    raise ProviderError(f"ElevenLabs {r.status_code}{' ' + status if status else ''}: {msg}", retryable=retry)


def describe(v: dict[str, Any]) -> str:
    """A voice's labels as one short line: 'female, young, american, en, narration (premade)'."""
    labels = v.get("labels") or {}
    parts = [str(labels[k]).replace("_", " ") for k in LABEL_KEYS if labels.get(k)]
    if not parts and v.get("description"):
        parts.append(" ".join(str(v["description"]).split())[:80])
    cat = v.get("category")
    return ", ".join(parts) + (f" ({cat})" if cat else "")


class ElevenLabsTTS:
    def __init__(self, conf: dict[str, Any], client: httpx.Client | None = None):
        self.base_url = (conf.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.api_key = conf.get("api_key") or ""
        self.model = conf.get("model") or DEFAULT_MODEL
        self.language = conf.get("language") or ""
        self.default_voice = conf.get("voice") or ""
        self.http = client or httpx.Client(timeout=TIMEOUT)
        self._names: dict[str, str] | None = None

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise ProviderError("ELEVENLABS_API_KEY is not set (./studio.sh auth elevenlabs)", retryable=False)
        return {"xi-api-key": self.api_key}

    def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        try:
            return self.http.get(f"{self.base_url}{path}", params=params, headers=self._headers(), timeout=30.0)
        except httpx.HTTPError as e:
            raise ProviderError(f"ElevenLabs unreachable at {self.base_url}: {e}", retryable=True) from e

    def list_voices(self, max_pages: int = 20) -> list[dict[str, str]]:
        """The account's voices (its own and the ones it saved, plus the defaults) as
        [{id, name, description}], from GET /v2/voices (100 a page)."""
        out: list[dict[str, str]] = []
        token = None
        for _ in range(max_pages):
            params: dict[str, Any] = {"page_size": 100, "include_total_count": "false"}
            if token:
                params["next_page_token"] = token
            r = self._get("/v2/voices", params)
            check_status(r, secret=self.api_key)
            data = r.json()
            for v in data.get("voices") or []:
                if v.get("voice_id"):
                    out.append({"id": str(v["voice_id"]), "name": str(v.get("name") or ""),
                                "description": describe(v)})
            token = data.get("next_page_token")
            if not data.get("has_more") or not token:
                break
        return out

    def for_language(self, language: str) -> "ElevenLabsTTS":
        """When a language code is configured (ELEVENLABS_LANGUAGE), each channel sends its own."""
        if not self.language or language == self.language:
            return self
        other = copy.copy(self)
        other.language = language
        return other

    def resolve(self, voice: str) -> str:
        """A voice id from an id or (case-insensitively) a voice name on the account."""
        voice = (voice or self.default_voice or "").strip()
        if not voice:
            raise ProviderError("no ElevenLabs voice: set the channel's voice.name to a voice id "
                                "(./studio.sh voices list)", retryable=False)
        if VOICE_ID.fullmatch(voice):
            return voice
        if self._names is None:
            self._names = {v["name"].strip().casefold(): v["id"] for v in self.list_voices()}
        vid = self._names.get(voice.casefold())
        if not vid:
            raise ProviderError(f"ElevenLabs has no voice named {voice!r} on this account "
                                "(./studio.sh voices list)", retryable=False)
        return vid

    def _speech(self, text: str, voice_id: str, speed: float, out_path: Path,
                previous_text: str = "") -> dict[str, Any] | None:
        body: dict[str, Any] = {"text": text, "model_id": self.model}
        if self.language:
            body["language_code"] = self.language
        if speed and abs(float(speed) - 1.0) > 1e-6:
            body["voice_settings"] = {"speed": min(max(float(speed), SPEED_RANGE[0]), SPEED_RANGE[1])}
        if previous_text:
            body["previous_text"] = previous_text[-1000:]
        try:
            r = self.http.post(f"{self.base_url}/v1/text-to-speech/{voice_id}/with-timestamps",
                               params={"output_format": OUTPUT_FORMAT}, json=body, headers=self._headers())
        except httpx.HTTPError as e:
            raise ProviderError(f"ElevenLabs unreachable at {self.base_url}: {e}", retryable=True) from e
        check_status(r, voice_id, self.api_key)
        try:
            data = r.json()
            audio = base64.b64decode(data.get("audio_base64") or "", validate=True)
        except (ValueError, binascii.Error) as e:
            raise ProviderError(f"ElevenLabs returned an unreadable answer: {e}", retryable=True) from e
        if not audio:
            raise ProviderError("ElevenLabs returned no audio", retryable=True)
        out_path.write_bytes(audio)
        return data.get("alignment") or data.get("normalized_alignment")

    def synthesize(self, *, text: str, voice: str, speed: float, out_path: Path) -> list[Word]:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        chunks = split_text(text, MAX_CHARS)
        if not chunks:
            raise ProviderError("nothing to synthesize: empty text", retryable=False)
        voice_id = self.resolve(voice)
        if len(chunks) == 1:
            words = words_from_alignment(self._speech(chunks[0], voice_id, speed, out_path))
        else:
            from studio.providers.tts_kokoro import _mp3_duration
            parts = [out_path.with_name(f"{out_path.stem}.part{i}.mp3") for i in range(len(chunks))]
            words, offset = [], 0.0
            try:
                for i, (chunk, part) in enumerate(zip(chunks, parts)):
                    al = self._speech(chunk, voice_id, speed, part, chunks[i - 1] if i else "")
                    words += words_from_alignment(al, offset)
                    offset += _mp3_duration(part)
                concat_mp3(parts, out_path)
            finally:
                for p in parts:
                    p.unlink(missing_ok=True)
        if not words:
            from studio.align import EvenAligner
            return EvenAligner().align(out_path, text)
        return words

    def _post(self, path: str, body: dict[str, Any], params: dict[str, Any] | None = None) -> httpx.Response:
        try:
            return self.http.post(f"{self.base_url}{path}", params=params, json=body, headers=self._headers())
        except httpx.HTTPError as e:
            raise ProviderError(f"ElevenLabs unreachable at {self.base_url}: {e}", retryable=True) from e

    def design(self, description: str, text: str | None = None) -> dict[str, Any]:
        """Voice design: POST /v1/text-to-voice/design. Returns {"text", "previews": [{"id",
        "audio" (bytes), "media_type", "seconds"}]}; a preview id is saved with save_design()."""
        body: dict[str, Any] = {"voice_description": description, "model_id": DESIGN_MODEL}
        if text:
            body["text"] = text
        else:
            body["auto_generate_text"] = True
        r = self._post("/v1/text-to-voice/design", body, {"output_format": OUTPUT_FORMAT})
        check_status(r, secret=self.api_key)
        try:
            data = r.json()
            previews = []
            for p in data.get("previews") or []:
                if not p.get("generated_voice_id"):
                    continue
                previews.append({"id": str(p["generated_voice_id"]),
                                 "audio": base64.b64decode(p.get("audio_base_64") or "", validate=True),
                                 "media_type": p.get("media_type") or "audio/mpeg",
                                 "seconds": p.get("duration_secs")})
        except (ValueError, AttributeError, binascii.Error) as e:
            raise ProviderError(f"ElevenLabs returned an unreadable answer: {e}", retryable=True) from e
        if not previews:
            raise ProviderError("ElevenLabs returned no voice previews", retryable=True)
        return {"text": str(data.get("text") or text or ""), "previews": previews}

    def save_design(self, generated_id: str, name: str, description: str) -> str:
        """Save a designed preview as an account voice: POST /v1/text-to-voice. Returns its voice_id."""
        r = self._post("/v1/text-to-voice", {"voice_name": name, "voice_description": description,
                                             "generated_voice_id": generated_id})
        check_status(r, secret=self.api_key)
        try:
            vid = r.json().get("voice_id")
        except (ValueError, AttributeError) as e:
            raise ProviderError(f"ElevenLabs returned an unreadable answer: {e}", retryable=True) from e
        if not vid:
            raise ProviderError("ElevenLabs saved no voice (no voice_id in the answer)", retryable=False)
        self._names = None
        return str(vid)

    def verify_key(self) -> None:
        """Is the key accepted? One small GET /v2/voices (the key setup asks for has Voices read
        access, which /v1/models may not need to match). Raises ProviderError: retryable=False
        when the key is rejected, retryable=True when ElevenLabs could not be reached or was busy."""
        r = self._get("/v2/voices", {"page_size": 1, "include_total_count": "false"})
        check_status(r, secret=self.api_key)

    def check(self) -> str:
        r = self._get("/v1/models")
        check_status(r, secret=self.api_key)
        data = r.json()
        models = {m.get("model_id"): m for m in data if isinstance(m, dict)} if isinstance(data, list) else {}
        if models and self.model not in models:
            raise ProviderError(f"ElevenLabs has no model {self.model!r}; set ELEVENLABS_MODEL "
                                f"(e.g. {DEFAULT_MODEL})", retryable=False)
        langs = [l.get("language_id") for l in (models.get(self.model) or {}).get("languages") or []]
        note = f", {len(langs)} languages" + (", Hebrew" if "he" in langs else "") if langs else ""
        return f"ElevenLabs at {self.base_url}, model {self.model}{note}"
