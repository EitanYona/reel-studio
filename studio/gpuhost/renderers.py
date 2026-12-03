"""The skills the GPU helper renders for: where their code comes from, how to install it, how to run
the renderer and how to ask its browser which GPU it got. A fixed list, so the helper only ever runs
known renderers from their own repos (never a command the agent chose). Python 3.8+, stdlib only."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

# lemo-opuscar: core/render/video.mjs <film> --fps --workers --size --out (silent H.264). Its browser
# launch args pick Metal on macOS. core/audio and core/tts (1.4 GB) are not needed to draw frames.
LEMO_PROBE = """import { chromium } from 'playwright-core';
import { EXE, ARGS } from './core/render/browser.mjs';
const b = await chromium.launch({ executablePath: EXE, args: ARGS });
const p = await b.newPage();
const r = await p.evaluate(() => { const c = document.createElement('canvas'); const g = c.getContext('webgl2') || c.getContext('webgl');
  if (!g) return ''; const e = g.getExtension('WEBGL_debug_renderer_info'); return e ? g.getParameter(e.UNMASKED_RENDERER_WEBGL) : g.getParameter(g.RENDERER); });
console.log(JSON.stringify({ gpu: r, browser: b.version() })); await b.close();
"""

RENDERERS: Dict[str, Dict[str, Any]] = {
    "lemo-opuscar": {
        "repo": "https://github.com/lemomo-ai/lemo-opuscar",
        "sparse": ["/*", "!/core/audio/", "!/core/tts/"],
        "install": [["npm", "install", "--no-audit", "--no-fund", "--loglevel=error"],
                    ["npx", "--yes", "playwright-core", "install", "chromium-headless-shell"]],
        "render": ["node", "core/render/video.mjs", "{film}", "--fps", "{fps}", "--workers", "{workers}",
                   "--size", "{size}", "--out", "{out}"],
        "probe": LEMO_PROBE,
        "needs": ["git", "node", "npm", "npx", "ffmpeg"],
    },
}

SOFTWARE = re.compile(r"swiftshader|llvmpipe|softpipe|software|microsoft basic render", re.I)
SHA = re.compile(r"^[0-9a-f]{7,40}$")


def hardware(gpu: str) -> bool:
    """Is this WebGL renderer string a real graphics chip (not software rendering)?"""
    return bool(gpu and gpu.strip()) and not SOFTWARE.search(gpu)


def missing(name: str) -> List[str]:
    return [p for p in RENDERERS[name]["needs"] if not shutil.which(p)]


def home(root: Path, name: str) -> Path:
    return Path(root) / "renderers" / name


def _run(cmd: List[str], cwd: Optional[Path] = None, timeout: float = 900,
         environ: Optional[Dict[str, str]] = None) -> str:
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=timeout, env=environ)
    if p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:4])} failed: {(p.stderr or p.stdout).strip()[-400:]}")
    return p.stdout.strip()


def commit(root: Path, name: str) -> str:
    d = home(root, name)
    if not (d / ".git").is_dir():
        return ""
    try:
        return _run(["git", "-C", str(d), "rev-parse", "HEAD"], timeout=30)
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return ""


def _deps_stamp(d: Path) -> str:
    f = d / "package.json"
    return f.read_text() if f.is_file() else ""


def install(root: Path, name: str, at: str = "") -> str:
    """Clone (sparse, shallow) or update the renderer, at `at` (a commit) or the default branch's tip,
    then install its packages and browser when package.json changed. Returns the commit."""
    spec = RENDERERS[name]
    d = home(root, name)
    if at and not SHA.match(at):
        raise ValueError(f"not a commit: {at!r}")
    if not (d / ".git").is_dir():
        if d.exists():
            shutil.rmtree(d)
        d.parent.mkdir(parents=True, exist_ok=True)
        _run(["git", "clone", "-q", "--depth", "1", "--filter=blob:none", "--no-checkout", spec["repo"], str(d)])
        _run(["git", "-C", str(d), "sparse-checkout", "set", "--no-cone", *spec["sparse"]], timeout=60)
        _run(["git", "-C", str(d), "checkout", "-q"])
    before = _deps_stamp(d)
    head = commit(root, name)
    if at and not head.startswith(at):
        _run(["git", "-C", str(d), "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", at])
        _run(["git", "-C", str(d), "checkout", "-q", "--detach", "FETCH_HEAD"])
    elif not at:
        _run(["git", "-C", str(d), "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", "HEAD"])
        _run(["git", "-C", str(d), "checkout", "-q", "--detach", "FETCH_HEAD"])
    stamp = d / ".reel-studio-deps"
    now = _deps_stamp(d)
    if now != before or not stamp.is_file() or stamp.read_text() != now:
        for cmd in spec["install"]:
            _run(cmd, cwd=d, timeout=1800)
        stamp.write_text(now)
    return commit(root, name)


def probe(root: Path, name: str, timeout: float = 90) -> Dict[str, Any]:
    """Launch the renderer's own browser the way it renders and read the WebGL renderer string."""
    d = home(root, name)
    f = d / ".reel-studio-probe.mjs"
    f.write_text(RENDERERS[name]["probe"])
    try:
        out = _run(["node", f.name], cwd=d, timeout=timeout, environ=env())
        data = json.loads(out.splitlines()[-1])
    except (RuntimeError, OSError, ValueError, IndexError, subprocess.TimeoutExpired) as exc:
        return {"gpu": "", "hardware": False, "error": str(exc)[-300:]}
    gpu = str(data.get("gpu") or "")
    return {"gpu": gpu, "browser": data.get("browser"), "hardware": hardware(gpu)}


def render_command(name: str, film: Path, out: Path, fps: float, size: str, workers: int) -> List[str]:
    vals = {"film": str(film), "out": str(out), "fps": f"{fps:g}", "size": size, "workers": str(workers)}
    return [a.format(**vals) for a in RENDERERS[name]["render"]]


def skills_in(channels: Path) -> List[str]:
    """Renderer names used by channels/*/<skill folder>/SKILL.md (the `name:` in its front matter)."""
    found = []
    for f in sorted(Path(channels).glob("*/*/SKILL.md")):
        text = f.read_text(errors="replace")
        m = re.search(r"^name:\s*['\"]?([A-Za-z0-9_.-]+)", text, re.M) if text.startswith("---") else None
        n = (m.group(1) if m else f.parent.name).lower()
        if n in RENDERERS and n not in found:
            found.append(n)
    return found


def env() -> Dict[str, str]:
    """The renderer's environment: the user's, minus anything that would force software GL."""
    e = dict(os.environ)
    if str(e.get("LEMO_ANGLE", "")).lower() in ("swiftshader", "gl"):
        e.pop("LEMO_ANGLE")
    e.pop("PLAYWRIGHT_CHROME", None)
    return e
