"""Compare script-test setups side by side: what a script costs and how good it is.

  .venv/bin/python scripts/costlab/summary.py today opus-medium sonnet-writer [--json]

Per setup (runs/<name>/results.jsonl): scripts finished, $ per script (mean, median, p90, max: the
script and review calls with every rewrite round; the referee is the lab's cost, not the product's),
writer and reviewer output tokens, how many passed review on the first try and in the end, how many
broke a rule the code can check, and the referee's fact errors ("wrong" and "doubtful" per script).
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

RUNS = Path(__file__).parent / "runs"


def load(name: str) -> list[dict]:
    return [json.loads(l) for l in (RUNS / name / "results.jsonl").read_text().splitlines() if l.strip()]


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else 0.0


def summarize(name: str) -> dict:
    rows = load(name)
    ok = [r for r in rows if not r.get("error") and r.get("script")]
    usd = [r["usd"] for r in ok]

    def out_tokens(stage):
        return [sum(c["output_tokens"] for c in r["calls"] if c["stage"] == stage) for r in ok]

    ref = [r["referee"] for r in ok if "referee" in r and "error" not in r["referee"]]
    return {
        "name": name, "setup": json.loads((RUNS / name / "setup.json").read_text()),
        "topics": len(rows), "errors": len(rows) - len(ok),
        "usd_per_script": {"mean": round(statistics.mean(usd), 4) if usd else 0,
                           "median": round(statistics.median(usd), 4) if usd else 0,
                           "p90": round(pct(usd, 0.9), 4), "max": round(max(usd, default=0), 4)},
        "writer_out_tokens": round(statistics.mean(out_tokens("script")), 0) if ok else 0,
        "reviewer_out_tokens": round(statistics.mean(out_tokens("review")), 0) if ok else 0,
        "passed_first_try": sum(bool(r["reviews"]) and r["reviews"][0]["passed"] for r in ok),
        "passed_in_the_end": sum(r["passed"] for r in ok),
        "rewrites": sum(max(0, r["rounds"] - 1) for r in ok),
        "rule_breaks": sum(not r["checks"]["ok"] for r in ok),
        "rule_break_kinds": sorted({f.split(":")[-1].strip() if f.startswith("line") else f.split(":")[0]
                                    for r in ok for f in r["checks"]["fails"]}),
        "seconds_per_script": round(statistics.mean(r["seconds"] for r in ok), 1) if ok else 0,
        "referee_checked": len(ref),
        "wrong_per_script": round(sum(x["wrong"] for x in ref) / len(ref), 3) if ref else None,
        "doubtful_per_script": round(sum(x["doubtful"] for x in ref) / len(ref), 3) if ref else None,
        "scripts_with_a_wrong_fact": sum(x["wrong"] > 0 for x in ref),
    }


def main() -> int:
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = [summarize(n) for n in names]
    if "--json" in sys.argv:
        print(json.dumps(out, indent=1))
        return 0
    base = out[0]["usd_per_script"]["mean"] if out else 0
    for s in out:
        u, n = s["usd_per_script"], s["topics"] - s["errors"]
        m = s["setup"]["models"]
        e = s["setup"]["effort"]
        print(f"\n{s['name']}: writer {m['write']}/{e['write']}, reviewer {m['check']}/{e['check']}, "
              f"{s['setup']['rounds']} rounds")
        print(f"  $/script  mean {u['mean']:.4f}  median {u['median']:.4f}  p90 {u['p90']:.4f}  max {u['max']:.4f}"
              + (f"  ({u['mean'] / base:.0%} of {out[0]['name']})" if base and s is not out[0] else ""))
        print(f"  tokens out  writer {s['writer_out_tokens']:.0f}  reviewer {s['reviewer_out_tokens']:.0f}"
              f"   {s['seconds_per_script']} s per script")
        print(f"  review  passed first try {s['passed_first_try']}/{n}, in the end {s['passed_in_the_end']}/{n},"
              f" {s['rewrites']} rewrites")
        print(f"  rules broken  {s['rule_breaks']}/{n}  {', '.join(s['rule_break_kinds'])}")
        print(f"  facts  wrong {s['wrong_per_script']} per script ({s['scripts_with_a_wrong_fact']} scripts),"
              f" doubtful {s['doubtful_per_script']}   [{s['referee_checked']} checked]")
        if s["errors"]:
            print(f"  ERRORS {s['errors']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
