"""Provider factories. Each picks an implementation by settings[<section>]["provider"].

Every provider may also expose `check() -> str` (raises on failure), used by `studio doctor`.
"""
from __future__ import annotations

import os
from typing import Any

from studio.contracts import LLM, TTS, Agent, Notifier, Publisher, Storage

LLM_PROVIDERS = ("anthropic", "claude-code", "codex", "fake")
TTS_PROVIDERS = ("kokoro", "openai", "elevenlabs", "fake")
STORAGE_PROVIDERS = ("local", "s3")
AGENT_PROVIDERS = ("claude-code", "codex", "fake")
PUBLISH_PROVIDERS = ("none", "direct", "fake")
NOTIFY_PROVIDERS = ("telegram", "email")


def _pick(settings: dict[str, Any], section: str, valid: tuple[str, ...]) -> tuple[str, dict[str, Any]]:
    conf = settings.get(section) or {}
    name = conf.get("provider")
    if name not in valid:
        raise ValueError(f"unknown {section}.provider {name!r}; valid: {', '.join(valid)}")
    return name, conf


CONNECT_CLAUDE = "./studio.sh auth claude-code, then ./studio.sh init --llm claude-code"


class ClaudeNotConnected(RuntimeError):
    """The install runs the fake LLM (LLM_PROVIDER=fake), so a feature that shows Claude's answer to a
    person has nothing real to show. Carries the fix as `hint` (the CLI prints it)."""

    hint = CONNECT_CLAUDE

    def __init__(self) -> None:
        super().__init__("Claude isn't connected: this install uses the fake LLM (LLM_PROVIDER=fake), "
                         "which only gives canned test text")


def fake_llm_allowed() -> bool:
    """STUDIO_FAKE_LLM=1 (tests, demos) lets Claude-facing features use the fake LLM's canned text."""
    return os.environ.get("STUDIO_FAKE_LLM") == "1"


def make_claude(settings: dict[str, Any]) -> LLM:
    """make_llm for features whose answer a person reads as Claude's (idea chat, refine, channel parse,
    topic ideas, research, season bibles). Raises ClaudeNotConnected on the fake LLM unless
    STUDIO_FAKE_LLM=1, so canned text is never passed off as a real answer."""
    if (settings.get("llm") or {}).get("provider") == "fake" and not fake_llm_allowed():
        raise ClaudeNotConnected()
    return make_llm(settings)


def make_llm(settings: dict[str, Any]) -> LLM:
    name, conf = _pick(settings, "llm", LLM_PROVIDERS)
    if name == "anthropic":
        from .llm_anthropic import AnthropicLLM
        return AnthropicLLM(conf)
    if name == "claude-code":
        from .llm_claude_code import ClaudeCodeLLM
        return ClaudeCodeLLM(conf)
    if name == "codex":
        from .llm_codex import CodexLLM
        return CodexLLM(conf)
    from .llm_fake import FakeLLM
    return FakeLLM()


def make_tts(settings: dict[str, Any]) -> TTS:
    name, conf = _pick(settings, "tts", TTS_PROVIDERS)
    from studio import voices
    voices.use(settings)                     # voices_for() then picks from this provider's voices
    if name == "kokoro":
        from .tts_kokoro import KokoroTTS
        return KokoroTTS(conf["url"])
    if name == "openai":
        from .tts_openai import OpenAITTS
        return OpenAITTS(conf.get("openai") or {})
    if name == "elevenlabs":
        from .tts_elevenlabs import ElevenLabsTTS
        return ElevenLabsTTS(conf.get("elevenlabs") or {})
    from .tts_fake import FakeTTS
    return FakeTTS()


def make_storage(settings: dict[str, Any]) -> Storage:
    name, conf = _pick(settings, "storage", STORAGE_PROVIDERS)
    if name == "s3":
        from .storage_s3 import S3Storage
        return S3Storage(conf.get("s3") or {})
    from .storage_local import LocalStorage
    return LocalStorage(conf["path"])


def agent_provider(settings: dict[str, Any]) -> str:
    return (settings.get("agent") or {}).get("provider") or \
        ("codex" if (settings.get("llm") or {}).get("provider") == "codex" else "claude-code")


def make_agent(settings: dict[str, Any]) -> Agent:
    """Agents with tools (channels with agent steps). settings `agent.provider`, default codex when
    llm.provider is codex, else claude-code."""
    conf = dict(settings.get("agent") or {})
    conf.setdefault("provider", agent_provider(settings))
    name, conf = _pick({"agent": conf}, "agent", AGENT_PROVIDERS)
    if name == "claude-code":
        from .agent_claude_code import ClaudeCodeAgent
        return ClaudeCodeAgent(conf)
    if name == "codex":
        from .agent_codex import CodexAgent
        return CodexAgent({"codex_models": (settings.get("llm") or {}).get("codex_models"), **conf})
    from .agent_fake import FakeAgent
    return FakeAgent()


def make_publisher(settings: dict[str, Any]) -> Publisher | None:
    """None when publish.provider is none: the publish stage then records "not posted"."""
    if not (settings.get("publish") or {}).get("provider"):
        return None
    name, conf = _pick(settings, "publish", PUBLISH_PROVIDERS)
    if name == "direct":            # our own Direct Connect (docs/providers/direct.md)
        from .publish_direct import DirectPublisher
        return DirectPublisher(conf.get("direct") or {}, settings)
    if name == "fake":
        from .publish_fake import FakePublisher
        return FakePublisher(conf.get("fake") or {})
    return None


def notify_names(settings: dict[str, Any]) -> list[str]:
    raw = (settings.get("notify") or {}).get("providers") or []
    names = [n.strip() for n in (raw.split(",") if isinstance(raw, str) else raw) if str(n).strip()]
    bad = [n for n in names if n not in NOTIFY_PROVIDERS]
    if bad:
        raise ValueError(f"unknown notify.providers {bad}; valid: {', '.join(NOTIFY_PROVIDERS)}")
    return names


def make_notifiers(settings: dict[str, Any]) -> list[Notifier]:
    conf = settings.get("notify") or {}
    out: list[Notifier] = []
    for name in notify_names(settings):
        if name == "telegram":
            from .notify_telegram import TelegramNotifier
            out.append(TelegramNotifier(conf.get("telegram") or {}))
        else:
            from .notify_email import EmailNotifier
            out.append(EmailNotifier(conf.get("email") or {}))
    return out
