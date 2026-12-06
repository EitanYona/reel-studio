"""Read the answers of a blind sheet with its key: how often each setup won.

  .venv/bin/python scripts/costlab/score.py scripts/costlab/runs/blind-today-vs-opus-medium ~/Downloads/blind-answers.json

A cheaper setup passes when it is not clearly worse: it wins or ties at least as often as it loses,
and a two-sided sign test on the decided pairs finds no significant difference (p >= 0.05).
"""
from __future__ import annotations

import json
import sys
from math import comb
from pathlib import Path


def sign_test(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def main() -> int:
    folder, answers_file = Path(sys.argv[1]), Path(sys.argv[2])
    key = json.loads((folder / "key.json").read_text())
    answers = json.loads(answers_file.read_text())["answers"]
    a, b = key["a"], key["b"]
    tally = {a: 0, b: 0, "same": 0}
    notes = []
    for pid, side in key["pairs"].items():
        pick = answers.get(pid)
        if pick is None:
            continue
        won = "same" if pick == "same" else side[pick]
        tally[won] += 1
        if answers.get(f"{pid}-note"):
            notes.append(f"  {side['topic'][:50]}: {won} won. {answers[pid + '-note']}")
    n = sum(tally.values())
    p = sign_test(tally[a], tally[b])
    print(f"{n} of {len(key['pairs'])} answered:  {a} {tally[a]}   {b} {tally[b]}   same {tally['same']}")
    print(f"sign test p = {p:.3f}" + ("  (a real difference)" if p < 0.05 else "  (no significant difference)"))
    if notes:
        print("notes:\n" + "\n".join(notes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
