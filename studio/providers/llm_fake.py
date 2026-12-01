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
                      model: str, effort: str, workdir: Any = None) -> LLMResult:
        props = schema.get("properties", {})
        if "lines" in props:
            t = _topic(prompt)
            says = [f"Here is something about {t}.", f"Most people get {t} wrong.",
                    f"The first thing to know about {t} is simple.",
                    "The second thing is where it gets interesting.",
                    f"Follow for more on {t}."]
            m = re.search(r"(\d+)\s*(?:to|-)\s*\d+\s*lines", prompt)   # honour "12 to 30 lines"
            want = int(m.group(1)) if m else len(says)
            while len(says) < want:
                says.insert(-1, f"Point {len(says) - 2} about {t} follows here.")
            data: dict[str, Any] = {
                "title": t[:60], "hook": says[0],
                "lines": [{"say": s, "screen": " ".join(s.split()[:5])} for s in says],
                "caption": f"All about {t}.", "hashtags": ["#shorts", "#learn"],
            }
        elif "episodes" in props:
            t = _topic(prompt)
            m = re.search(r"exactly (\d+) episodes", prompt)
            n = int(m.group(1)) if m else 3
            data = {"series_title": t[:60], "logline": f"A short series about {t}.",
                    "episodes": [{"title": f"Part {i + 1}", "summary": f"Part {i + 1} of the story about {t}."}
                                 for i in range(n)]}
        elif "topics" in props:            # studio/topics.py: numbered on from the existing ones
            m = re.search(r"exactly (\d+) new topics", prompt)
            n = int(m.group(1)) if m else 5
            niche = re.search(r"^Niche:\s*(.+)$", prompt, re.MULTILINE)
            niche = niche.group(1).strip() if niche else "the channel"
            have = re.search(r"already has (\d+) existing topics", prompt)
            start = int(have.group(1)) + 1 if have else 1
            data = {"topics": [f"{niche}: idea {i}" for i in range(start, start + n)]}
        elif "passed" in props:
            data = {"passed": True, "notes": []}
        else:
            data = {}
        return LLMResult(data=data, model=f"fake:{model}", input_tokens=0, output_tokens=0, usd=0.0)
