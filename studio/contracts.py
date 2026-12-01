"""Shared contracts between the core, the providers and the renderer.

Every module codes against these shapes. Change them only together with every caller.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, TypedDict


# ---------- data shapes ----------

class Line(TypedDict):
    say: str      # the narration for this line, numbers spelled out
    screen: str   # short on-screen headline for this line (max ~6 words)


class Script(TypedDict):
    """What the writer stage produces (artifact kind 'script', file script.json)."""
    title: str
    hook: str            # the first spoken line, also lines[0].say
    lines: list[Line]    # 4-8 lines; " ".join(l["say"]) is the full narration
    caption: str         # social post text
    hashtags: list[str]


class Review(TypedDict):
    """What the review stage produces (artifact kind 'review', file review.json)."""
    passed: bool
    notes: list[str]     # what to fix when passed is False


class Word(TypedDict):
    word: str
    start: float  # seconds from the start of the audio
    end: float


@dataclass
class LLMResult:
    data: dict[str, Any]   # parsed JSON matching the requested schema
    model: str
    input_tokens: int
    output_tokens: int
    usd: float             # estimated from settings llm.prices_usd_per_mtok, 0 when unknown


@dataclass
class AgentResult:
    """One agent run with tools (see Agent)."""
    text: str              # the agent's final report
    session_id: str        # resume the same agent with Agent.run(resume=session_id)
    model: str
    input_tokens: int
    output_tokens: int
    usd: float


@dataclass
class RenderResult:
    video: Path   # final.mp4, 9:16, H.264 + AAC
    cover: Path   # cover.jpg


# ---------- providers ----------

class LLM(Protocol):
    def complete_json(self, *, system: str, prompt: str, schema: dict[str, Any],
                      model: str, effort: str) -> LLMResult:
        """One call, structured JSON out. Raises ProviderError on failure or refusal."""


class Agent(Protocol):
    def run(self, *, prompt: str, cwd: Path, model: str, effort: str, tools: list[str],
            timeout: float, resume: str | None = None, system: str | None = None,
            env: dict[str, str] | None = None) -> AgentResult:
        """An agent that may use tools (read/write files in cwd, run commands, search the web)
        until it reports. tools = built-in tool names ([] = none). Raises ProviderError."""


class TTS(Protocol):
    def synthesize(self, *, text: str, voice: str, speed: float, out_path: Path) -> list[Word]:
        """Writes audio to out_path (.mp3) and returns word timings."""


class Storage(Protocol):
    def put(self, key: str, local_path: Path) -> None: ...
    def get(self, key: str, local_path: Path) -> None: ...
    def exists(self, key: str) -> bool: ...


class ProviderError(Exception):
    """A provider failed. retryable=True means the job may run again."""
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


# ---------- renderer ----------

class Renderer(Protocol):
    def __call__(self, *, script: Script, audio: Path, words: list[Word],
                 out_dir: Path, video: dict[str, Any]) -> RenderResult:
        """video = the channel's `video:` config block."""


# ---------- stage context (built by the worker, used by stage handlers) ----------

@dataclass
class StageContext:
    story: dict[str, Any]          # row from stories
    channel: dict[str, Any]        # parsed channel.yaml + {"slug", "dir": Path}
    settings: dict[str, Any]       # parsed studio.yaml
    workdir: Path                  # empty temp folder for this job
    llm: LLM
    tts: TTS
    storage: Storage
    render: Renderer
    # filled by the worker:
    load_artifact: Any = None      # (kind) -> (meta: dict, files: dict[name, Path]) | None
    save_artifact: Any = None      # (kind, files: dict[name, Path], meta: dict) -> None
    add_cost: Any = None           # (LLMResult) -> None
    extra: dict[str, Any] = field(default_factory=dict)
