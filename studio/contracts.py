"""Shared contracts between the core, the providers and the renderer.

Every module codes against these shapes. Change them only together with every caller.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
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
                      model: str, effort: str, workdir: Path | None = None) -> LLMResult:
        """One call, structured JSON out. Raises ProviderError on failure or refusal.
        workdir: this job's private temp folder; an agent-style provider must run inside it."""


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


@dataclass
class PublishRequest:
    """One video to post on one or more platforms at `when`."""
    story_id: int
    channel: str                    # channel slug
    title: str
    caption: str                    # post text, hashtags included
    video: Path                     # final.mp4
    cover: Path | None
    when: datetime                  # timezone-aware slot time
    platforms: list[dict[str, Any]] # channel.yaml publish.platforms entries, passed through


@dataclass
class PublishResult:
    ref: str                        # provider's id for the scheduled post(s), stored for retries
    detail: dict[str, Any] = field(default_factory=dict)


class Publisher(Protocol):
    def publish(self, req: PublishRequest) -> PublishResult:
        """Schedule the post at req.when. Raises ProviderError (429/5xx retryable)."""


@dataclass
class PublishedPost:
    """One scheduled post (a `posts` row with a ref): what a metrics source needs to find it again."""
    story_id: int
    channel: str                    # channel slug
    provider: str                   # posts.provider, e.g. "postiz"
    ref: str                        # posts.ref: exactly what PublishResult.ref returned
    detail: dict[str, Any]          # posts.detail: exactly what PublishResult.detail returned
    slot_at: datetime               # when it goes out (timezone-aware)
    platforms: list[str] = field(default_factory=list)   # channel.yaml publish.platforms names


@dataclass
class Metrics:
    """Numbers for one post on one platform at one moment. None = the platform does not give it."""
    platform: str                   # youtube | instagram | facebook | tiktok | ...
    fetched_at: datetime            # timezone-aware
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    saves: int | None = None
    avg_watch_seconds: float | None = None
    retention: float | None = None          # average share of the video watched, 0..1
    follower_delta: int | None = None       # followers gained from this post, when the platform says
    url: str | None = None                  # public link, when known
    raw: dict[str, Any] = field(default_factory=dict)   # the provider's numbers as returned (no secrets)


class MetricsSource(Protocol):
    def fetch_metrics(self, post: PublishedPost) -> list[Metrics]:
        """One Metrics per platform the post is live on. [] when nothing is live yet.
        Raises ProviderError (429/5xx retryable). A Publisher may implement this too."""


class Notifier(Protocol):
    def send(self, *, text: str, video: Path | None = None) -> None:
        """Best effort message to the owner. video, when given, is attached if the service allows
        (fall back to text only when it is too large). Raises on failure; callers swallow it."""


class ProviderError(Exception):
    """A provider failed. retryable=True means the job may run again."""
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class Defer(Exception):
    """Not now: put the job back in the queue until `until`, without using up an attempt
    (no free posting slot yet, budget reached, earlier episode not out yet)."""
    def __init__(self, until: datetime, reason: str):
        super().__init__(reason)
        self.until = until
        self.reason = reason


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
    publisher: Publisher | None = None
    stage: dict[str, Any] = field(default_factory=dict)   # this job's pipeline entry
    # filled by the worker:
    load_artifact: Any = None      # (kind) -> (meta: dict, files: dict[name, Path]) | None
    save_artifact: Any = None      # (kind, files: dict[name, Path], meta: dict) -> None
    add_cost: Any = None           # (LLMResult) -> None
    notify: Any = None             # (event: str, text: str, video: Path | None = None) -> None, never raises
    conn: Any = None               # psycopg connection, for stages that keep their own rows (publish)
    spawn_episodes: Any = None     # (outline: dict) -> list[int]: queue one story per later episode
    extra: dict[str, Any] = field(default_factory=dict)
