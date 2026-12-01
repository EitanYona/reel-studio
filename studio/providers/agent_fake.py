"""A scripted agent for tests and dry runs: no model, no tools.

`act(prompt, cwd, resume) -> str` does the agent's work (writes files under cwd) and returns its
report. Without one, the agent only reports "ok".
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from studio.contracts import AgentResult


class FakeAgent:
    def __init__(self, act: Callable[[str, Path, str | None], str] | None = None):
        self.act = act
        self.calls: list[dict] = []

    def check(self) -> str:
        return "fake agent"

    def run(self, *, prompt, cwd, model, effort, tools, timeout, resume=None, system=None, env=None):
        n = len(self.calls) + 1
        self.calls.append({"prompt": prompt, "cwd": Path(cwd), "model": model, "tools": list(tools),
                           "resume": resume})
        text = self.act(prompt, Path(cwd), resume) if self.act else "ok"
        return AgentResult(text=text, session_id=resume or f"fake-{n}", model=f"fake-{model}",
                           input_tokens=0, output_tokens=0, usd=0.0)
