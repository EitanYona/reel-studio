"""Deterministic LLM with no network: lets the whole pipeline run without a key."""
from __future__ import annotations

import re
from typing import Any

from studio.contracts import LLMResult


def _topic(prompt: str) -> str:
    m = re.search(r"topic\s*[:=]\s*(.+)", prompt, re.IGNORECASE)
    line = (m.group(1) if m else prompt).strip().splitlines()[0] if prompt.strip() else "the topic"
    return line.strip().strip('"\'') or "the topic"


class FakeLLM:
    def check(self) -> str:
        return "fake LLM (no network)"

    def complete_json(self, *, system: str, prompt: str, schema: dict[str, Any],
                      model: str, effort: str) -> LLMResult:
        props = schema.get("properties", {})
        if "lines" in props:
            t = _topic(prompt)
            says = [f"Here is something about {t}.", f"Most people get {t} wrong.",
                    f"The first thing to know about {t} is simple.",
                    "The second thing is where it gets interesting.",
                    f"Follow for more on {t}."]
            data: dict[str, Any] = {
                "title": t[:60], "hook": says[0],
                "lines": [{"say": s, "screen": " ".join(s.split()[:5])} for s in says],
                "caption": f"All about {t}.", "hashtags": ["#shorts", "#learn"],
            }
        elif "passed" in props:
            data = {"passed": True, "notes": []}
        else:
            data = {}
        return LLMResult(data=data, model=f"fake:{model}", input_tokens=0, output_tokens=0, usd=0.0)
