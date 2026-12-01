"""Silent audio with even word timings: no TTS server needed."""
from __future__ import annotations

import subprocess
from pathlib import Path

from studio.contracts import ProviderError, Word

SECONDS_PER_WORD = 0.38


class FakeTTS:
    def check(self) -> str:
        return "fake TTS (silent audio)"

    def synthesize(self, *, text: str, voice: str, speed: float, out_path: Path) -> list[Word]:
        tokens = text.split()
        per = SECONDS_PER_WORD / (speed or 1.0)
        duration = max(per * len(tokens), 0.5)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                            "-i", "anullsrc=r=24000:cl=mono", "-t", f"{duration:.3f}",
                            "-q:a", "9", str(out_path)], capture_output=True, text=True)
        if r.returncode != 0:
            raise ProviderError(f"ffmpeg failed: {r.stderr[-300:]}", retryable=False)
        return [Word(word=w, start=round(i * per, 3), end=round((i + 1) * per, 3))
                for i, w in enumerate(tokens)]
