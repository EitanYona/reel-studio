"""Deterministic LLM with no network: lets the whole pipeline run without a key."""
from __future__ import annotations

import re
from typing import Any

from studio.contracts import LLMResult


def _topic(prompt: str) -> str:
    m = re.search(r"topic\s*[:=]\s*(.+)", prompt, re.IGNORECASE)
    line = (m.group(1) if m else prompt).strip().splitlines()[0] if prompt.strip() else "the topic"
    return line.strip().strip('"\'') or "the topic"


def _speakers(prompt: str) -> list[str]:
    """Names from the prompt's "Speakers you may use" block: a comma list on that line, or the
    `- Name: ...` lines under it. Without that block (a Reel or long video told in dialogue or
    both) two invented characters, plus the narrator for both; else ["Narrator"]."""
    i = prompt.find("Speakers you may use:")
    if i < 0:                                   # a Reel or long video: the writer invents its cast
        if "there is NO narrator" in prompt:
            return ["Mara", "Tobi"]
        if "a narrator and a few characters" in prompt:
            return ["Narrator", "Mara", "Tobi"]
        return ["Narrator"]
    block = prompt[i + len("Speakers you may use:"):].split("\n\n")[0]
    names = re.findall(r"^\s*-\s*([^:\n]+?)\s*:", block, re.MULTILINE)
    if not names:
        first = block.strip().splitlines()[0] if block.strip() else ""
        names = [n.strip() for n in first.split(",")
                 if n.strip() and not n.strip().lower().startswith("none")]
    return names or ["Narrator"]


def _line_props(schema: dict[str, Any]) -> list[str]:
    items = ((schema.get("properties") or {}).get("lines") or {}).get("items") or {}
    return list(items.get("required") or [])


