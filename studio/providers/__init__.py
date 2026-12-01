"""Provider factories. Each picks an implementation by settings[<section>]["provider"].

Every provider may also expose `check() -> str` (raises on failure), used by `studio doctor`.
"""
from __future__ import annotations

from typing import Any

from studio.contracts import LLM, TTS, Agent, Storage

LLM_PROVIDERS = ("anthropic", "claude-code", "fake")
TTS_PROVIDERS = ("kokoro", "fake")
STORAGE_PROVIDERS = ("local",)
AGENT_PROVIDERS = ("claude-code", "fake")


def _pick(settings: dict[str, Any], section: str, valid: tuple[str, ...]) -> tuple[str, dict[str, Any]]:
    conf = settings.get(section) or {}
    name = conf.get("provider")
    if name not in valid:
        raise ValueError(f"unknown {section}.provider {name!r}; valid: {', '.join(valid)}")
    return name, conf


def make_llm(settings: dict[str, Any]) -> LLM:
    name, conf = _pick(settings, "llm", LLM_PROVIDERS)
    if name == "anthropic":
        from .llm_anthropic import AnthropicLLM
        return AnthropicLLM(conf)
    if name == "claude-code":
        from .llm_claude_code import ClaudeCodeLLM
        return ClaudeCodeLLM(conf)
    from .llm_fake import FakeLLM
    return FakeLLM()


def make_tts(settings: dict[str, Any]) -> TTS:
    name, conf = _pick(settings, "tts", TTS_PROVIDERS)
    if name == "kokoro":
        from .tts_kokoro import KokoroTTS
        return KokoroTTS(conf["url"])
    from .tts_fake import FakeTTS
    return FakeTTS()


def make_storage(settings: dict[str, Any]) -> Storage:
    name, conf = _pick(settings, "storage", STORAGE_PROVIDERS)
    from .storage_local import LocalStorage
    return LocalStorage(conf["path"])


def make_agent(settings: dict[str, Any]) -> Agent:
    """Agents with tools (channels with agent steps). settings `agent.provider`, default claude-code."""
    conf = dict(settings.get("agent") or {})
    conf.setdefault("provider", "claude-code")
    name, conf = _pick({"agent": conf}, "agent", AGENT_PROVIDERS)
    if name == "claude-code":
        from .agent_claude_code import ClaudeCodeAgent
        return ClaudeCodeAgent(conf)
    from .agent_fake import FakeAgent
    return FakeAgent()
