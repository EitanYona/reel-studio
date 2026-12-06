"""A blind A/B sheet: the scripts of two setups for the same topics, side by side, sides shuffled, no
names. You pick the better one (or "same") and download your answers; score.py reads them with the
key this writes next to the sheet, which the page never sees.

  .venv/bin/python scripts/costlab/blind.py today opus-medium [--n 20] [--seed 7]
  open scripts/costlab/runs/blind-today-vs-opus-medium/sheet.html
  .venv/bin/python scripts/costlab/score.py runs/blind-today-vs-opus-medium ~/Downloads/blind-answers.json
"""
from __future__ import annotations

import argparse
import html
import json
import random
from pathlib import Path

RUNS = Path(__file__).parent / "runs"


def scripts_of(name: str) -> dict[str, dict]:
    rows = [json.loads(l) for l in (RUNS / name / "results.jsonl").read_text().splitlines() if l.strip()]
    return {r["topic"]: r["script"] for r in rows if r.get("script") and not r.get("error")}


def card(script: dict) -> str:
    e = html.escape
    lines = "".join(f"<li><p>{e(str(l.get('say') or ''))}</p>"
                    + (f"<small>on screen: {e(str(l.get('screen')))}</small>" if l.get("screen") else "") + "</li>"
                    for l in script.get("lines") or [])
    words = sum(len(str(l.get("say") or "").split()) for l in script.get("lines") or [])
    return (f"<h3>{e(str(script.get('title') or ''))}</h3><ol>{lines}</ol>"
            f"<p class=cap>{e(str(script.get('caption') or ''))}</p>"
            f"<p class=meta>{words} words · {' '.join(e(str(t)) for t in script.get('hashtags') or [])}</p>")


PAGE = """<!DOCTYPE html><html lang=en><meta charset=utf-8><title>Blind script test</title>
<style>
body{{font:15px/1.5 system-ui,sans-serif;max-width:1200px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}}
.pair{{border-top:1px solid #ddd;padding:1.5rem 0}} .topic{{font-weight:600;font-size:1.05rem}}
.sides{{display:grid;grid-template-columns:1fr 1fr;gap:1.5rem;margin:.75rem 0}}
.side{{background:#f6f6f4;border-radius:8px;padding:1rem}} .side h3{{margin:0 0 .5rem;font-size:1rem}}
ol{{padding-left:1.25rem;margin:0}} li p{{margin:.25rem 0 0}} small{{color:#666}}
.cap{{color:#333;font-style:italic}} .meta{{color:#777;font-size:.85rem}}
.pick label{{margin-right:1.25rem;cursor:pointer}} textarea{{width:100%;margin-top:.5rem;font:inherit}}
.bar{{position:sticky;bottom:0;background:#fff;border-top:1px solid #ddd;padding:.75rem 0;display:flex;gap:1rem;align-items:center}}
button{{font:inherit;padding:.5rem 1rem;border-radius:6px;border:1px solid #333;background:#1a1a1a;color:#fff;cursor:pointer}}
</style>
<h1>Which script is better?</h1>
<p>Each topic has two scripts written by different setups, in random order. Pick the one you would rather
post (hook, clarity, facts, would people watch to the end), or "about the same". Your picks stay in this
page until you download them.</p>
{pairs}
<div class=bar><button id=dl>Download my answers</button><span id=count></span></div>
<script>
const KEY = "costlab-{sheet}";
const saved = JSON.parse(localStorage.getItem(KEY) || "{{}}");
const inputs = document.querySelectorAll("input[type=radio], textarea");
function count() {{
  const n = document.querySelectorAll(".pair").length;
  const done = new Set([...document.querySelectorAll("input[type=radio]:checked")].map(i => i.name)).size;
  document.getElementById("count").textContent = done + " of " + n + " answered";
}}
inputs.forEach(i => {{
  const k = i.name;
  if (i.type === "radio" && saved[k] === i.value) i.checked = true;
  if (i.tagName === "TEXTAREA" && saved[k]) i.value = saved[k];
  i.addEventListener("input", () => {{ saved[k] = i.value; localStorage.setItem(KEY, JSON.stringify(saved)); count(); }});
}});
count();
document.getElementById("dl").onclick = () => {{
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify({{sheet: "{sheet}", answers: saved}}, null, 1)], {{type: "application/json"}}));
  a.download = "blind-answers.json"; a.click();
}};
</script></html>"""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--n", type=int, default=20, help="how many topics (default 20)")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    sa, sb = scripts_of(a.a), scripts_of(a.b)
    rnd = random.Random(a.seed)
    topics = sorted(set(sa) & set(sb))
    rnd.shuffle(topics)
    topics = topics[: a.n]
    sheet = f"blind-{a.a}-vs-{a.b}"
    out = RUNS / sheet
    out.mkdir(parents=True, exist_ok=True)
    key, pairs = {}, []
    for i, t in enumerate(topics, 1):
        left_is_a = rnd.random() < 0.5
        left, right = (sa[t], sb[t]) if left_is_a else (sb[t], sa[t])
        key[f"p{i}"] = {"topic": t, "left": a.a if left_is_a else a.b, "right": a.b if left_is_a else a.a}
        pairs.append(
            f"<div class=pair><div class=topic>{i}. {html.escape(t)}</div>"
            f"<div class=sides><div class=side>{card(left)}</div><div class=side>{card(right)}</div></div>"
            f"<div class=pick><label><input type=radio name=p{i} value=left> Left is better</label>"
            f"<label><input type=radio name=p{i} value=same> About the same</label>"
            f"<label><input type=radio name=p{i} value=right> Right is better</label></div>"
            f"<textarea name=p{i}-note rows=1 placeholder='why (optional)'></textarea></div>")
    (out / "sheet.html").write_text(PAGE.format(pairs="\n".join(pairs), sheet=sheet))
    (out / "key.json").write_text(json.dumps({"a": a.a, "b": a.b, "pairs": key}, indent=1, ensure_ascii=False))
    print(f"{len(topics)} pairs: {out / 'sheet.html'} (key in key.json; don't open it before you finish)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
