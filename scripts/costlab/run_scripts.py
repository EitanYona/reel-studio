"""Script test: write and review every topic with one setup, the way the workers do, and record what
each call cost. Part of the cost lab (scripts/costlab/README.md).

The real stage handlers run (studio.stages.script and .review) with the artifacts kept in memory,
rewrite rounds included (review.max_rounds). Claude is the host's own login (`claude -p`), so on a
subscription nothing is billed; the dollars are what the same tokens cost on the API.

  .venv/bin/python scripts/costlab/run_scripts.py --name today --topics scripts/costlab/topics_en.txt
  .venv/bin/python scripts/costlab/run_scripts.py --name opus-medium --writer-effort medium ...

Writes runs/<name>/results.jsonl (one line per topic: the final script, every call's usage, the
review rounds, the code checks and the referee's fact check) and runs/<name>/setup.json.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from studio import config, stages  # noqa: E402
from studio.contracts import ProviderError  # noqa: E402
from studio.providers.llm_claude_code import ClaudeCodeLLM  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
import checks  # noqa: E402

RUNS = Path(__file__).parent / "runs"


def make_channel(template: str, fmt: str, language: str, niche: str | None, audience: str | None,
                 tmp: Path) -> dict[str, Any]:
    """A channel made from templates/<template>, as `channel create` would, in a temp folder."""
    src = ROOT / "templates" / template
    dst = tmp / "costlab"
    shutil.copytree(src, dst)
    ch = config.load_channel(dst / "channel.yaml")
    ch["slug"], ch["dir"], ch["language"] = "costlab", dst, language
    if niche:
        ch["niche"] = niche
    if audience:
        ch["audience"] = audience
    return config.channel_view(ch, fmt) if ch.get("formats") else ch


def run_topic(topic: str, channel: dict[str, Any], settings: dict[str, Any], llm, max_rounds: int,
              referee: dict[str, str] | None) -> dict[str, Any]:
    """Script, review, and rewrites until the review passes or the rounds run out (like advance)."""
    arts: dict[str, tuple[dict, dict[str, Path]]] = {}
    calls: list[dict[str, Any]] = []
    work = Path(tempfile.mkdtemp(prefix="costlab-"))
    pipe = {e["stage"]: e for e in channel["pipeline"]}

    def save(kind, files, meta):
        keep = work / f"{kind}-{len(calls)}"
        keep.mkdir()
        arts[kind] = (meta, {n: Path(shutil.copy(p, keep / n)) for n, p in files.items()})

    def ctx_for(stage):
        def add_cost(result):
            calls.append({"stage": stage, **{k: v for k, v in asdict(result).items() if k != "data"}})
        return SimpleNamespace(story={"id": 0, "topic": topic, "meta": {}}, channel=channel, settings=settings,
                               workdir=work, llm=llm, stage=pipe[stage], load_artifact=arts.get,
                               save_artifact=save, add_cost=add_cost, conn=None, extra={})

    reviews, error = [], None
    began = time.monotonic()
    try:
        for _ in range(max_rounds + 1):
            stages.script(ctx_for("script"))
            stages.review(ctx_for("review"))
            meta = arts["review"][0]
            reviews.append({"passed": meta["passed"], "notes": meta["notes"]})
            if meta["passed"]:
                break
    except ProviderError as exc:
        error = str(exc)
    script = json.loads(arts["script"][1]["script.json"].read_text()) if "script" in arts else None
    out = {"topic": topic, "script": script, "reviews": reviews, "passed": bool(reviews and reviews[-1]["passed"]),
           "rounds": len(reviews), "calls": calls, "usd": round(sum(c["usd"] for c in calls), 5),
           "seconds": round(time.monotonic() - began, 1), "error": error}
    if script:
        out["checks"] = checks.mechanical(script, channel)
        if referee:
            out["referee"] = checks.fact_check(llm, script, channel, **referee)
    shutil.rmtree(work, ignore_errors=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", required=True, help="this setup's name (runs/<name>/)")
    ap.add_argument("--topics", required=True, help="one topic per line")
    ap.add_argument("--template", default="niche", help="templates/<template> (default niche, what channel create uses)")
    ap.add_argument("--format", default="shorts")
    ap.add_argument("--language", default="en")
    ap.add_argument("--niche", default=None)
    ap.add_argument("--audience", default=None)
    ap.add_argument("--writer-model", default=None, help="default: studio.yaml llm.models.write")
    ap.add_argument("--writer-effort", default=None, help="default: studio.yaml llm.effort.write")
    ap.add_argument("--reviewer-model", default=None, help="default: studio.yaml llm.models.check")
    ap.add_argument("--reviewer-effort", default=None, help="default: studio.yaml llm.effort.check")
    ap.add_argument("--rounds", type=int, default=None, help="rewrite rounds (default: the channel's review.max_rounds)")
    ap.add_argument("--referee-model", default="claude-opus-5-5", help="the fixed fact checker; never change it between runs")
    ap.add_argument("--referee-effort", default="high")
    ap.add_argument("--no-referee", action="store_true")
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="only the first N topics (a trial run)")
    a = ap.parse_args()

    import os
    os.environ.setdefault("DATABASE_URL", "postgresql://unused")
    settings = config.load_settings(ROOT / "studio.yaml")
    llm_conf = settings["llm"]
    models, effort = dict(llm_conf.get("models") or {}), dict(llm_conf.get("effort") or {})
    models["write"] = a.writer_model or models.get("write")
    models["check"] = a.reviewer_model or models.get("check")
    effort["write"] = a.writer_effort or effort.get("write")
    effort["check"] = a.reviewer_effort or effort.get("check")
    settings["llm"] = {**llm_conf, "provider": "claude-code", "models": models, "effort": effort}

    topics = [t.strip() for t in Path(a.topics).read_text().splitlines() if t.strip()]
    if a.limit:
        topics = topics[: a.limit]
    tmp = Path(tempfile.mkdtemp(prefix="costlab-ch-"))
    channel = make_channel(a.template, a.format, a.language, a.niche, a.audience, tmp)
    rounds = a.rounds if a.rounds is not None else int((channel.get("review") or {}).get("max_rounds", 2))
    referee = None if a.no_referee else {"model": a.referee_model, "effort": a.referee_effort}
    llm = ClaudeCodeLLM({"timeout_seconds": 900})

    out_dir = RUNS / a.name
    out_dir.mkdir(parents=True, exist_ok=True)
    setup = {"name": a.name, "models": models, "effort": effort, "rounds": rounds, "template": a.template,
             "format": a.format, "language": a.language, "niche": channel.get("niche"),
             "audience": channel.get("audience"), "referee": referee, "topics": a.topics, "n": len(topics)}
    (out_dir / "setup.json").write_text(json.dumps(setup, indent=1, ensure_ascii=False))
    done = {json.loads(l)["topic"] for l in (out_dir / "results.jsonl").read_text().splitlines()} \
        if (out_dir / "results.jsonl").exists() else set()
    todo = [t for t in topics if t not in done]
    print(f"{a.name}: {len(todo)} topics to run ({len(done)} already done)", flush=True)
    with ThreadPoolExecutor(max_workers=a.parallel) as pool, (out_dir / "results.jsonl").open("a") as f:
        futs = {pool.submit(run_topic, t, channel, settings, llm, rounds, referee): t for t in todo}
        for n, fut in enumerate(as_completed(futs), 1):
            try:
                r = fut.result()
            except Exception as exc:  # noqa: BLE001 - one topic failing never stops the run
                r = {"topic": futs[fut], "error": f"{type(exc).__name__}: {exc}", "calls": [], "usd": 0}
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            print(f"  {n}/{len(todo)} {r['topic'][:50]:<50} rounds={r.get('rounds')} ${r['usd']:.3f}"
                  f"{'  ERROR ' + r['error'][:80] if r.get('error') else ''}", flush=True)
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
