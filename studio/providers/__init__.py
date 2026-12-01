"""Provider factories. Each picks an implementation by settings[<section>]["provider"].

Every provider may also expose `check() -> str` (raises on failure), used by `studio doctor`.
"""
from __future__ import annotations

from typing import Any

from studio.contracts import LLM, TTS, Agent, MetricsSource, Notifier, Publisher, Storage

LLM_PROVIDERS = ("anthropic", "claude-code", "fake")
TTS_PROVIDERS = ("kokoro", "openai", "fake")
STORAGE_PROVIDERS = ("local", "s3")
AGENT_PROVIDERS = ("claude-code", "fake")
PUBLISH_PROVIDERS = ("none", "postiz", "fake")
NOTIFY_PROVIDERS = ("telegram", "email")
METRICS_PROVIDERS = ("auto", "none", "fake")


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
    if name == "openai":
        from .tts_openai import OpenAITTS
        return OpenAITTS(conf.get("openai") or {})
    from .tts_fake import FakeTTS
    return FakeTTS()


def make_storage(settings: dict[str, Any]) -> Storage:
    name, conf = _pick(settings, "storage", STORAGE_PROVIDERS)
    if name == "s3":
        from .storage_s3 import S3Storage
        return S3Storage(conf.get("s3") or {})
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


def make_publisher(settings: dict[str, Any]) -> Publisher | None:
    """None when publish.provider is none: the publish stage then records "not posted"."""
    if not (settings.get("publish") or {}).get("provider"):
        return None
    name, conf = _pick(settings, "publish", PUBLISH_PROVIDERS)
    if name == "postiz":
        from .publish_postiz import PostizPublisher
        return PostizPublisher(conf.get("postiz") or {})
    if name == "fake":
        from .publish_fake import FakePublisher
        return FakePublisher(conf.get("fake") or {})
    return None


def make_metrics(settings: dict[str, Any]) -> MetricsSource | None:
    """Where post numbers come from. settings `metrics.provider`, default auto: the publisher,
    when it can read numbers (Postiz). None = no numbers."""
    conf = dict(settings.get("metrics") or {})
    conf["provider"] = conf.get("provider") or "auto"
    name, conf = _pick({"metrics": conf}, "metrics", METRICS_PROVIDERS)
    if name == "fake":
        from .metrics_fake import FakeMetrics
        return FakeMetrics(conf.get("fake") or {})
    if name == "auto":
        pub = make_publisher(settings)
        return pub if callable(getattr(pub, "fetch_metrics", None)) else None  # type: ignore[return-value]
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