class FakeLLM:
    def check(self) -> str:
        return "fake LLM (no network)"

    def complete_json(self, *, system: str, prompt: str, schema: dict[str, Any],
                      model: str, effort: str, workdir: Any = None) -> LLMResult:
        props = schema.get("properties", {})
        if "arcs" in props:                # studio/bible_write.py: a season bible
            m = re.search(r"exactly (\d+) episodes", prompt)
            n = int(m.group(1)) if m else 5
            niche = re.search(r"^Niche:\s*(.+)$", prompt, re.MULTILINE)
            niche = niche.group(1).strip() if niche else "the channel"
            arcs = []
            for start in range(0, n, 5):
                eps = [{"title": f"Episode {i + 1}", "beats": f"Mara tries step {i + 1} of the plan; it goes wrong.",
                        "cliffhanger": "The door opens." if i + 1 < n else "It worked, but someone saw."}
                       for i in range(start, min(n, start + 5))]
                arcs.append({"title": f"Arc {len(arcs) + 1}", "summary": f"Part {len(arcs) + 1} of the plan.",
                             "episodes": eps})
            data = {"title": "The Long Night", "premise": f"A story about {niche}.",
                    "logline": "Two friends have one night to fix one mistake.",
                    "cast": [{"name": "Mara", "role": "lead", "look": "short red hair, green coat",
                              "wants": "to fix her mistake", "voice": "bf_emma"},
                             {"name": "Tobi", "role": "friend", "look": "tall, grey cap, blue scarf",
                              "wants": "to keep Mara safe", "voice": "am_michael"}],
                    "places": [{"name": "The harbour", "look": "wet stones, one yellow lamp"}],
                    "rules": ["Nobody can leave the town before dawn."], "arcs": arcs}
        elif "lines" in props:
            t = _topic(prompt)
            says = [f"Here is something about {t}.", f"Most people get {t} wrong.",
                    f"The first thing to know about {t} is simple.",
                    "The second thing is where it gets interesting.",
                    f"And that is the real story of {t}."]
            m = re.search(r"(\d+)\s*(?:to|-)\s*\d+\s*lines", prompt)   # honour "12 to 30 lines"
            want = int(m.group(1)) if m else len(says)
            while len(says) < want:
                says.insert(-1, f"Point {len(says) - 2} about {t} follows here.")
            data: dict[str, Any] = {
                "title": t[:60], "hook": says[0],
                "lines": [{"say": s, "screen": " ".join(s.split()[:5])} for s in says],
                "caption": f"All about {t}.", "hashtags": ["#shorts", "#learn"],
            }
            line_props = (props["lines"].get("items") or {}).get("properties") or {}
            if "beat" in line_props:                   # the sample's breakdown
                beats = ["Hook", "The picture", "How it worked", "Rehook", "The turn", "Payoff"]
                for i, ln in enumerate(data["lines"]):
                    ln["beat"] = "Payoff" if i == len(data["lines"]) - 1 else beats[min(i, len(beats) - 2)]
            if "role" in line_props:                   # the sample's roles (studio/topics.py ROLES)
                roles = ["hook", "picture", "how", "rehook", "turn", "payoff"]
                for i, ln in enumerate(data["lines"]):
                    ln["role"] = "payoff" if i == len(data["lines"]) - 1 else roles[min(i, len(roles) - 2)]
            if "speaker" in _line_props(schema):       # told in dialogue (or both)
                who = _speakers(prompt)
                for i, line in enumerate(data["lines"]):
                    line["speaker"] = who[i % len(who)]
        elif "episodes" in props:
            t = _topic(prompt)
            m = re.search(r"exactly (\d+) episodes", prompt)
            n = int(m.group(1)) if m else 3
            data = {"series_title": t[:60], "logline": f"A short series about {t}.",
                    "episodes": [{"title": f"Part {i + 1}", "summary": f"Part {i + 1} of the story about {t}."}
                                 for i in range(n)]}
        elif "brief" in props and "suggested_ending" not in props:   # studio/topics.py research
            niche = re.search(r"^Niche:\s*(.+)$", prompt, re.MULTILINE)
            niche = niche.group(1).strip() if niche else "the channel"
            data = {"brief": f"- What works in {niche}: real stories with a turn.\n- Overdone: listicles.",
                    "sources": [],
                    "trending": [{"what": f"A new find in {niche}", "when": "2026-11",
                                  "why": "People are talking about it.", "url": "https://example.com/news"}]}
        elif "topics" in props and (props["topics"].get("items") or {}).get("type") == "object":
            m = re.search(r"exactly (\d+) topic ideas", prompt)        # studio/topics.py propose
            n = int(m.group(1)) if m else 3
            niche = re.search(r"^Niche:\s*(.+)$", prompt, re.MULTILINE)
            niche = niche.group(1).strip() if niche else "the channel"
            seen = len(re.findall(r"^- ", prompt, re.MULTILINE))
            data = {"topics": [{"topic": f"{niche}: idea {seen + i}", "why": f"A fake reason {seen + i}."}
                               for i in range(1, n + 1)]}
        elif "topics" in props:            # studio/topics.py: numbered on from the existing ones
            m = re.search(r"exactly (\d+) new topics", prompt)
            n = int(m.group(1)) if m else 5
            niche = re.search(r"^Niche:\s*(.+)$", prompt, re.MULTILINE)
            niche = niche.group(1).strip() if niche else "the channel"
            have = re.search(r"already has (\d+) existing topics", prompt)
            start = int(have.group(1)) + 1 if have else 1
            data = {"topics": [f"{niche}: idea {i}" for i in range(start, start + n)]}
        elif "suggested_ending" in props:  # studio/website.py: the brief from the pages
            urls = re.findall(r"<(https?://[^>\s]+)>", prompt)
            link = next((u for u in urls if "news" in u or "shop" in u), urls[0] if urls else "")
            data = {"summary": {"topic": "a fake site", "audience": "everyone", "tone": "plain",
                                "avoid": "prices", "promote": ["the newsletter"],
                                "links": [{"url": link, "label": "Newsletter"}] if link else []},
                    "suggested_ending": {"kind": "link" if link else "follow",
                                         "line": "The whole story is in my newsletter.", "url": link},
                    "brief": "## What it promotes\n- The newsletter."}
        elif "read_as" in props:           # studio/ideas.py parse
            text = prompt.split("\n\n", 1)[-1].strip()
            data = {"niche": text[:60], "audience": "curious adults", "tone": "dry", "avoid": "",
                    "language": "he" if any("\u0590" <= c <= "\u05ff" for c in text) else "en", "idea": text[:200], "read_as": ["true stories", "for grown-ups"]}
        elif "reply" in props:             # studio/ideas.py chat
            n = prompt.count("Them:")
            data = {"reply": "Who is it for?" if n < 2 else "Here is my proposal.",
                    "draft": "" if n < 2 else "True history stories for grown-ups, told dry.",
                    "suggestions": ["Grown-ups", "Teens", "Kids"] if n < 2 else []}
        elif set(props) == {"text"}:       # studio/ideas.py refine
            text = prompt.split("The text:\n\n", 1)[-1].strip()
            data = {"text": text.upper() if "Fix spelling" not in prompt else text}
        elif "passed" in props:
            data = {"passed": True, "notes": []}
        else:
            data = {}
        return LLMResult(data=data, model=f"fake:{model}", input_tokens=0, output_tokens=0, usd=0.0)
